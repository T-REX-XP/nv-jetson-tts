"""RTF spike for the mova-tts GGUF engine on the Orange Pi CM5 (RK3588 CPU, llama.cpp).

Runs the model through the prescribed mova-tts package (llama.cpp computes the
logits, the package samples exactly like Hugging Face generate() and decodes
with the NeuCodec ONNX decoder) over the fixed Ukrainian paragraph set from
`results/direction-benchmark/fixtures/`, and writes `results/mova-tts/rtf-cm5.json`.
Median RTF over the repeats gates the batch-lane engine: > 20 stops the change
(openspec ukrainian-front-end-completion, task 2.1).

Usage on the CM5 host (python3.13 venv, not container):

    python src/benchmarks/mova_rtf_cm5.py --gguf ~/mova-models/mova-tts-Q8_0.gguf \
        --revision 281164c6b17fff77d5fdcc28db20ea19ee4c812b \
        --out results/mova-tts/rtf-cm5.json

With the NeuCodec decoder pre-seeded in the Hugging Face cache run it with
`HF_HUB_OFFLINE=1`; otherwise a token accepted on the gated decoder repo is
required. `--threads` defaults to the performance-core count (cpu_count / 2),
matching the mova-tts package's own default.
"""
import argparse
import hashlib
import json
import os
import platform
import statistics
import sys
import time
from importlib.metadata import version
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repository root

FIXTURES = Path("results/direction-benchmark/fixtures")
SR = 24_000                    # mova-tts output sample rate


def paragraphs(fixtures):
    """The fixed reference paragraphs: the war-prologue narration and the
    explicit-tags chapter clips joined, both from the direction benchmark."""
    tags = json.loads((fixtures / "explicit-tags.json").read_text(encoding="utf-8"))
    joined = " ".join(clip["text"] for clip in tags["book"]["chapters"][0]["clips"])
    war = (fixtures / "war-prologue.txt").read_text(encoding="utf-8").strip()
    return [("war-prologue", war), ("explicit-tags-joined", joined)]


def sha256(path, chunk=1 << 20):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for block in iter(lambda: file.read(chunk), b""):
            digest.update(block)
    return digest.hexdigest()


def package_versions():
    packages = {"mova_tts": version("mova-tts")}
    for module in ("llama_cpp", "torch", "onnxruntime", "ctranslate2"):
        try:
            packages[module] = version(module)
        except Exception:
            packages[module] = None
    return packages


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gguf", default=os.path.expanduser("~/mova-models/mova-tts-Q8_0.gguf"))
    parser.add_argument("--revision", default=None, help="pinned Mikhailo/mova-tts revision of the GGUF")
    parser.add_argument("--fixtures", type=Path, default=FIXTURES,
                        help="fixture directory (default: repo results/direction-benchmark/fixtures)")
    parser.add_argument("--out", type=Path, default=Path("results/mova-tts/rtf-cm5.json"))
    parser.add_argument("--device", default="cpu", choices=("cpu", "auto"))
    parser.add_argument("--threads", type=int, default=max((os.cpu_count() or 2) // 2, 1),
                        help="generation threads (default: performance cores, cpu_count / 2)")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--voice", default="tetiana")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    from mova_tts import MovaTTS, preset

    args.out.parent.mkdir(parents=True, exist_ok=True)
    load_started = time.monotonic()
    tts = MovaTTS(model=args.gguf, device=args.device, threads=args.threads, seed=args.seed)
    voice = preset(args.voice)
    load_seconds = time.monotonic() - load_started

    report = {"gate": {"threshold": 20, "metric": "median RTF over all repeats"},
              "environment": {"machine": platform.machine(), "cpu_count": os.cpu_count(),
                              "threads": args.threads, "device": args.device,
                              "python": sys.version.split()[0], "packages": package_versions(),
                              "hf_hub_offline": os.environ.get("HF_HUB_OFFLINE", "") == "1"},
              "model": {"gguf": str(args.gguf), "gguf_sha256": sha256(args.gguf),
                        "gguf_bytes": os.path.getsize(args.gguf), "revision": args.revision,
                        "load_seconds": round(load_seconds, 2), "voice_preset": args.voice,
                        "seed": args.seed, "watermark": tts.watermarker is not None},
              "paragraphs": []}
    all_rtfs = []
    for name, text in paragraphs(args.fixtures):
        # Warm-up: first-touch loads (frontend models, stress caches) are not measured.
        warm = tts.synthesize(text, voice)
        if not warm.size or not warm.any():
            raise RuntimeError(f"warm-up for {name} produced no audio")
        runs, wav = [], None
        for repeat in range(args.repeats):
            started = time.monotonic()
            wav = tts.synthesize(text, voice)
            wall = time.monotonic() - started
            audio = wav.size / SR
            if not wav.size or audio <= 0:
                raise RuntimeError(f"{name} repeat {repeat} produced no audio")
            runs.append({"repeat": repeat, "wall_seconds": round(wall, 3),
                         "audio_seconds": round(audio, 3), "rtf": round(wall / audio, 3),
                         "last_ok": bool(getattr(tts, "last_ok", True))})
            all_rtfs.append(runs[-1]["rtf"])
        tts.save(wav, str(args.out.parent / f"{name}-repeat.wav"))
        report["paragraphs"].append({"name": name, "chars": len(text),
                                     "audio_seconds": round(wav.size / SR, 3),
                                     "repeats": runs,
                                     "median_rtf": round(statistics.median(r["rtf"] for r in runs), 3),
                                     "sample_wav": f"{name}-repeat.wav"})
    report["median_rtf"] = round(statistics.median(all_rtfs), 3)
    report["max_rtf"] = max(all_rtfs)
    report["gate"]["median_rtf"] = report["median_rtf"]
    report["gate"]["passed"] = report["median_rtf"] <= report["gate"]["threshold"]
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"median_rtf": report["median_rtf"],
                      "gate_passed": report["gate"]["passed"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
