"""Verify fixed RKNN windows on physical RK3588 against captured FP32 speech."""

import argparse
import json
import time
from pathlib import Path
import wave

import numpy as np
from rknnlite.api import RKNNLite


NAMES = ("index_select", "f0", "energy", "source", "voice")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("windows", type=Path)
    parser.add_argument("--vocoder", type=Path, help="CPU vocoder after the NPU acoustic network")
    parser.add_argument("--acoustic-reference", type=Path, help="FP32 acoustic network for stage comparison")
    args = parser.parse_args()
    runner = RKNNLite()
    if runner.load_rknn(str(args.model)) != 0:
        raise RuntimeError("Cannot load Holos NPU decoder")
    if runner.init_runtime(core_mask=RKNNLite.NPU_CORE_0_1_2) != 0:
        raise RuntimeError("Cannot initialize Holos NPU decoder")
    vocoder = reference = None
    names = NAMES
    if args.vocoder:
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 4
        opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
        vocoder = ort.InferenceSession(str(args.vocoder), opts, providers=["CPUExecutionProvider"])
        names = ("index_select", "f0", "energy", "voice")
        if args.acoustic_reference:
            reference = ort.InferenceSession(str(args.acoustic_reference), opts, providers=["CPUExecutionProvider"])
    try:
        times, chunks, vocoder_times, feature_correlation, cpu_acoustic_times = [], [], [], [], []
        for path in sorted(args.windows.glob("window-*.npz")):
            with np.load(path) as data:
                inputs = [np.ascontiguousarray(data[name], dtype=np.float32) for name in names]
                start = time.monotonic()
                result = runner.inference(inputs=inputs, data_format=["nchw"] * len(inputs))[0]
                times.append(time.monotonic() - start)
                if vocoder:
                    features = result.reshape(1, 512, 160)
                    if reference:
                        start = time.monotonic()
                        expected_features = reference.run(None, dict(zip(names, inputs)))[0]
                        cpu_acoustic_times.append(time.monotonic() - start)
                        feature_correlation.append(float(np.corrcoef(features.reshape(-1), expected_features.reshape(-1))[0, 1]))
                    start = time.monotonic()
                    result = vocoder.run(None, {"div_4": features, "source": data["source"], "voice": data["voice"]})[0]
                    vocoder_times.append(time.monotonic() - start)
                audio = result.reshape(-1)
                if audio.size != 48000 or not np.isfinite(audio).all():
                    raise RuntimeError(f"Unexpected audio from {path}")
                chunks.append(audio[slice(*data["crop"])])
                print(path.name, times[-1], flush=True)
        actual = np.concatenate(chunks)
        expected = np.load(args.windows / "reference.npy")
        if actual.shape != expected.shape:
            raise RuntimeError(f"Unexpected output shape {actual.shape}")
        report = {"audio_seconds": len(actual) / 24000, "window_seconds": times,
                  "decoder_seconds": sum(times), "correlation": float(np.corrcoef(expected, actual)[0, 1]),
                  "max_error": float(np.max(np.abs(expected - actual)))}
        label = "hybrid" if vocoder else "npu"
        if vocoder:
            report.update(vocoder_seconds=sum(vocoder_times), acoustic_correlation=feature_correlation,
                          cpu_acoustic_seconds=sum(cpu_acoustic_times))
        (args.windows / (label + "-report.json")).write_text(json.dumps(report, indent=2))
        with wave.open(str(args.windows / ("holos-" + label + ".wav")), "wb") as file:
            file.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
            file.writeframes(np.clip(actual * 32767, -32768, 32767).astype("<i2").tobytes())
        print(json.dumps(report), flush=True)
        if report["correlation"] < 0.95:
            raise RuntimeError("NPU output does not agree with the reference waveform")
    finally:
        runner.release()


if __name__ == "__main__":
    main()
