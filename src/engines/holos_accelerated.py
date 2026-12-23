"""Host-side Holos streaming frontend and Jetson native CUDA window bridge."""

import os
import gc
import gzip
from pathlib import Path
import subprocess
import sys

import numpy as np


VOICES = ("male-baritone-mature-warm", "female-mezzo-young-light", "male-bass-adult-ringing")


class CudaWindow:
    def __init__(self, research, profile=None):
        research = Path(research)
        assets = research / ".cache/holos-accelerator"
        runtime = research / ".cache/ort111gpu/onnxruntime-linux-aarch64-gpu-1.11.0/lib"
        env = os.environ.copy()
        env["LD_LIBRARY_PATH"] = str(runtime) + ":" + env.get("LD_LIBRARY_PATH", "")
        args = [str(assets / "holos_cuda"), str(assets / "decoder_cuda.onnx"), "cuda"]
        if profile:
            args.append(str(profile))
        self.process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
        if self.process.stdout.readline() != b"READY\n":
            self.close()
            raise RuntimeError("Holos CUDA decoder could not load")

    def decode(self, feed):
        frames = feed["index_select"].shape[2]
        self.process.stdin.write(f"{frames}\n".encode("ascii"))
        for name in ("index_select", "f0", "energy", "source", "voice"):
            self.process.stdin.write(np.ascontiguousarray(feed[name], dtype="<f4").tobytes())
        self.process.stdin.flush()
        if self.process.stdout.readline() != f"OK {frames * 600}\n".encode("ascii"):
            raise RuntimeError("Holos CUDA decoding failed")
        raw = self.process.stdout.read(frames * 600 * 4)
        if len(raw) != frames * 600 * 4:
            raise RuntimeError("Holos CUDA audio was truncated")
        return np.frombuffer(raw, dtype="<f4")

    def close(self):
        if self.process.poll() is None:
            try:
                self.process.stdin.close()
                self.process.wait(timeout=10)
            except BrokenPipeError:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.process.stdout.close()


def windows(model, encoded):
    """Use upstream context and shift edge windows to a constant width."""
    spec = model.streaming
    step = model.samples_per_frame
    (source,) = model.source_session.run(["source"], {"f0": encoded.f0})
    for start, end, lower, upper in model._stream_windows(
        encoded.frame_to_token.size, int(spec["chunk_frames"]), int(spec["context_frames"]), fixed_width=True
    ):
        original = {
            "acoustic_tokens": encoded.acoustic_tokens,
            "frame_to_token": encoded.frame_to_token[lower:upper],
            "f0": encoded.f0[:, 2*lower:2*upper],
            "energy": encoded.energy[:, 2*lower:2*upper],
            "source": source[:, step*lower:step*upper],
            "voice": encoded.voice,
        }
        aligned = {key: value for key, value in original.items() if key not in ("acoustic_tokens", "frame_to_token")}
        aligned["index_select"] = np.take(encoded.acoustic_tokens, original["frame_to_token"], axis=2)
        begin = step*(start-lower)
        yield original, aligned, slice(begin, begin + step*(end-start))


class HolosRknn:
    """Run acoustic decoding on RK3588, using the original FP32 CPU vocoder."""

    rate = 24000
    max_chars = 240

    def __init__(self, models, research):
        self.models = Path(models)
        self.research = Path(research)
        self.acoustic = None
        self.model = None
        self.vocoder = None

    @staticmethod
    def available(models, research):
        models, research = Path(models), Path(research)
        bundle = research / ".cache/models/holos-int8"
        return (
            all((models / name).is_file() for name in ("acoustic.rknn", "vocoder.onnx"))
            and all((bundle / name).is_file() for name in
                    ("holos_onnx.json", "encoder.onnx", "prosody.onnx", "source.onnx", "decoder_window.onnx",
                     "voices.npz", "studio-voices-ids.npz"))
            and (research / ".cache/models/liltts/stress.bin.gz").is_file()
            and (research / ".cache/holos/holos_onnx/python/src").is_dir()
            and (research / ".cache/liltts/src").is_dir()
        )

    def load(self):
        if self.model is not None:
            return
        import onnxruntime as ort
        from rknnlite.api import RKNNLite
        sys.path.insert(0, str(self.research / ".cache/holos/holos_onnx/python/src"))
        sys.path.insert(0, str(self.research / ".cache/liltts/src"))
        from holos_onnx import HolosTTS
        from ipa_uk import ipa
        from liltts import stress_lite, ukrainian

        self.ipa, self.normalize = ipa, ukrainian.normalize
        lexicon = stress_lite.install(gzip.decompress(
            (self.research / ".cache/models/liltts/stress.bin.gz").read_bytes()))
        dictionary = stress_lite.DictionaryStress(lexicon, stress_symbol="´")
        try:
            from src.engines.ukrainian_stress import UkrainianFrontEnd, build_neural_from_env
        except ImportError:  # flat layout fallback
            from ukrainian_stress import UkrainianFrontEnd, build_neural_from_env
        neural = build_neural_from_env()
        if neural is not None:
            # Context-aware neural marks first; the lexicon fills the rest.
            self.stress = UkrainianFrontEnd(mark="´", neural=neural, dictionary=dictionary)
        else:
            self.stress = dictionary
        bundle = self.research / ".cache/models/holos-int8"
        with np.load(bundle / "studio-voices-ids.npz", allow_pickle=False) as data:
            self.voices = dict(zip(data["names"].tolist(), data["values"].copy()))
        options = ort.SessionOptions()
        options.intra_op_num_threads = 4
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        try:
            self.acoustic = RKNNLite()
            if self.acoustic.load_rknn(str(self.models / "acoustic.rknn")) != 0:
                raise RuntimeError("Cannot load Holos NPU acoustic network")
            if self.acoustic.init_runtime(core_mask=RKNNLite.NPU_CORE_0_1_2) != 0:
                raise RuntimeError("Cannot initialize Holos NPU acoustic network")
            self.vocoder = ort.InferenceSession(str(self.models / "vocoder.onnx"), options,
                                                 providers=["CPUExecutionProvider"])
            self.model = HolosTTS(bundle, streaming=True, session_options=options,
                                  providers=["CPUExecutionProvider"])
        except Exception:
            self.close()
            raise

    def stream(self, text, speaker, speed=1.0):
        self.load()
        phones = self.ipa(self.stress(self.normalize(text).replace("ˈ", "´")))
        encoded = self.model._encode(phones, self.voices[speaker], speed)
        for original, aligned, crop in windows(self.model, encoded):
            if aligned["index_select"].shape[-1] != 80:
                # Short utterances use the upstream dynamic CPU window.
                audio = self.model.decoder_session.run(["audio"], original)[0]
            else:
                inputs = [np.ascontiguousarray(aligned[name], dtype=np.float32)
                          for name in ("index_select", "f0", "energy", "voice")]
                features = self.acoustic.inference(inputs=inputs, data_format=["nchw"] * 4)[0]
                if features.size != 512*160 or not np.isfinite(features).all():
                    raise RuntimeError("Invalid NPU acoustic features")
                audio = self.vocoder.run(["audio"], {"div_4": features.reshape(1, 512, 160),
                                                      "source": aligned["source"], "voice": aligned["voice"]})[0]
            yield np.ascontiguousarray(np.asarray(audio, dtype=np.float32).reshape(-1)[crop])

    def close(self):
        if self.acoustic is not None:
            self.acoustic.release()
        self.acoustic = None
        self.vocoder = None
        self.model = None
        gc.collect()
