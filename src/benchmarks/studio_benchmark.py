"""Measure a small Ukrainian scene with alternating audiobook voices on real hardware."""

import argparse
import gzip
import json
import platform
import statistics
import sys
import threading
import time
from pathlib import Path

import numpy as np
import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repository root

from src.benchmarks.benchmark import CACHE, MODELS, session_options, write_audio


SCENE = [
    ("narrator", "За вікном кружляв сніг, а в старому будинку потріскували дрова у каміні."),
    ("woman", "Невже ти справді повернувся? Я чекала на тебе весь вечір."),
    ("man", "Так. Дорога була довгою, та нарешті я вдома."),
    ("narrator", "Олена усміхнулася й тихо поставила на стіл дві чашки гарячого чаю."),
    ("woman", "Сідай біля вогню. Розкажи мені все по порядку."),
    ("man", "Спочатку послухай, що сталося вчора на вокзалі."),
]


def load_holos(args):
    from ipa_uk import ipa
    from liltts import stress_lite, ukrainian

    sys.path.insert(0, str(CACHE / "holos" / "holos_onnx" / "python" / "src"))
    from holos_onnx import HolosTTS

    lexicon = stress_lite.install(gzip.decompress((MODELS / "liltts/stress.bin.gz").read_bytes()))
    stressifier = stress_lite.DictionaryStress(lexicon, stress_symbol="´")
    pack = MODELS / "holos-int8/studio-voices-ids.npz"
    with np.load(pack) as data:
        profiles = dict(zip(data["names"].tolist(), data["values"].copy()))
    voices = {"narrator": "male-baritone-mature-warm", "woman": "female-mezzo-young-light",
              "man": "male-bass-adult-ringing"}
    model = HolosTTS(MODELS / "holos-int8", streaming=False, providers=["CPUExecutionProvider"],
                     session_options=session_options(args))

    def speak(role, text):
        phonemes = ipa(stressifier(ukrainian.normalize(text).replace("ˈ", "´")))
        return model.generate(phonemes, voice=profiles[voices[role]])

    return speak, model.sample_rate, voices


def load_mova(args):
    from mova_tts import MovaTTS, preset

    model = MovaTTS(quant="Q4_K_M", device="cpu", threads=args.threads, seed=42)
    voices = {"narrator": "mykyta", "woman": "tetiana", "man": "oleksa"}
    return lambda role, text: model.synthesize(text, preset(voices[role])), 24000, voices


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("engine", choices=["holos-int8", "mova-q4"])
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--output", type=Path, default=Path("results/studio-nano"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    process = psutil.Process()
    peak = [process.memory_info().rss]
    min_available = [psutil.virtual_memory().available]
    stop = threading.Event()

    def sample():
        while not stop.wait(0.1):
            peak[0] = max(peak[0], process.memory_info().rss)
            min_available[0] = min(min_available[0], psutil.virtual_memory().available)

    sampler = threading.Thread(target=sample, daemon=True)
    sampler.start()
    try:
        started = time.monotonic()
        speak, rate, voices = (load_holos if args.engine == "holos-int8" else load_mova)(args)
        load_time = time.monotonic() - started

        def render_scene(save=False):
            start = time.monotonic()
            audio, turns = [], []
            for role, text in SCENE:
                t = time.monotonic()
                samples = np.asarray(speak(role, text), dtype=np.float32).reshape(-1)
                if not samples.size or not np.isfinite(samples).all() or np.max(np.abs(samples)) < 1e-5:
                    raise ValueError(f"Invalid audio for {role}")
                turns.append({"role": role, "voice": voices[role], "seconds": time.monotonic()-t,
                              "audio_seconds": len(samples)/rate})
                audio.append(samples)
                audio.append(np.zeros(int(rate * 0.18), dtype=np.float32))
            samples = np.concatenate(audio)
            duration = len(samples) / rate
            elapsed = time.monotonic() - start
            if save:
                write_audio(args.output / f"{args.engine}-scene.wav", samples, rate)
            return {"seconds": elapsed, "audio_seconds": duration, "rtf": elapsed / duration, "turns": turns}

        cold = render_scene(save=True)
        trials = [render_scene() for _ in range(args.repeats)]
        report = {"engine": args.engine, "device": platform.machine(), "threads": args.threads,
                  "sample_rate": rate, "scene_characters": sum(len(text) for _, text in SCENE),
                  "voices": voices, "load_seconds": load_time, "cold_scene": cold, "warm_trials": trials,
                  "warm_median_rtf": statistics.median(x["rtf"] for x in trials),
                  "peak_process_mib": peak[0]/1024**2, "minimum_system_available_mib": min_available[0]/1024**2}
        (args.output / f"{args.engine}-scene.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print(json.dumps({k:v for k,v in report.items() if k not in ("cold_scene", "warm_trials")}, indent=2, ensure_ascii=False))
    finally:
        stop.set()
        sampler.join()


if __name__ == "__main__":
    main()
