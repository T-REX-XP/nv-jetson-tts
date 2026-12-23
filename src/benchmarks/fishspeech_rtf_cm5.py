"""RTF spike for the fish-speech-1.5-ukrainian engine on the Orange Pi CM5 (RK3588 CPU, PyTorch).

Runs the skypro1111/fish-speech-1.5-ukrainian merged checkpoint (dual-AR LLaMA
text -> semantic tokens + firefly-gan VQGAN codec decode) through the upstream
fish-speech v1.5.0 inference code over the fixed Ukrainian paragraph set from
`results/direction-benchmark/fixtures/`, and writes `results/fishspeech/rtf-cm5.json`
plus a script-generated README.md carrying the gate decision. Median RTF over the
timed repeats gates the batch-lane engine: > 20 stops the change
(openspec fish-speech-uk-engine, tasks 1.1-1.2).

Usage on the CM5 host (~/fish-venv, host Python, not container):

    python src/benchmarks/fishspeech_rtf_cm5.py \
        --fish-repo ~/fish-speech --checkpoint ~/fish-models/ukrainian \
        --out results/fishspeech/rtf-cm5.json

Wall time per repeat is the honest end-to-end pipeline: the dual-AR LLaMA
generates semantic tokens (chunked long-form, random timbre - the repo ships no
reference audio), then the VQGAN decoder turns the semantic tokens into audio.
Both stages are timed separately and summed into the RTF. The LLaMA is unloaded
before the VQGAN decoder loads so one model is resident at a time on the 8 GB
board. No voice prompt is used: the spike gates speed, not speaker identity.
"""
import argparse
import gc
import hashlib
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from importlib.metadata import version
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repository root

FIXTURES = Path("results/direction-benchmark/fixtures")
CODEC_SAMPLE_RATE = 44_100  # firefly-gan-vq-fsq-8x1024-21hz output (re-read from the model)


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
    packages = {}
    for module in ("torch", "torchaudio", "transformers", "tiktoken", "numpy",
                   "soundfile", "hydra", "pytorch_lightning"):
        try:
            packages[module] = version(module if module != "hydra" else "hydra-core")
        except Exception:
            packages[module] = None
    return packages


def cpu_model():
    parts = set()
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition(":")
            if key.strip() in ("model name", "Hardware", "CPU part"):
                parts.add(value.strip())
    except Exception:
        pass
    return sorted(parts)[:4]


def available_memory_mb():
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    except Exception:
        pass
    return None


def peak_rss_mb():
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmHWM:"):
                return int(line.split()[1]) // 1024
    except Exception:
        pass
    return None


def drop_page_cache_ok():
    return os.system("sync; echo 3 > /proc/sys/vm/drop_caches 2>/dev/null") == 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fish-repo", type=Path, default=Path("~/fish-speech").expanduser(),
                        help="fish-speech v1.5.0 checkout (provides fish_speech/ and tools/)")
    parser.add_argument("--checkpoint", type=Path, default=Path("~/fish-models/ukrainian").expanduser(),
                        help="checkpoint dir: config.json model.pth special_tokens.json tokenizer.tiktoken firefly-gan-*.pth")
    parser.add_argument("--fixtures", type=Path, default=FIXTURES,
                        help="fixture directory (default: repo results/direction-benchmark/fixtures)")
    parser.add_argument("--out", type=Path, default=Path("results/fishspeech/rtf-cm5.json"))
    parser.add_argument("--precision", default="bf16", choices=("bf16", "fp32"))
    parser.add_argument("--threads", type=int, default=max((os.cpu_count() or 2) // 2, 1),
                        help="torch threads (default: performance cores, cpu_count / 2)")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--chunk-length", type=int, default=100)
    parser.add_argument("--temperature", type=float, default=0.7)
    parser.add_argument("--top-p", type=float, default=0.7)
    parser.add_argument("--repetition-penalty", type=float, default=1.2)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--abort-rtf-above", type=float, default=100.0,
                        help="stop measuring once a timed repeat RTF exceeds this "
                             "(gate is lost anyway; saves hours at hopeless RTFs)")
    parser.add_argument("--drop-caches", action="store_true", default=False,
                        help="drop page cache between paragraphs (root)")
    args = parser.parse_args()

    sys.path.insert(0, str(args.fish_repo))
    import torch
    import soundfile as sf
    import numpy as np
    from tools.llama.generate import generate_long, load_model as load_llama
    from tools.vqgan.inference import load_model as load_vqgan

    args.out.parent.mkdir(parents=True, exist_ok=True)
    work = args.out.parent / ".rtf-work"
    work.mkdir(exist_ok=True)

    torch.set_num_threads(args.threads)
    try:
        torch.set_num_interop_threads(1)
    except RuntimeError:
        pass

    try:
        fish_revision = subprocess.run(
            ["git", "-C", str(args.fish_repo), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=15).stdout.strip()
    except Exception:
        fish_revision = ""

    precision = torch.bfloat16 if args.precision == "bf16" else torch.float32
    mem_before = available_memory_mb()
    if args.drop_caches and drop_page_cache_ok():
        mem_before = available_memory_mb()

    load_started = time.monotonic()
    model, decode_one_token = load_llama(args.checkpoint, "cpu", precision)
    with torch.device("cpu"):
        model.setup_caches(max_batch_size=1, max_seq_len=model.config.max_seq_len,
                           dtype=next(model.parameters()).dtype)
    load_seconds = time.monotonic() - load_started
    sample_rate = int(model.spec_transform.sample_rate) if hasattr(model, "spec_transform") else CODEC_SAMPLE_RATE
    vqgan_path = args.checkpoint / "firefly-gan-vq-fsq-8x1024-21hz-generator.pth"
    torch.manual_seed(args.seed)

    report = {
        "gate": {"threshold": 20, "metric": "median RTF over all timed repeats (LLaMA generation + VQGAN decode)"},
        "environment": {"machine": platform.machine(), "cpu_model": cpu_model(),
                        "cpu_count": os.cpu_count(), "threads": torch.get_num_threads(),
                        "device": "cpu", "python": sys.version.split()[0],
                        "torch_version": torch.__version__, "precision": args.precision,
                        "packages": package_versions(), "fish_repo": str(args.fish_repo),
                        "fish_revision": fish_revision,
                        "available_memory_mb_before_load": mem_before},
        "model": {"checkpoint_dir": str(args.checkpoint),
                  "files": {}, "load_seconds": round(load_seconds, 2),
                  "voice_mode": "random timbre (no reference audio; repo ships none)",
                  "sampling": {"temperature": args.temperature, "top_p": args.top_p,
                               "repetition_penalty": args.repetition_penalty,
                               "chunk_length": args.chunk_length, "seed": args.seed,
                               "compile": False},
                  "sample_rate": sample_rate,
                  "abort_rtf_above": args.abort_rtf_above},
        "paragraphs": []}
    for name in ("model.pth", "firefly-gan-vq-fsq-8x1024-21hz-generator.pth"):
        path = args.checkpoint / name
        if path.exists():
            report["model"]["files"][name] = {"bytes": path.stat().st_size, "sha256": sha256(path)}

    all_rtfs, aborted = [], None

    def timed_generation(text):
        started = time.monotonic()
        codes = []
        for response in generate_long(model=model, device="cpu", decode_one_token=decode_one_token,
                                      text=text, num_samples=1, max_new_tokens=0,
                                      top_p=args.top_p, repetition_penalty=args.repetition_penalty,
                                      temperature=args.temperature, compile=False,
                                      iterative_prompt=True, chunk_length=args.chunk_length,
                                      prompt_text=None, prompt_tokens=None):
            if response.action == "sample":
                codes.append(response.codes)
        wall = time.monotonic() - started
        return torch.cat(codes, dim=1), wall

    for name, text in paragraphs(args.fixtures):
        # Warm-up (unmeasured): first-touch caches, thread pools, allocator.
        warm_codes, warm_wall = timed_generation(text)
        warm_rtf_estimated = warm_wall / (warm_codes.shape[1] / 21.5)  # rough, 21.5 tokens/s codec
        report.setdefault("warmup", {})[name] = {
            "wall_seconds": round(warm_wall, 3),
            "tokens": int(warm_codes.shape[1]),
            "rtf_estimate_from_21_5_hz": round(warm_rtf_estimated, 3)}
        if warm_rtf_estimated > args.abort_rtf_above:
            aborted = {"paragraph": name, "stage": "warmup",
                       "rtf_estimate": round(warm_rtf_estimated, 3),
                       "reason": f"warm-up RTF estimate > {args.abort_rtf_above}; "
                                 "one measured repeat follows, then measurement stops"}
            break
        if args.drop_caches:
            drop_page_cache_ok()

        runs = []
        for repeat in range(args.repeats):
            codes, gen_wall = timed_generation(text)
            np.save(work / f"{name}-{repeat}.npy", codes.cpu().numpy())
            runs.append({"repeat": repeat, "gen_wall_seconds": round(gen_wall, 3),
                         "tokens": int(codes.shape[1])})
            if gen_wall / (codes.shape[1] / 21.5) > args.abort_rtf_above:
                aborted = {"paragraph": name, "repeat": repeat,
                           "reason": f"token RTF estimate > {args.abort_rtf_above}"}
                break
        (work / f"{name}-meta.json").write_text(
            json.dumps({"name": name, "chars": len(text), "runs": runs}, ensure_ascii=False),
            encoding="utf-8")
        if aborted:
            break

    del model
    gc.collect()
    if args.drop_caches:
        drop_page_cache_ok()
    mem_mid = available_memory_mb()

    vqgan_load_started = time.monotonic()
    vqgan = load_vqgan("firefly_gan_vq", vqgan_path, device="cpu")
    vqgan_load_seconds = time.monotonic() - vqgan_load_started
    report["model"]["vqgan_load_seconds"] = round(vqgan_load_seconds, 2)
    report["model"]["sample_rate"] = int(vqgan.spec_transform.sample_rate)
    sample_rate = int(vqgan.spec_transform.sample_rate)

    for meta_file in sorted(work.glob("*-meta.json")):
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        name, runs = meta["name"], meta["runs"]
        entry = {"name": name, "chars": meta["chars"], "repeats": [], "sample_wav": None}
        for run in runs:
            codes = np.load(work / f"{name}-{run['repeat']}.npy")
            started = time.monotonic()
            feature_lengths = torch.tensor([codes.shape[1]], dtype=torch.long)
            fake_audios, _ = vqgan.decode(indices=torch.from_numpy(codes).long()[None],
                                          feature_lengths=feature_lengths)
            decode_wall = time.monotonic() - started
            audio = fake_audios.shape[-1] / sample_rate
            wall = run["gen_wall_seconds"] + decode_wall
            rtf = wall / audio if audio > 0 else float("inf")
            run["decode_wall_seconds"] = round(decode_wall, 3)
            run["wall_seconds"] = round(wall, 3)
            run["audio_seconds"] = round(audio, 3)
            run["rtf"] = round(rtf, 3)
            if audio <= 0:
                raise RuntimeError(f"{name} repeat {run['repeat']} produced no audio")
            all_rtfs.append(rtf)
            entry["repeats"].append(run)
        last = runs[-1]["repeat"]
        codes = np.load(work / f"{name}-{last}.npy")
        fake_audios, _ = vqgan.decode(indices=torch.from_numpy(codes).long()[None],
                                      feature_lengths=torch.tensor([codes.shape[1]], dtype=torch.long))
        wav_path = args.out.parent / f"{name}-repeat.wav"
        sf.write(wav_path, fake_audios[0, 0].float().cpu().numpy(), sample_rate)
        entry["sample_wav"] = wav_path.name
        audio = fake_audios.shape[-1] / sample_rate
        entry["audio_seconds"] = round(audio, 3)
        entry["median_rtf"] = round(statistics.median(r["rtf"] for r in runs), 3)
        entry["repeats"] = runs
        report["paragraphs"].append(entry)

    report["median_rtf"] = round(statistics.median(all_rtfs), 3) if all_rtfs else None
    report["max_rtf"] = round(max(all_rtfs), 3) if all_rtfs else None
    report["environment"]["available_memory_mb_after_generation"] = mem_mid
    report["environment"]["peak_rss_mb"] = peak_rss_mb()
    if aborted:
        report["early_abort"] = aborted
    report["gate"]["median_rtf"] = report["median_rtf"]
    report["gate"]["passed"] = report["median_rtf"] is not None and report["median_rtf"] <= 20
    report["gate"]["note"] = ("aborted early - collected repeats alone decide the gate" 
                              if aborted else "all planned repeats measured")

    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_readme(args.out.parent / "README.md", report)
    print(json.dumps({"median_rtf": report["median_rtf"], "gate_passed": report["gate"]["passed"],
                      "early_abort": bool(aborted)}, ensure_ascii=False))


def write_readme(path, report):
    env = report["environment"]
    lines = ["# fish-speech-uk RTF spike on the CM5 (script-generated)", "",
             f"Decision: **{'PROCEED' if report['gate']['passed'] else 'STOP'}** - "
             f"median RTF {report['median_rtf']} vs gate <= {report['gate']['threshold']} "
             f"({report['gate']['metric']}; {report['gate']['note']}).", "",
             "| paragraph | chars | audio s | repeats (RTF) | median RTF |",
             "|---|---|---|---|---|"]
    for p in report["paragraphs"]:
        repeats = ", ".join(str(r["rtf"]) for r in p["repeats"])
        lines.append(f"| {p['name']} | {p['chars']} | {p['audio_seconds']} | {repeats} | {p['median_rtf']} |")
    lines += ["",
              f"Environment: {env['machine']} {env['cpu_model']}, {env['cpu_count']} cpus, "
              f"{env['threads']} torch threads, Python {env['python']}, torch {env['torch_version']} "
              f"({env['precision']}), peak RSS {env['peak_rss_mb']} MB.", "",
              "Model: skypro1111/fish-speech-1.5-ukrainian merged checkpoint (dual-AR LLaMA + "
              "firefly-gan VQGAN), fish-speech "
              f"{env['fish_revision']}, voice: {report['model']['voice_mode']}, sampling "
              f"{report['model']['sampling']}.", "",
              "Evidence: rtf-cm5.json, sample WAVs next to this file. Generated by "
              "src/benchmarks/fishspeech_rtf_cm5.py; not hand-edited.", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
