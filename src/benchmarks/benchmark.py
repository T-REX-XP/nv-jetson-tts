"""Benchmark local Ukrainian TTS with warm latency, audio duration and process memory."""

import argparse
import gzip
import json
import platform
import statistics
import sys
import threading
import time
import wave
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import onnxruntime as ort
import psutil


ROOT = Path(__file__).resolve().parents[2]  # repository root
CACHE = ROOT / ".cache"
MODELS = CACHE / "models"
sys.path.insert(0, str(CACHE / "liltts" / "src"))

# Original prompts, with presegmented narration to measure sentence-level playback.
PROMPTS = {
    "alert": ["Увага! Вхідні двері відчинені."],
    "status": ["Доброго ранку! Температура на кухні 21 градус, а заряд батареї 85%."],
    "narration": [
        "За вікном було тихо, і лише вітер час від часу ворушив гілки старої груші.",
        "Олена відклала книжку й прислухалася до кроків, що наближалися коридором.",
        "Нарешті двері відчинилися, і вона впізнала голос, якого чекала весь день.",
        "Невже ти повернувся так рано? Вона усміхнулася і запросила гостя до кімнати.",
    ],
}


def provider_list(args):
    available = ort.get_available_providers()
    name = {"cpu": "CPUExecutionProvider", "cuda": "CUDAExecutionProvider",
            "trt-fp32": "TensorrtExecutionProvider", "trt-fp16": "TensorrtExecutionProvider"}[args.provider]
    if name not in available:
        raise RuntimeError(f"Requested {name} is unavailable. Runtime providers: {available}")
    if args.provider.startswith("trt"):
        cache = CACHE / "engines" / args.model / args.provider
        cache.mkdir(parents=True, exist_ok=True)
        providers = [(name, {"trt_fp16_enable": args.provider == "trt-fp16",
                             "trt_engine_cache_enable": True, "trt_engine_cache_path": str(cache)})]
        if "CUDAExecutionProvider" in available:
            providers.append("CUDAExecutionProvider")
        return providers + ["CPUExecutionProvider"]
    return [name] if args.provider == "cpu" else [name, "CPUExecutionProvider"]


def session_options(args, profile=False):
    options = ort.SessionOptions()
    options.intra_op_num_threads = args.threads
    options.inter_op_num_threads = 1
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    if profile:
        options.enable_profiling = True
        options.profile_file_prefix = str(args.output / f"profile-{args.model}-{args.provider}")
    return options


def load_model(args, profile=False):
    from liltts import stress_lite, ukrainian
    from liltts.text import phonemize

    config_dir = MODELS / "liltts"
    lexicon = stress_lite.install(gzip.decompress((config_dir / "stress.bin.gz").read_bytes()))
    options, providers = session_options(args, profile), provider_list(args)
    if args.model == "liltts":
        config = json.loads((config_dir / "config.json").read_text(encoding="utf-8"))
        session = ort.InferenceSession(str(args.liltts_onnx or config_dir / "model.onnx"), options, providers=providers)
        voice = args.voice or "Siren"

        def synthesize(text):
            symbols = phonemize(text)
            if len(symbols.ids) > config["max_tokens"]:
                raise ValueError("Split utterance before exceeding liltts max_tokens")
            style = config["styles"].index(args.style) + 1 if args.style else 0
            feed = {
                "tokens": np.asarray([symbols.ids], dtype=np.int64),
                "stress": np.asarray([symbols.stress], dtype=np.int64),
                "voice": np.asarray([config["voices"].index(voice)], dtype=np.int64),
                "speed": np.asarray([1.0], dtype=np.float32),
                "pitch_shift": np.asarray([0.0], dtype=np.float32),
                "pitch_range": np.asarray([1.0], dtype=np.float32),
                "style": np.asarray([style], dtype=np.int64),
                "style_strength": np.asarray([1.0], dtype=np.float32),
                "style_weights": np.zeros((1, len(config["styles"]) + 1), dtype=np.float32),
            }
            yield session.run(["audio"], feed)[0].reshape(-1)

        return synthesize, config["sample_rate"], voice, [session]

    if args.model.startswith("piper"):
        from piper_tts import PiperConfig, PiperVoice, SynthesisConfig

        filename = {"piper-lada": "uk_UA-lada-x_low", "piper-medium": "uk_UA-ukrainian_tts-medium"}[args.model]
        path = MODELS / "piper" / (filename + ".onnx")
        config = PiperConfig.from_dict(json.loads(Path(str(path) + ".json").read_text(encoding="utf-8")))
        session = ort.InferenceSession(str(path), options, providers=providers)
        model = PiperVoice(session=session, config=config)
        voice = int(args.voice or "0")
        synthesis = SynthesisConfig(speaker_id=voice)

        def synthesize(text):
            normalized = ukrainian.normalize(text).lower().replace("ˈ", "")
            for chunk in model.synthesize(normalized, synthesis):
                yield chunk.audio_float_array

        return synthesize, config.sample_rate, str(voice), [session]

    from ipa_uk import ipa
    sys.path.insert(0, str(CACHE / "holos" / "holos_onnx" / "python" / "src"))
    from holos_onnx import HolosTTS

    folder = args.model.removesuffix("-stream")
    streaming = args.model.endswith("-stream")
    model = HolosTTS(MODELS / folder, streaming=streaming, providers=providers, session_options=options)
    voice = args.voice or model.list_voices()[0]
    stressifier = stress_lite.DictionaryStress(lexicon, stress_symbol="´")

    def synthesize(text):
        phonemes = ipa(stressifier(ukrainian.normalize(text).replace("ˈ", "´")))
        if streaming:
            yield from model.stream(phonemes, voice=voice)
        else:
            yield model.generate(phonemes, voice=voice)

    sessions = [model.encoder_session, model.prosody_session, model.decoder_session]
    if model.source_session is not None:
        sessions.append(model.source_session)
    return synthesize, model.sample_rate, voice, sessions


def measure(synthesize, texts, rate):
    started = time.perf_counter()
    first_audio = None
    chunks = []
    for text in texts:
        for chunk in synthesize(text):
            if chunk.size and first_audio is None:
                first_audio = time.perf_counter() - started
            chunks.append(np.asarray(chunk, dtype=np.float32).reshape(-1))
    elapsed = time.perf_counter() - started
    audio = np.concatenate(chunks)
    if not len(audio) or not np.isfinite(audio).all() or np.max(np.abs(audio)) < 1e-5:
        raise RuntimeError("Invalid, empty or silent audio")
    duration = len(audio) / rate
    return {"seconds": elapsed, "first_audio_seconds": first_audio,
            "audio_seconds": duration, "rtf": elapsed / duration}, audio


def write_audio(path, audio, rate):
    audio = audio / max(1.0, float(np.max(np.abs(audio))) / 0.99)
    pcm = (audio * 32767).astype("<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(pcm.tobytes())


def profile_placement(args):
    # Profile a separate untimed inference so profiling does not affect measured latency.
    synthesize, rate, _, sessions = load_model(args, profile=True)
    measure(synthesize, PROMPTS["status"], rate)
    counts = Counter()
    for session in sessions:
        path = Path(session.end_profiling())
        for event in json.loads(path.read_text(encoding="utf-8")):
            if event.get("cat") == "Node" and event.get("args", {}).get("provider"):
                counts[event["args"]["provider"]] += 1
        path.unlink()
    return dict(counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", choices=["liltts", "piper-lada", "piper-medium", "holos-int8",
                                         "holos-int8-stream", "holos-fp32", "holos-fp32-stream"])
    parser.add_argument("--provider", choices=["cpu", "cuda", "trt-fp32", "trt-fp16"], default="cpu")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--voice")
    parser.add_argument("--style", help="Optional liltts emotional style")
    parser.add_argument("--liltts-onnx", type=Path, help="Use an alternate liltts ONNX export")
    parser.add_argument("--case", action="append", choices=list(PROMPTS), help="Run only the selected case(s)")
    parser.add_argument("--split-announcements", action="store_true", help="Render each announcement sentence separately")
    parser.add_argument("--output", type=Path, default=ROOT / "results" / "local")
    args = parser.parse_args()
    if args.threads < 1 or args.repeats < 1:
        parser.error("threads and repeats must be positive")
    args.output.mkdir(parents=True, exist_ok=True)
    name = f"{args.model}-{args.provider}-{args.threads}t"
    if args.style:
        name += f"-{args.style}"
    if args.liltts_onnx:
        name += f"-{args.liltts_onnx.stem}"
    if args.split_announcements:
        name += "-split"
    prompts = dict(PROMPTS)
    if args.split_announcements:
        prompts["alert"] = ["Увага!", "Вхідні двері відчинені."]
        prompts["status"] = ["Доброго ранку!", "Температура на кухні 21 градус, а заряд батареї 85%."]
    process = psutil.Process()
    memory = [process.memory_info().rss]
    stop = threading.Event()

    def sample_memory():
        while not stop.wait(0.02):
            memory.append(process.memory_info().rss)

    sampler = threading.Thread(target=sample_memory, daemon=True)
    sampler.start()
    try:
        start = time.perf_counter()
        synthesize, rate, voice, sessions = load_model(args)
        load_seconds = time.perf_counter() - start
        actual_providers = list(dict.fromkeys(p for session in sessions for p in session.get_providers()))
        expected = provider_list(args)[0]
        expected = expected[0] if isinstance(expected, tuple) else expected
        if expected not in actual_providers:
            raise RuntimeError(f"Backend fell back during session creation: {actual_providers}")
        cold, _ = measure(synthesize, prompts["alert"], rate)
        results = []
        for case, texts in prompts.items():
            if args.case and case not in args.case:
                continue
            trials = []
            for index in range(args.repeats):
                trial, audio = measure(synthesize, texts, rate)
                trials.append(trial)
                if index == 0:
                    write_audio(args.output / f"{name}-{case}.wav", audio, rate)
            median = {key: statistics.median(row[key] for row in trials) for key in trials[0]}
            results.append({"case": case, "text": texts, "median": median, "runs": trials})
            print(f"{name} {case}: RTF {median['rtf']:.3f}, first audio {median['first_audio_seconds']:.3f}s", flush=True)
    finally:
        stop.set()
        sampler.join()
    report = {"host": platform.node(), "platform": platform.platform(), "arch": platform.machine(),
              "cpu": platform.processor(), "timestamp_utc": datetime.now(timezone.utc).isoformat(),
              "ort_version": ort.__version__, "requested_provider": args.provider,
              "registered_providers": actual_providers, "model": args.model, "voice": voice,
              "liltts_onnx": str(args.liltts_onnx) if args.liltts_onnx else None,
              "split_announcements": args.split_announcements,
              "style": args.style, "threads": args.threads, "sample_rate": rate,
              "load_seconds": load_seconds, "first_cold_request": cold,
              "peak_sampled_rss_mib": max(memory) / (1024 ** 2), "results": results}
    if args.provider != "cpu":
        del synthesize, sessions
        report["profile_node_events_by_provider"] = profile_placement(args)
    path = args.output / f"{name}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved {path}", flush=True)


if __name__ == "__main__":
    main()
