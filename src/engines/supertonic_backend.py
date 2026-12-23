"""Supertonic 3 Ukrainian synthesis using official ONNX or a verified RK3588 hybrid.

The four-stage inference contract follows Supertone/supertonic and the
Sail2Dream/supertonic-rknn-rk3588 static-shape conversion. The published NPU
vector estimator produces invalid speech on our board. Keep the official
FP32 ONNX estimator on the CPU and accelerate duration, encoder and vocoder.
"""
import json
import re
import unicodedata
from pathlib import Path

import numpy as np

STAGES = ("duration_predictor", "text_encoder", "vector_estimator", "vocoder")
NPU_STAGES = ("duration_predictor", "text_encoder", "vocoder")
VOICES = tuple(f"{gender}{number}" for gender in ("M", "F") for number in range(1, 6))
SHAPE = 256
BUCKETS = (64, 128, 256)


class Supertonic:
    rate = 44100
    max_chars = 200

    def __init__(self, root, use_npu, steps=8, stress=True):
        self.root = Path(root)
        self.use_npu = use_npu
        self.steps = steps
        self.stress = None
        try:
            from src.engines.ukrainian_stress import build_neural_from_env, neural_enabled
        except ImportError:  # flat layout fallback
            from ukrainian_stress import build_neural_from_env, neural_enabled
        if stress and ((self.root / "stress").is_dir() or neural_enabled()):
            try:
                from src.engines.supertonic_stress import UkrainianStress
            except ImportError:  # flat layout fallback
                from supertonic_stress import UkrainianStress
            self.stress = UkrainianStress(self.root, neural=build_neural_from_env())
        self.runners = {}
        self.estimator = None
        self.buckets = tuple(size for size in BUCKETS if all(
            (self.root / "rknn" / f"{stage}_t{size}_l{size}.rknn").is_file() for stage in NPU_STAGES))
        self.rng = np.random.default_rng()
        self.indexer = json.loads((self.root / "onnx/unicode_indexer.json").read_text())
        config = json.loads((self.root / "onnx/tts.json").read_text())
        self.rate = int(config["ae"]["sample_rate"])
        self.chunk_size = int(config["ae"]["base_chunk_size"] * config["ttl"]["chunk_compress_factor"])
        self.latent_dim = int(config["ttl"]["latent_dim"] * config["ttl"]["chunk_compress_factor"])
        self.styles = {}
        for voice in VOICES:
            data = json.loads((self.root / "voices" / (voice + ".json")).read_text())
            self.styles[voice] = tuple(np.asarray(data[key]["data"], np.float32).reshape(data[key]["dims"])
                                       for key in ("style_dp", "style_ttl"))

    @staticmethod
    def available(root, use_npu):
        root = Path(root)
        suffix = "rknn/{}_t256_l256.rknn" if use_npu else "onnx/{}.onnx"
        stages = NPU_STAGES if use_npu else STAGES
        return (all((root / suffix.format(stage)).is_file() for stage in stages)
                and (root / "onnx/vector_estimator.onnx").is_file()
                and all((root / "voices" / (voice + ".json")).is_file() for voice in VOICES)
                and all((root / "onnx" / name).is_file() for name in ("tts.json", "unicode_indexer.json")))

    def load(self, shape=SHAPE):
        shape = shape if self.use_npu else 0
        if shape in self.runners:
            return
        runners = self.runners[shape] = {}
        try:
            import onnxruntime as ort
            options = ort.SessionOptions()
            options.intra_op_num_threads = 4
            options.inter_op_num_threads = 1
            options.add_session_config_entry("session.intra_op.allow_spinning", "0")
            if self.use_npu:
                from rknnlite.api import RKNNLite
                if self.estimator is None:
                    self.estimator = ort.InferenceSession(
                        str(self.root / "onnx/vector_estimator.onnx"), options, providers=["CPUExecutionProvider"])
                for stage in NPU_STAGES:
                    runner = RKNNLite()
                    runners[stage] = runner
                    model = self.root / "rknn" / f"{stage}_t{shape}_l{shape}.rknn"
                    if runner.load_rknn(str(model)) != 0 or runner.init_runtime(core_mask=RKNNLite.NPU_CORE_0_1_2) != 0:
                        raise RuntimeError(f"Unable to initialize Supertonic {stage} on NPU")
            else:
                for stage in STAGES:
                    runners[stage] = ort.InferenceSession(
                        str(self.root / "onnx" / (stage + ".onnx")), options, providers=["CPUExecutionProvider"])
        except Exception:
            self.close()
            raise

    def run(self, stage, names, values, shape):
        if self.use_npu and stage == "vector_estimator":
            result = self.estimator.run(None, dict(zip(names, values)))
        else:
            runner = self.runners[shape][stage]
            result = runner.inference(inputs=values) if self.use_npu else runner.run(None, dict(zip(names, values)))
        if not result or not np.isfinite(result[0]).all():
            raise RuntimeError(f"Invalid Supertonic {stage} output")
        return np.asarray(result[0], dtype=np.float32)

    def encode(self, text):
        # Match the Supertonic Unicode frontend: NFKD, ASCII dashes and
        # quotation marks, language delimiters, and punctuation at the end.
        if self.stress is not None:
            text = self.stress.annotate(text)
        text = unicodedata.normalize("NFKD", text)
        # Ebooks carry invisible formatting: soft hyphens (hyphenation hints —
        # the word must be spoken whole), zero-width spaces/joiners, BOMs.
        # None of them are pronounceable; strip them before the whitelist.
        text = re.sub(r"[\u00ad\u200b-\u200f\u2060-\u2064\u180e\ufeff]", "", text)
        text = re.sub(r"[\U0001f300-\U0001faff\u2600-\u27bf]", "", text)
        text = text.translate(str.maketrans({"—": "-", "–": "-", "‑": "-", "“": '"', "”": '"', "„": '"',
                                           "‘": "'", "’": "'", "´": "'", "`": "'", "_": " ",
                                           "[": " ", "]": " ", "|": " ", "/": " ", "#": " "}))
        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            raise ValueError("Empty Supertonic text")
        if text[-1] not in ".!?;:,'\")]}…»":
            text += "."
        wrapped = "<uk>" + text + "</uk>"
        unknown = sorted({char for char in wrapped
                          if ord(char) >= len(self.indexer) or self.indexer[ord(char)] < 0})
        if unknown:
            detail = ", ".join(f"U+{ord(char):04X} {char!r}" for char in unknown[:5])
            raise ValueError(f"Supertonic text contains unsupported character(s): {detail}")
        values = [self.indexer[ord(char)] for char in wrapped]
        length = len(values)
        if self.use_npu and length > SHAPE:
            return None
        return values

    @staticmethod
    def pad(values, width):
        length = len(values)
        ids = np.zeros((1, width), dtype=np.int64)
        ids[0, :length] = values
        mask = (np.arange(width) < length).astype(np.float32).reshape(1, 1, width)
        return ids, mask

    def stream(self, text, speaker, speed=1.0):
        values = self.encode(text)
        if values is None:
            yield from self.split(text, speaker, speed)
            return
        dp, ttl = self.styles[speaker]
        candidates = [size for size in self.buckets if size >= len(values)] if self.use_npu else [0]
        for shape in candidates:
            self.load(shape)
            ids, text_mask = self.pad(values, shape or len(values))
            duration = float(self.run("duration_predictor", ("text_ids", "style_dp", "text_mask"),
                                      [ids, dp, text_mask], shape).reshape(-1)[0]) / speed
            if not 0 < duration <= 180:
                raise RuntimeError("Invalid Supertonic predicted duration")
            samples = int(duration * self.rate)
            length = (samples + self.chunk_size - 1) // self.chunk_size
            if not shape or length <= shape:
                break
        else:
            yield from self.split(text, speaker, speed)
            return
        text_emb = self.run("text_encoder", ("text_ids", "style_ttl", "text_mask"), [ids, ttl, text_mask], shape)
        # The CPU estimator accepts dynamic shapes. Remove static NPU padding
        # from its inputs so it matches the original model and avoids wasted work.
        text_emb = text_emb[:, :, :len(values)]
        text_mask = text_mask[:, :, :len(values)]
        mask = np.ones((1, 1, length), dtype=np.float32)
        latent = self.rng.standard_normal((1, self.latent_dim, length), dtype=np.float32)
        total = np.array([self.steps], dtype=np.float32)
        for step in range(self.steps):
            current = np.array([step], dtype=np.float32)
            latent = self.run("vector_estimator",
                              ("noisy_latent", "text_emb", "style_ttl", "latent_mask", "text_mask", "current_step", "total_step"),
                              [latent, text_emb, ttl, mask, text_mask, current, total], shape)
        if shape:
            padded = np.zeros((1, self.latent_dim, shape), dtype=np.float32)
            padded[:, :, :length] = latent
            latent = padded
        audio = self.run("vocoder", ("latent",), [latent], shape).reshape(-1)
        if audio.size < samples:
            raise RuntimeError("Supertonic vocoder returned incomplete audio")
        yield audio[:samples]

    def split(self, text, speaker, speed):
        words = text.split()
        if len(words) < 2:
            raise ValueError("Supertonic utterance exceeds the fixed-shape model")
        middle = len(words) // 2
        yield from self.stream(" ".join(words[:middle]), speaker, speed)
        yield np.zeros(int(self.rate * .12), dtype=np.float32)
        yield from self.stream(" ".join(words[middle:]), speaker, speed)

    def close(self):
        if self.use_npu:
            for runners in self.runners.values():
                for runner in runners.values():
                    runner.release()
        self.runners.clear()
        self.estimator = None
