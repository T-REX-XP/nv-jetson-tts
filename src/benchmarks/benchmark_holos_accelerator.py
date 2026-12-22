"""Capture real Holos windows and benchmark the physical Jetson CUDA decoder."""

import argparse
import json
from pathlib import Path
import sys
import time
import wave

import numpy as np
import onnxruntime as ort

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repository root

from src.engines.holos_accelerated import CudaWindow, windows


TEXT = "Жив собі в однім лісі Лис Микита, хитрий-прехитрий. Він пішов шукати їжу."


def wav(path, audio, rate):
    with wave.open(str(path), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(rate)
        file.writeframes(np.clip(audio * 32767, -32768, 32767).astype("<i2").tobytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--research", type=Path, default=Path.cwd())
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = args.research.resolve()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(root / "bot"))
    from tts_worker import Runtime

    runtime = Runtime(root)
    runtime.select("holos-int8")
    model = runtime.model
    model.streaming = model.manifest["streaming"]
    options = ort.SessionOptions()
    options.intra_op_num_threads = 3
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    model.source_session = ort.InferenceSession(
        str(model.model_dir / model.streaming["source"]), options, providers=["CPUExecutionProvider"]
    )
    voice = runtime.holos_voices["male-baritone-mature-warm"]
    phonemes = runtime.holos_ipa(runtime.dictionary_stress(runtime.normalize(TEXT).replace("ˈ", "´")))
    started = time.monotonic()
    encoded = model._encode(phonemes, voice, 1.0)
    encoder_time = time.monotonic() - started
    started = time.monotonic()
    items = list(windows(model, encoded))
    prep_time = time.monotonic() - started
    for i, (original, aligned, trim) in enumerate(items):
        np.savez(out / f"window-{i:02}.npz", **original, **{"index_select": aligned["index_select"]},
                 crop=np.array([trim.start, trim.stop]))
    print("Capture", len(items), "windows", encoder_time, prep_time, flush=True)
    started = time.monotonic()
    gpu = CudaWindow(root, out / "cuda-profile")
    load = time.monotonic() - started
    trials = []
    try:
        for trial in range(2):
            times, chunks = [], []
            for _, aligned, crop in items:
                started = time.monotonic()
                chunk = gpu.decode(aligned)[crop]
                times.append(time.monotonic() - started)
                chunks.append(chunk)
                print("CUDA window", trial + 1, len(chunks), times[-1], flush=True)
            trials.append(times)
        output = np.concatenate(chunks)
        wav(out / "holos-cuda.wav", output, model.sample_rate)
        np.save(out / "holos-cuda.npy", output)
    finally:
        gpu.close()
    report = {"text": TEXT, "audio_seconds": len(output)/model.sample_rate,
              "encoder_prosody_seconds": encoder_time, "source_and_windows_seconds": prep_time,
              "cuda_load_seconds": load, "first_pass_window_seconds": trials[0], "cuda_window_seconds": times,
              "first_audio_seconds_warm": encoder_time+prep_time+times[0],
              "total_seconds_warm": encoder_time+prep_time+sum(times)}
    (out / "benchmark.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print(json.dumps(report, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
