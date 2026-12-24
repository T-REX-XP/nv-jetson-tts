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
    """Split long inputs at sentences and words without discarding text.

    Non-liltts engines only (piper/holos, 250 chars); liltts text is cut by the reference
    utterance layer in src/engines/liltts_utterance.py (pinned liltts speak.py port).
    """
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


def _is_frame_overflow(error):
    """The measured ONNX signature of an over-long utterance (predicted frames > frame_limit):
    the fused graph fails in a Concat node with mismatched dimensions (observed on the pinned
    model: "mismatched dimensions of 3296 and 3004" at ~518 symbols against frame_limit 3000).
    """
    message = str(error).lower()
    return "mismatched dimensions" in message or "non concat axis dimensions must match" in message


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
        # liltts text->utterance layer: the stress chain (verbalizer + neural + dictionary,
        # author marks kept) runs before the reference phonemize(), and the reference
        # utterance layer cuts the text into utterances. The layer is ported in
        # src/engines/liltts_utterance.py because the pinned liltts/speak.py itself imports
        # torch (speak.py:5-9), which the ONNX-Runtime bridge env does not have.
        from src.engines import liltts_utterance as utterance
        from src.engines.ukrainian_stress import FrontendCache
        self.utterance = utterance
        # Per-request lilTTS front-end (openspec engine-tuning-ui 2.1): builds are
        # cached per distinct normalized tuning config; the empty config is the
        # env-derived default, built here exactly as before this change.
        self._stress_lite = stress_lite
        self._stress_lexicon = lexicon
        self._frontends = FrontendCache(self._build_frontend)
        self.liltts_frontend = self._frontends.get({})
        self.liltts_symbol_limit = int(self.liltts.get("max_tokens", 512))
        self.liltts_cap = self.liltts_symbol_limit - utterance.BROWSER_MARGIN
        self.liltts_frame_limit = int(self.liltts.get("frame_limit", 3000))
        self.liltts_frame_shift = int(self.liltts.get("frame_shift_samples", 256))
        self.engine = None
        self.model = None
        self.rate = None
        self.gpu = None
        self.holos_gpu = None
        self.cpu_model = None
        self.cpu_engine = None
        self.cpu_rate = None

    def _build_frontend(self, tuning):
        """UkrainianFrontEnd for one normalized tuning config: the build_liltts_frontend
        mark convention (U+02C8 after the vowel) with the tuning applied over the
        env-derived stages (unset keys keep today's env behavior). Method-level
        import per the file's convention: the repo root joins sys.path in __init__."""
        from src.engines.ukrainian_stress import ACUTE, MODIFIER_PRIME, UkrainianFrontEnd
        return UkrainianFrontEnd.from_tuning(
            mark=MODIFIER_PRIME,
            dictionary=self._stress_lite.DictionaryStress(self._stress_lexicon, stress_symbol=ACUTE),
            tuning=tuning)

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

    def chunks(self, text, annotated=False):
        if self.engine.startswith("liltts-"):
            # Stress chain first (verbalizer + neural + dictionary; author marks survive
            # phonemize), then the reference utterance layer: cap = max_tokens - 12 (500)
            # symbols, abbreviation/initial-aware sentence splitting, comma-aware cutting
            # of over-long pieces, final mark on unpunctuated tails. `annotated=True`
            # means the caller already ran the front-end (the [speed=] tag path inserts
            # prosody MARKs after it, so the front-end must not see them).
            if not annotated:
                text = self.liltts_frontend(text)

            def measure(value):
                try:
                    return len(self.phonemize(value).ids)
                except self.unreadable:
                    return 0
            return self.utterance.plan_utterances(text, measure, self.liltts_cap)
        return list(split_text(text, len, 250))

    def synthesize(self, text, voice, style, speed, speed_plan=None, emotion=None):
        if self.engine.startswith("liltts-"):
            # `text` arrives stress-annotated: chunks() runs the front-end over the whole
            # text before cutting; direct callers must call self.liltts_frontend first.
            phones = self.phonemize(text)
            if speed_plan is not None:
                speed = self._consume_speed_plan(text, phones, speed, speed_plan)
            if len(phones.ids) > self.liltts_symbol_limit:
                # network.py:557 symbol limit; re-cuttable per speak.py:263-272
                raise self.utterance.TooManyFrames(
                    f"{len(phones.ids)} symbols in one utterance, the limit is {self.liltts_symbol_limit}")
            voice_id = self.liltts["voices"].index(voice)
            style_id = self.liltts["styles"].index(style) + 1 if style != "neutral" else 0
            if emotion:
                style_id, strength, weights = self._emotion_feed(emotion, style_id)
            else:
                strength, weights = 1.0, None
            if self.engine == "liltts-gpu":
                if speed_plan is not None or emotion is not None:
                    raise ValueError("liltts-gpu does not support prosody controls: the native "
                                     "probe carries a scalar speed and hardcodes style "
                                     "weights/strength; use liltts-cpu")
                audio = self.model.synthesize(phones, voice_id, style_id, speed)
                # The native probe protocol carries no durations output; measured on this
                # model samples = (frames - 1) * frame_shift, so this is the frame_limit guard.
                if len(audio) >= self.liltts_frame_limit * self.liltts_frame_shift:
                    raise self.utterance.TooManyFrames(
                        f"{len(audio)} samples exceed the frame limit {self.liltts_frame_limit}")
                return audio
            feed = {
                "tokens": np.asarray([phones.ids], dtype=np.int64),
                "stress": np.asarray([phones.stress], dtype=np.int64),
                "voice": np.asarray([voice_id], dtype=np.int64),
                # speed is a scalar or a per-symbol 1-D list (prosody tags); the ONNX
                # input accepts length 1 or N (export.py:306-308, config.speed_per_symbol).
                "speed": np.asarray(speed if isinstance(speed, list) else [speed], dtype=np.float32),
                "pitch_shift": np.asarray([0.0], dtype=np.float32),
                "pitch_range": np.asarray([1.0], dtype=np.float32),
                "style": np.asarray([style_id], dtype=np.int64),
                "style_strength": np.asarray([strength], dtype=np.float32),
                "style_weights": weights if weights is not None else np.zeros(
                    (1, len(self.liltts["styles"]) + 1), dtype=np.float32),
            }
            try:
                audio, durations = self.model.run(["audio", "durations"], feed)
            except Exception as error:
                if _is_frame_overflow(error):
                    # Measured over-long-input signature (frames > frame_limit): re-cut smaller.
                    raise self.utterance.TooManyFrames(str(error)[:200]) from error
                raise
            if int(durations.sum()) > self.liltts_frame_limit:
                # network.py:629: totals.max() > config.frame_limit
                raise self.utterance.TooManyFrames(
                    f"{int(durations.sum())} frames in an utterance, the limit is {self.liltts_frame_limit}")
            return audio.reshape(-1)
        if self.engine == "holos-int8":
            phonemes = self.holos_ipa(self.dictionary_stress(self.normalize(text).replace("ˈ", "´")))
            return self.model.generate(phonemes, voice=self.holos_voices[voice], speed=speed)
        from piper_tts import SynthesisConfig
        speakers = {"lada": 0, "mykyta": 1, "tetiana": 2, "lessac": 0}
        config = SynthesisConfig(speaker_id=speakers[voice], length_scale=1.0 / speed)
        normalized = text if self.engine == "piper-english" else self.normalize(text).lower().replace("ˈ", "")
        chunks = [chunk.audio_float_array for chunk in self.model.synthesize(normalized, config)]
        return np.concatenate(chunks) if chunks else np.empty(0, dtype=np.float32)

    def _consume_speed_plan(self, text, phones, speed, plan):
        """Consume this part's factors from the prosody queue; build the speed feed value.

        Marks are counted in the part text (exact — the bridge inserted them) and must
        match what the pinned phonemize recorded in phones.marks; a mismatch means the
        mark stream and the symbol stream diverged and must never pass silently. The
        queue is consumed in part order, so a part's start factor is the factor in force
        after the previous part's last mark (speak.py:marked start/later semantics).
        """
        marks_in_text = text.count(self.utterance.MARK)
        take = plan["factors"][plan["index"]:plan["index"] + marks_in_text]
        plan["index"] += marks_in_text
        if len(phones.marks) != marks_in_text:
            raise ValueError(f"phonemize recorded {len(phones.marks)} prosody marks but the "
                             f"part carries {marks_in_text}; alignment diverged")
        start = plan["current"]
        if take:
            plan["current"] = take[-1]
        return self.utterance.symbol_speed(speed, start, take, phones.marks, len(phones.ids))

    def _prosody_request(self, request):
        """Strip [speed=] tags and prepare prosody plans (reference speak.py / worker.js).

        Untagged, emotion-free requests pass through unchanged. Tags are parsed out
        BEFORE the stress front-end (its verbalizer would eat the tag digits); the
        front-end runs on the plain text and prosody MARKs are re-inserted anchored by
        word index (src/engines/liltts_utterance.word_anchors) so the pinned phonemize
        aligns them to symbols via Phonemes.marks. Emotion mix and strength ride in
        request["_emotion"] and drive style_weights/style_strength on the CPU path.
        The factor queue rides in request["_speed_plan"], consumed part by part.
        """
        plain, changes = self.utterance.read_speed_tags(request["text"])
        mix = request.get("emotion_mix") or None
        strength = request.get("emotion_strength")
        if not changes and not mix and strength is None:
            return request
        if not self.engine.startswith("liltts-"):
            raise ValueError("prosody controls (speed tags, emotion) are supported by "
                             "liltts engines only")
        if self.engine == "liltts-gpu":
            raise ValueError("liltts-gpu does not support prosody controls: the native probe "
                             "carries a scalar speed and hardcodes style weights/strength "
                             "(native_probe.cpp); use liltts-cpu")
        tagged = dict(request)
        if changes:
            anchors = self.utterance.word_anchors(plain, changes)
            tagged["text"] = self.utterance.insert_word_marks(self.liltts_frontend(plain), anchors)
            tagged["_speed_plan"] = {
                "current": self.utterance.initial_factor(changes),
                "factors": [factor for _index, factor in anchors],
                "index": 0,
            }
        if mix or strength is not None:
            for tag in mix or {}:
                if tag not in self.liltts["styles"] or tag == "neutral":
                    raise ValueError(f"unknown emotion style: {tag}")
            tagged["_emotion"] = {"mix": mix or {}, "strength": strength}
        return tagged

    def _emotion_feed(self, emotion, style_id):
        """Thin wrapper over the pure utterance-layer helper (see liltts_utterance.emotion_feed)."""
        return self.utterance.emotion_feed(self.liltts["styles"], emotion, style_id)

    def stream(self, text, voice, style, speed, speed_plan=None, emotion=None):
        if self.engine != "holos-cuda":
            yield self.synthesize(text, voice, style, speed, speed_plan=speed_plan, emotion=emotion)
            return
        from src.engines.holos_accelerated import windows
        phonemes = self.holos_ipa(self.dictionary_stress(self.normalize(text).replace("ˈ", "´")))
        encoded = self.model._encode(phonemes, self.holos_voices[voice], speed)
        for _, aligned, crop in windows(self.model, encoded):
            yield self.holos_gpu.decode(aligned)[crop]

    def _liltts_part_waves(self, part, request):
        """Audio chunks of one planned part; an over-long part is re-cut smaller and retried
        (pinned liltts speak.py:263-272: say() catches TooManyFrames and falls into cut_piece).
        A single word that still overflows raises ValueError from cut_piece, as in the reference.
        """
        try:
            return list(self.stream(part, request["voice"], request["style"], float(request["speed"]),
                                    speed_plan=request.get("_speed_plan"),
                                    emotion=request.get("_emotion")))
        except self.utterance.TooManyFrames:
            waves = []
            for smaller in self.utterance.cut_piece(part):
                waves.extend(self._liltts_part_waves(smaller, request))
            return waves

    def render(self, request):
        from src.engines.ukrainian_stress import normalize_tuning
        started = time.monotonic()
        self.select(request["engine"])
        tuning = normalize_tuning(request.get("tuning"))
        if self.engine.startswith("liltts-"):
            # Swap in the front-end for this request's tuning config (cached per
            # distinct config; the empty config is the startup default). The bridge
            # is single-threaded, so the swap is safe between requests.
            self.liltts_frontend = self._frontends.get(tuning)
        request = self._prosody_request(request)
        parts = self.chunks(request["text"], annotated=bool(request.get("_speed_plan")))
        if not parts:
            raise ValueError("Text contains no speakable words")
        path = Path(request["output"])
        temporary = path.with_suffix(".wav.partial")
        liltts = self.engine.startswith("liltts-")
        # A tuning part_pause_ms overrides the env-derived default for this request.
        pause_ms = (float(tuning["part_pause_ms"]) if "part_pause_ms" in tuning
                    else self.utterance.part_pause_ms(self.engine, os.environ.get("TTS_PART_PAUSE_MS")))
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
                if liltts:
                    # Reference semantics (pinned liltts speak.py:245-284): synthesize every
                    # utterance, concatenate the waves and limit the peak ONCE over the whole
                    # clip; no silence is inserted between parts by default. The PCM is written
                    # when the clip is complete (progress events still flow per part).
                    waves = []
                    buffered = 0
                    for index, part in enumerate(parts):
                        chunks = []
                        audible = False
                        for chunk in self._liltts_part_waves(part, request):
                            audio = np.asarray(chunk, dtype=np.float32).reshape(-1)
                            if not len(audio) or not np.isfinite(audio).all():
                                raise RuntimeError("Engine returned invalid audio")
                            audible |= float(np.max(np.abs(audio))) >= 1e-5
                            if first_audio is None:
                                first_audio = time.monotonic() - started
                            chunks.append(audio)
                        if not audible:
                            raise RuntimeError("Engine returned silent audio")
                        wave_part = np.concatenate(chunks)
                        waves.append(wave_part)
                        buffered += len(wave_part)
                        work_completed += len(part)
                        emit("progress", completed=index + 1, total=len(parts), work_completed=work_completed,
                             work_total=work_total, rendered_seconds=buffered / self.rate)
                    plan = request.get("_speed_plan")
                    if plan is not None and plan["index"] != len(plan["factors"]):
                        raise ValueError("prosody factor queue not fully consumed: "
                                         f"{plan['index']} of {len(plan['factors'])} factors used; "
                                         "a prosody mark was lost in cutting")
                    clip = self.utterance.assemble_clip(waves, self.rate, pause_ms)
                    pcm = (clip * 32767).astype("<i2")
                    handle.writeframesraw(pcm.tobytes())
                    samples_written += len(pcm)
                else:
                    for index, part in enumerate(parts):
                        if index and pause_ms > 0:
                            silence = np.zeros(int(self.rate * pause_ms / 1000.0), dtype="<i2")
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
            # synthesize() expects stress-annotated text (chunks() normally runs the front-end)
            runtime.synthesize(runtime.liltts_frontend("Привіт!"), "Siren", "neutral", 1.0)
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
