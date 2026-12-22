"""Compare warm CPU and physical RK3588 NPU decoding using identical Piper streams."""

import argparse
import json
import re
import statistics
import threading
import time
import wave
from pathlib import Path
import sys

import numpy as np
import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repository root

from src.engines.rk_piper import StreamingPiper

TEXT = (
    "За вікном кружляв сніг, а в старому будинку потріскували дрова у каміні. "
    "Невже ти справді повернувся? Я чекала на тебе весь вечір. "
    "Так. Дорога була довгою, та нарешті я вдома. "
    "Олена усміхнулася й тихо поставила на стіл дві чашки гарячого чаю. "
    "Сідай біля вогню. Розкажи мені все по порядку. "
    "Спочатку послухай, що сталося вчора на вокзалі."
)


def telemetry():
    try:
        load = [int(x) for x in re.findall(r"Core\d+:\s*(\d+)%", Path("/sys/kernel/debug/rknpu/load").read_text())]
    except OSError:
        load = []
    temperatures = {}
    for zone in Path("/sys/class/thermal").glob("thermal_zone*"):
        try:
            temperatures[(zone / "type").read_text().strip()] = int((zone / "temp").read_text()) / 1000
        except (OSError, ValueError):
            pass
    return {"npu": load, "temperatures_c": temperatures}


def render(engine):
    start = time.monotonic()
    cpu_start = time.process_time()
    first = None
    clips = []
    readings = []
    stop = threading.Event()
    process = psutil.Process()

    def monitor():
        while not stop.is_set():
            reading = telemetry()
            reading["rss_mib"] = process.memory_info().rss / 1024**2
            readings.append(reading)
            stop.wait(0.025)

    thread = threading.Thread(target=monitor, daemon=True)
    thread.start()
    try:
        for chunk in engine.stream(TEXT, speaker=1 if engine.config.num_speakers > 1 else 0, deterministic=True):
            if first is None:
                first = time.monotonic() - start
            clips.append(chunk.copy())
    finally:
        stop.set()
        thread.join()
    seconds = time.monotonic() - start
    audio = np.concatenate(clips)
    assert audio.size and np.isfinite(audio).all() and np.max(np.abs(audio)) > 1e-4
    duration = audio.size / engine.rate
    report = {
        "audio_seconds": duration, "wall_seconds": seconds, "speedup": duration / seconds,
        "first_audio_seconds": first, "cpu_seconds": time.process_time() - cpu_start,
        "chunks": len(clips), "peak_rss_mib": max(r["rss_mib"] for r in readings),
        "peak_npu_core_percent": max((max(r["npu"]) for r in readings if r["npu"]), default=None),
        "mean_npu_total_percent": statistics.mean(sum(r["npu"]) for r in readings if r["npu"]) if any(r["npu"] for r in readings) else None,
        "peak_temperature_c": {key: max(r["temperatures_c"].get(key, -100) for r in readings)
                               for key in readings[0]["temperatures_c"]},
    }
    return audio, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", type=Path, default=Path("models"))
    parser.add_argument("--output", type=Path, default=Path("results"))
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    report = {"text_characters": len(TEXT), "device": Path("/proc/device-tree/model").read_text().strip("\0"),
              "npu_driver": Path("/sys/kernel/debug/rknpu/version").read_text().strip(), "voices": {}}
    for name in ("lada", "medium"):
        path = args.models / name
        config = next(path.glob("*.onnx.json"))
        audio_by_device = {}
        results = {}
        for backend, decoder in [("cpu", "decoder-30.onnx"), ("npu", "decoder-30.rknn")]:
            t = time.monotonic()
            model = StreamingPiper(path / "encoder.onnx", path / decoder, config, path / "decoder.onnx")
            model_load = time.monotonic() - t
            try:
                render(model)  # Warm up both encoder and decoder.
                trials = []
                for _ in range(args.repeats):
                    audio, sample = render(model)
                    trials.append(sample)
                audio_by_device[backend] = audio
                with wave.open(str(args.output / f"{name}-{backend}.wav"), "wb") as target:
                    target.setnchannels(1)
                    target.setsampwidth(2)
                    target.setframerate(model.rate)
                    target.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
                results[backend] = {"model_load_seconds": model_load, "trials": trials,
                    "median_speedup": statistics.median(t["speedup"] for t in trials),
                    "median_first_audio_seconds": statistics.median(t["first_audio_seconds"] for t in trials),
                    "median_cpu_seconds": statistics.median(t["cpu_seconds"] for t in trials)}
            finally:
                model.close()
        cpu, npu = audio_by_device["cpu"], audio_by_device["npu"]
        if cpu.shape == npu.shape:
            results["parity"] = {"samples": int(cpu.size), "correlation": float(np.corrcoef(cpu, npu)[0, 1]),
                                 "max_error": float(np.max(np.abs(cpu-npu)))}
        report["voices"][name] = results
        print(json.dumps({name: results}, ensure_ascii=False), flush=True)
    (args.output / "cm5-benchmark.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
