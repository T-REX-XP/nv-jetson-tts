"""Resident synthesis bridge for the Rust queue. JSON lines in, JSON events out."""

import argparse
import gc
import gzip
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import wave

import numpy as np
import onnxruntime as ort


def emit(kind, **values):
    print(json.dumps({"type": kind, **values}, ensure_ascii=False), flush=True)


def split_text(text, measure, limit):
    """Split long inputs at sentences and words without discarding text."""
    for sentence in re.split(r"(?<=[.!?…])\s+|\n+", text.strip()):
        if not sentence.strip():
            continue
        if measure(sentence) <= limit:
            yield sentence.strip()
            continue
        words = sentence.split()
        current = ""
        for word in words:
            candidate = f"{current} {word}".strip()
            if measure(candidate) <= limit:
                current = candidate
            else:
                if current:
                    yield current
                if measure(word) > limit:
                    raise ValueError("An individual word exceeds the engine's input limit")
                current = word
        if current:
            yield current


class NativeGpu:
    def __init__(self, research):
        runtime = research / ".cache/ort111gpu/onnxruntime-linux-aarch64-gpu-1.11.0/lib"
        env = os.environ.copy()
        env["LD_LIBRARY_PATH"] = str(runtime) + ":" + env.get("LD_LIBRARY_PATH", "")
        self.process = subprocess.Popen(
            [str(research / ".cache/native_probe"), "--serve",
             str(research / ".cache/models/liltts/model-opset16-overlap.onnx"), "cuda", "4"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env,
        )
        if self.process.stdout.readline() != b"READY\n":
            self.close()
            raise RuntimeError("The native CUDA worker could not load liltts")

    def synthesize(self, phones, voice, style, speed):
        header = f"{len(phones.ids)} {voice} {style} {speed}\n"
        tokens = " ".join(map(str, phones.ids)) + "\n"
        stress = " ".join(map(str, phones.stress)) + "\n"
        self.process.stdin.write((header + tokens + stress).encode("ascii"))
        self.process.stdin.flush()
        reply = self.process.stdout.readline().decode("ascii").strip().split()
        if len(reply) != 2 or reply[0] != "OK":
            raise RuntimeError("Native CUDA synthesis failed")
        count = int(reply[1])
        if count <= 0 or count > 2_000_000:
            raise ValueError("Native worker returned an invalid sample count")
        audio = self.process.stdout.read(count * 4)
        if len(audio) != count * 4:
            raise RuntimeError("Native CUDA audio was truncated")
        return np.frombuffer(audio, dtype="<f4")

    def close(self):
        if self.process.poll() is None:
            try:
                self.process.stdin.close()
            except BrokenPipeError:
                pass
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        if self.process.stdout:
            self.process.stdout.close()


class Runtime:
    def __init__(self, research):
        self.research = research
        self.models = research / ".cache/models"
        sys.path.insert(0, str(research))  # repo root: src.* package imports
        sys.path.insert(0, str(research / ".cache/liltts/src"))
        from liltts import stress_lite, ukrainian
        from liltts.text import phonemize, UnreadableText
        self.phonemize = phonemize
        self.unreadable = UnreadableText
        self.normalize = ukrainian.normalize
        lexicon = stress_lite.install(gzip.decompress((self.models / "liltts/stress.bin.gz").read_bytes()))
        self.dictionary_stress = stress_lite.DictionaryStress(lexicon, stress_symbol="´")
        self.holos_voices = None
        self.liltts = json.loads((self.models / "liltts/config.json").read_text(encoding="utf-8"))
        self.engine = None
        self.model = None
        self.rate = None
        self.gpu = None
        self.holos_gpu = None
        self.cpu_model = None
        self.cpu_engine = None
        self.cpu_rate = None

    def close(self):
        if self.gpu is not None:
            self.gpu.close()
        if self.holos_gpu is not None:
            self.holos_gpu.close()
        self.gpu = None
        self.holos_gpu = None
        self.cpu_model = None
        self.cpu_engine = None
        self.cpu_rate = None
        self.model = None
        self.engine = None
        gc.collect()

    def select(self, engine):
        if self.engine == engine:
            return
        if self.holos_gpu is not None:
            self.holos_gpu.close()
            self.holos_gpu = None
            self.model = None
            gc.collect()
        if engine == "liltts-gpu":
            if self.gpu is None:
                self.gpu = NativeGpu(self.research)
            self.model = self.gpu
            self.rate = self.liltts["sample_rate"]
            self.engine = engine
            return
        if engine == self.cpu_engine:
            self.model = self.cpu_model
            self.rate = self.cpu_rate
            self.engine = engine
            return
        # Retain the warmed GPU process and at most one CPU model on shared RAM.
        self.model = None
        self.cpu_model = None
        self.cpu_engine = None
        gc.collect()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 4
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        if engine == "liltts-cpu":
            self.model = ort.InferenceSession(str(self.models / "liltts/model.onnx"), options,
                                              providers=["CPUExecutionProvider"])
            self.rate = self.liltts["sample_rate"]
        elif engine in ("holos-int8", "holos-cuda"):
            sys.path.insert(0, str(self.research / ".cache/holos/holos_onnx/python/src"))
            from holos_onnx import HolosTTS
            from ipa_uk import ipa
            self.holos_ipa = ipa
            pack = self.models / "holos-int8/studio-voices-ids.npz"
            with np.load(pack, allow_pickle=False) as data:
                self.holos_voices = dict(zip(data["names"].tolist(), data["values"].copy()))
            self.model = HolosTTS(self.models / "holos-int8", streaming=engine == "holos-cuda",
                                 providers=["CPUExecutionProvider"], session_options=options)
            self.rate = self.model.sample_rate
            if engine == "holos-cuda":
                # The Nano has shared RAM. Keep only one CUDA process resident.
                if self.gpu is not None:
                    self.gpu.close()
                    self.gpu = None
                self.model.decoder_session = None
                gc.collect()
                sys.path.insert(0, str(self.research))
                from src.engines.holos_accelerated import CudaWindow
                self.holos_gpu = CudaWindow(self.research)
                self.engine = engine
                return
        elif engine.startswith("piper-"):
            from piper_tts import PiperConfig, PiperVoice
            files = {"piper-lada": "uk_UA-lada-x_low", "piper-medium": "uk_UA-ukrainian_tts-medium",
                     "piper-english": "en_US-lessac-medium"}
            path = self.models / "piper" / (files[engine] + ".onnx")
            config = PiperConfig.from_dict(json.loads(Path(str(path) + ".json").read_text(encoding="utf-8")))
            session = ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
            self.model = PiperVoice(session=session, config=config)
            self.rate = config.sample_rate
        else:
            raise ValueError("Unrecognized engine")
        self.cpu_model = self.model
        self.cpu_rate = self.rate
        self.cpu_engine = engine
        self.engine = engine

    def chunks(self, text):
        if self.engine.startswith("liltts-"):
            def measure(value):
                try:
                    return len(self.phonemize(value).ids)
                except self.unreadable:
                    return 0
            return [part for part in split_text(text,measure,150) if measure(part)>0]
        return list(split_text(text, len, 250))

    def synthesize(self, text, voice, style, speed):
        if self.engine.startswith("liltts-"):
            phones = self.phonemize(text)
            voice_id = self.liltts["voices"].index(voice)
            style_id = self.liltts["styles"].index(style) + 1 if style != "neutral" else 0
            if self.engine == "liltts-gpu":
                return self.model.synthesize(phones, voice_id, style_id, speed)
            feed = {
                "tokens": np.asarray([phones.ids], dtype=np.int64),
                "stress": np.asarray([phones.stress], dtype=np.int64),
                "voice": np.asarray([voice_id], dtype=np.int64),
                "speed": np.asarray([speed], dtype=np.float32),
                "pitch_shift": np.asarray([0.0], dtype=np.float32),
                "pitch_range": np.asarray([1.0], dtype=np.float32),
                "style": np.asarray([style_id], dtype=np.int64),
                "style_strength": np.asarray([1.0], dtype=np.float32),
                "style_weights": np.zeros((1, len(self.liltts["styles"]) + 1), dtype=np.float32),
            }
            return self.model.run(["audio"], feed)[0].reshape(-1)
        if self.engine == "holos-int8":
            phonemes = self.holos_ipa(self.dictionary_stress(self.normalize(text).replace("ˈ", "´")))
            return self.model.generate(phonemes, voice=self.holos_voices[voice], speed=speed)
        from piper_tts import SynthesisConfig
        speakers = {"lada": 0, "mykyta": 1, "tetiana": 2, "lessac": 0}
        config = SynthesisConfig(speaker_id=speakers[voice], length_scale=1.0 / speed)
        normalized = text if self.engine == "piper-english" else self.normalize(text).lower().replace("ˈ", "")
        chunks = [chunk.audio_float_array for chunk in self.model.synthesize(normalized, config)]
        return np.concatenate(chunks) if chunks else np.empty(0, dtype=np.float32)

    def stream(self, text, voice, style, speed):
        if self.engine != "holos-cuda":
            yield self.synthesize(text, voice, style, speed)
            return
        from src.engines.holos_accelerated import windows
        phonemes = self.holos_ipa(self.dictionary_stress(self.normalize(text).replace("ˈ", "´")))
        encoded = self.model._encode(phonemes, self.holos_voices[voice], speed)
        for _, aligned, crop in windows(self.model, encoded):
            yield self.holos_gpu.decode(aligned)[crop]

    def render(self, request):
        started = time.monotonic()
        self.select(request["engine"])
        parts = self.chunks(request["text"])
        if not parts:
            raise ValueError("Text contains no speakable words")
        path = Path(request["output"])
        temporary = path.with_suffix(".wav.partial")
        samples_written = 0
        first_audio = None
        work_total = sum(len(part) for part in parts)
        work_completed = 0
        emit("progress", completed=0, total=len(parts), work_completed=0, work_total=work_total,
             rendered_seconds=0)
        try:
            # Unbuffered writes allow the HTTP stream to read PCM as each sentence completes.
            with temporary.open("wb", buffering=0) as raw, wave.open(raw, "wb") as handle:
                handle.setnchannels(1)
                handle.setsampwidth(2)
                handle.setframerate(self.rate)
                for index, part in enumerate(parts):
                    if index:
                        silence = np.zeros(int(self.rate * 0.12), dtype="<i2")
                        handle.writeframesraw(silence.tobytes())
                        samples_written += len(silence)
                    audible = False
                    for chunk in self.stream(part, request["voice"], request["style"], float(request["speed"])):
                        audio = np.asarray(chunk, dtype=np.float32).reshape(-1)
                        if not len(audio) or not np.isfinite(audio).all():
                            raise RuntimeError("Engine returned invalid audio")
                        audible |= float(np.max(np.abs(audio))) >= 1e-5
                        if first_audio is None:
                            first_audio = time.monotonic() - started
                        if self.engine == "holos-cuda":
                            # Consistent gain across windows, including silent context.
                            pcm = (np.clip(audio, -0.99, 0.99) * 32767).astype("<i2")
                        else:
                            peak = max(1.0, float(np.max(np.abs(audio))) / 0.99)
                            pcm = (audio / peak * 32767).astype("<i2")
                        handle.writeframesraw(pcm.tobytes())
                        samples_written += len(pcm)
                    if not audible:
                        raise RuntimeError("Engine returned silent audio")
                    work_completed += len(part)
                    emit("progress", completed=index + 1, total=len(parts), work_completed=work_completed,
                         work_total=work_total, rendered_seconds=samples_written / self.rate)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
        emit("done", audio_seconds=samples_written / self.rate,
             synthesis_seconds=time.monotonic() - started, first_audio_seconds=first_audio)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--research", type=Path, required=True)
    parser.add_argument("--prewarm", action="store_true")
    args = parser.parse_args()
    runtime = Runtime(args.research.resolve())
    if args.prewarm:
        try:
            runtime.select("liltts-gpu")
            runtime.synthesize("Привіт!", "Siren", "neutral", 1.0)
        except Exception as error:
            print(f"GPU prewarm failed: {error}", file=sys.stderr, flush=True)
            runtime.close()
    emit("ready")
    try:
        for line in sys.stdin:
            try:
                runtime.render(json.loads(line))
            except Exception as error:
                runtime.close()
                emit("error", message=str(error)[:500])
    finally:
        runtime.close()


if __name__ == "__main__":
    main()
