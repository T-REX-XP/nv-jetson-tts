"""RTF spike for the fish-speech-1.5-ukrainian engine on the Orange Pi CM5 (RK3588 CPU, PyTorch).

Runs the skypro1111/fish-speech-ukrainian merged checkpoint (dual-AR LLaMA
text -> semantic tokens + firefly-gan VQGAN codec decode) through the upstream
fish-speech v1.5.0 inference code over the fixed Ukrainian paragraph set from
`results/direction-benchmark/fixtures/`, and writes `results/fishspeech/rtf-cm5.json`
plus a script-generated README.md carrying the gate decision. Median RTF over the
timed repeats gates the batch-lane engine: > 20 stops the change
(openspec fish-speech-uk-engine, tasks 1.1-1.2).

Usage on the CM5 host (~/fish-venv, host Python, not container) - three stages,
one process per stage (loading the VQGAN decoder in the generation process after
the LLaMA died silently on this board during the spike, so decode is its own
run; all state flows through results/fishspeech/.rtf-work/):

    python src/benchmarks/fishspeech_rtf_cm5.py encode --prompt-wav-dir results/fishspeech/references
    python src/benchmarks/fishspeech_rtf_cm5.py generate --threads 4
    python src/benchmarks/fishspeech_rtf_cm5.py decode

Voice prompts: without a reference the Ukrainian LoRA stops after a few tokens
(random timbre is unreliable for this fine-tune), so each paragraph is conditioned
on a real Ukrainian utterance of its own text taken from committed repo evidence:
the mova-tts RTF spike rendered the same fixture paragraphs (results/mova-tts/*-repeat.wav,
copied to --prompt-wav-dir). The prompt is trimmed to a production-realistic window
(--prompt-window-seconds, default 10 s) and VQGAN-encoded once per paragraph (timed
separately - per-voice setup, amortized across a book, excluded from RTF); the
prompt text slice is proportional to the audio window.

RTF per repeat is the honest end-to-end pipeline: LLaMA generation (the reference
prefill included, as every chunk in iterative long-form pays it) plus the VQGAN
decode to audio, timed in their own stages and summed. Models run one at a time
(encode stage: VQGAN; generate stage: LLaMA; decode stage: VQGAN) to fit the
8 GB board; page cache is dropped between stages when --drop-caches is passed.

A catastrophe abort (--abort-rtf-above, default 100) stops generation once a
timed repeat's generation-only RTF estimate (nominal 21.5 tokens per audio
second) exceeds it, with the measured evidence kept.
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
PROMPT_WAV_DIR = Path("results/fishspeech/references")
GATE_THRESHOLD = 20
NOMINAL_TOKENS_PER_SECOND = 21.5  # firefly-gan-vq 21 Hz codec frame rate (measured 21.6)
WORK = Path("results/fishspeech/.rtf-work")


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
        for block in iter(file.read, b""):
            digest.update(block)
    return digest.hexdigest()


def package_versions():
    packages = {}
    for module in ("torch", "torchaudio", "transformers", "tiktoken", "numpy",
                   "soundfile", "hydra", "lightning"):
        dist = {"hydra": "hydra-core"}.get(module, module)
        try:
            packages[module] = version(dist)
        except Exception:
            packages[module] = None
    return packages


def cpu_model():
    parts = set()
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition(":")
            if key.strip() in ("model name", "Hardware", "CPU part", "BogoMIPS"):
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


def governor():
    try:
        return Path("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor").read_text().strip()
    except Exception:
        return None


def cpu_freqs_khz():
    freqs = []
    for cpu in range(os.cpu_count() or 0):
        value = None
        try:
            value = int(Path(f"/sys/devices/system/cpu/cpu{cpu}/cpufreq/scaling_cur_freq").read_text())
        except Exception:
            pass
        freqs.append(value)
    return freqs


def base_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fish-repo", type=Path, default=Path("~/fish-speech").expanduser(),
                        help="fish-speech v1.5.0 checkout (provides fish_speech/ and tools/)")
    parser.add_argument("--checkpoint", type=Path, default=Path("~/fish-models/ukrainian").expanduser(),
                        help="checkpoint dir: config.json model.pth special_tokens.json tokenizer.tiktoken firefly-gan-*.pth")
    parser.add_argument("--fixtures", type=Path, default=FIXTURES,
                        help="fixture directory (default: repo results/direction-benchmark/fixtures)")
    parser.add_argument("--out", type=Path, default=Path("results/fishspeech/rtf-cm5.json"))
    parser.add_argument("--drop-caches", action="store_true", default=False,
                        help="drop page cache after loading/unloading models (root)")
    return parser


def use_fish_repo(args):
    sys.path.insert(0, str(args.fish_repo))


def cmd_encode(args):
    use_fish_repo(args)
    import torch
    import torchaudio
    from tools.vqgan.inference import load_model as load_vqgan

    WORK.mkdir(parents=True, exist_ok=True)
    prompts = {}
    vqgan_path = args.checkpoint / "firefly-gan-vq-fsq-8x1024-21hz-generator.pth"
    if args.drop_caches:
        drop_page_cache_ok()
    started_all = time.monotonic()
    vqgan = load_vqgan("firefly_gan_vq", vqgan_path, device="cpu")
    sample_rate = int(vqgan.spec_transform.sample_rate)
    prompts["vqgan_load_seconds"] = round(time.monotonic() - started_all, 2)
    for name, text in paragraphs(args.fixtures):
        wav_path = args.prompt_wav_dir / f"{name}-repeat.wav"
        if not wav_path.exists():
            raise SystemExit(f"missing reference wav: {wav_path}")
        data, sr = sf_read(wav_path)
        audio = torch.from_numpy(data.T)
        if audio.shape[0] > 1:
            audio = audio.mean(0, keepdim=True)
        wav_seconds = audio.shape[1] / sr
        window = min(int(sr * args.prompt_window_seconds), audio.shape[1])
        window_seconds = window / sr
        audio_window = torchaudio.functional.resample(audio[:, :window], sr, sample_rate)
        audios = audio_window[None]
        lengths = torch.tensor([audios.shape[2]], dtype=torch.long)
        started = time.monotonic()
        indices = vqgan.encode(audios, lengths)[0][0]
        encode_seconds = time.monotonic() - started
        chars_for_window = max(20, round(len(text) * window_seconds / wav_seconds))
        prompts[name] = {"source_wav": str(wav_path), "wav_seconds": round(wav_seconds, 2),
                         "window_seconds": round(window_seconds, 2),
                         "chars_for_window": chars_for_window,
                         "prompt_tokens": int(indices.shape[1]),
                         "encode_seconds": round(encode_seconds, 3)}
        torch.save(indices.cpu(), WORK / f"{name}-prompt.pt")
    prompts["sample_rate"] = sample_rate
    prompts["environment"] = {"governor": governor(), "available_memory_mb": available_memory_mb(),
                              "peak_rss_mb": peak_rss_mb()}
    (WORK / "prompts.json").write_text(json.dumps(prompts, ensure_ascii=False, indent=2) + "\n",
                                       encoding="utf-8")
    print(json.dumps({name: p["prompt_tokens"] for name, p in prompts.items()
                      if isinstance(p, dict) and "prompt_tokens" in p}, ensure_ascii=False))


def sf_read(path):
    import soundfile
    return soundfile.read(str(path), dtype="float32", always_2d=True)


def cmd_generate(args):
    use_fish_repo(args)
    import numpy as np
    import torch
    from tools.llama.generate import generate_long, load_model as load_llama

    WORK.mkdir(parents=True, exist_ok=True)
    prompts = json.loads((WORK / "prompts.json").read_text(encoding="utf-8"))
    torch.set_num_threads(args.threads)
    try:
        torch.set_num_interop_threads(1)
    except RuntimeError:
        pass
    precision = torch.bfloat16 if args.precision == "bf16" else torch.float32
    if args.drop_caches:
        drop_page_cache_ok()
    mem_before = available_memory_mb()
    started = time.monotonic()
    model, decode_one_token = load_llama(args.checkpoint, "cpu", precision)
    with torch.device("cpu"):
        model.setup_caches(max_batch_size=1, max_seq_len=model.config.max_seq_len,
                           dtype=next(model.parameters()).dtype)
    load_seconds = time.monotonic() - started
    torch.manual_seed(args.seed)

    state = {"threads": args.threads, "precision": args.precision,
             "torch_version": torch.__version__, "load_seconds": round(load_seconds, 2),
             "available_memory_mb_before_load": mem_before,
             "peak_rss_mb": None, "paragraphs": {}, "aborted": None}
    for name, text in paragraphs(args.fixtures):
        # keep the encoder's native dtype (int32) - conversation.py index-puts
        # prompt tokens into an Int values tensor
        prompt = torch.load(WORK / f"{name}-prompt.pt")
        prompt_text = text[:prompts[name]["chars_for_window"]]

        def timed_generation(model=model, decode_one_token=decode_one_token):
            # explicit default-arg capture: keeps lint happy and freezes the
            # model binding before `del model` at function end
            started = time.monotonic()
            codes = []
            for response in generate_long(model=model, device="cpu",
                                          decode_one_token=decode_one_token, text=text,
                                          num_samples=1, max_new_tokens=0,
                                          top_p=args.top_p, repetition_penalty=args.repetition_penalty,
                                          temperature=args.temperature, compile=False,
                                          iterative_prompt=True, chunk_length=args.chunk_length,
                                          prompt_text=prompt_text, prompt_tokens=prompt):
                if response.action == "sample":
                    codes.append(response.codes)
            wall = time.monotonic() - started
            return torch.cat(codes, dim=1), wall

        # Warm-up (unmeasured): first-touch caches, thread pool, prompt path.
        warm_codes, warm_wall = timed_generation()
        entry = {"chars": len(text), "warmup_wall_seconds": round(warm_wall, 3),
                 "warmup_tokens": int(warm_codes.shape[1]), "repeats": []}
        if args.drop_caches:
            drop_page_cache_ok()
        for repeat in range(args.repeats):
            codes, gen_wall = timed_generation()
            np.save(WORK / f"{name}-{repeat}.npy", codes.cpu().numpy())
            entry["repeats"].append({"repeat": repeat, "gen_wall_seconds": round(gen_wall, 3),
                                     "tokens": int(codes.shape[1])})
            est_rtf = gen_wall / (codes.shape[1] / NOMINAL_TOKENS_PER_SECOND)
            if est_rtf > args.abort_rtf_above:
                state["aborted"] = {"paragraph": name, "repeat": repeat, "stage": "generate",
                                    "reason": f"generation RTF estimate {est_rtf:.1f} > "
                                              f"{args.abort_rtf_above} (nominal "
                                              f"{NOMINAL_TOKENS_PER_SECOND} tokens/s)"}
                break
        state["paragraphs"][name] = entry
        (WORK / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n",
                                         encoding="utf-8")
        if state["aborted"]:
            break
    del model
    gc.collect()
    state["available_memory_mb_after_generate"] = available_memory_mb()
    state["peak_rss_mb"] = peak_rss_mb()
    (WORK / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n",
                                     encoding="utf-8")
    print(json.dumps({name: [r["gen_wall_seconds"] for r in e["repeats"]]
                      for name, e in state["paragraphs"].items()}, ensure_ascii=False))


def cmd_decode(args):
    use_fish_repo(args)
    import numpy as np
    import torch
    from tools.vqgan.inference import load_model as load_vqgan

    prompts = json.loads((WORK / "prompts.json").read_text(encoding="utf-8"))
    state = json.loads((WORK / "state.json").read_text(encoding="utf-8"))
    sample_rate = prompts["sample_rate"]
    vqgan_path = args.checkpoint / "firefly-gan-vq-fsq-8x1024-21hz-generator.pth"
    if args.drop_caches:
        drop_page_cache_ok()
    started = time.monotonic()
    vqgan = load_vqgan("firefly_gan_vq", vqgan_path, device="cpu")
    vqgan_load_seconds = time.monotonic() - started

    all_rtfs, entries = [], []
    DECODE_CHUNK = 256  # tokens (~12 s audio); full blocks OOM on the 8 GB board
    decode_state_path = WORK / "decode-state.json"
    done = json.loads(decode_state_path.read_text(encoding="utf-8")) if decode_state_path.exists() else {}
    only = getattr(args, "only", None)

    try:
        with torch.no_grad():
            for name, entry in state["paragraphs"].items():
                decoded = []
                for run in entry["repeats"]:
                    key = f"{name}|{run['repeat']}"
                    if key in done:
                        decoded.append(done[key])
                        all_rtfs.append(done[key]["rtf"])
                        continue
                    if only and key != only:
                        continue
                    codes = np.load(WORK / f"{name}-{run['repeat']}.npy")
                    print(f"decoding {name} repeat {run['repeat']}: {codes.shape}", flush=True)
                    started = time.monotonic()
                    audio_blocks = []
                    for start in range(0, codes.shape[1], DECODE_CHUNK):
                        block = codes[:, start:start + DECODE_CHUNK]
                        fake_audios, _ = vqgan.decode(indices=torch.from_numpy(block).long()[None],
                                                      feature_lengths=torch.tensor([block.shape[1]], dtype=torch.long))
                        audio_blocks.append(fake_audios[0, 0].float().cpu().numpy())
                        del fake_audios
                        print(f"  chunk {start} decoded {time.monotonic()-started:.1f}s", flush=True)
                    decode_wall = time.monotonic() - started
                    audio = sum(len(b) for b in audio_blocks) / sample_rate
                    wall = run["gen_wall_seconds"] + decode_wall
                    rtf = wall / audio if audio > 0 else float("inf")
                    run["decode_wall_seconds"] = round(decode_wall, 3)
                    run["wall_seconds"] = wall = round(wall, 3)
                    run["audio_seconds"] = round(audio, 3)
                    run["rtf"] = round(rtf, 3)
                    if audio <= 0:
                        raise RuntimeError(f"{name} repeat {run['repeat']} produced no audio")
                    if only and run["repeat"] == 0 or only is None:
                        sf_write(args.out.parent / f"{name}-repeat.wav",
                                 np.concatenate(audio_blocks), sample_rate)
                    done[key] = run
                    decoded.append(run)
                    if only is None:
                        all_rtfs.append(rtf)
                    decode_state_path.write_text(json.dumps(done, ensure_ascii=False, indent=2) + "\n",
                                                 encoding="utf-8")
                if only is None and decoded:
                    entries.append({"name": name, "chars": entry["chars"],
                                    "audio_seconds": decoded[-1]["audio_seconds"],
                                    "repeats": decoded,
                                    "sample_wav": f"{name}-repeat.wav",
                                    "median_rtf": round(statistics.median(r["rtf"] for r in decoded), 3)})
    except Exception:
        import traceback
        traceback.print_exc()
        state["decode_error"] = traceback.format_exc()
        (WORK / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n",
                                         encoding="utf-8")
        raise

    report = {
        "gate": {"threshold": GATE_THRESHOLD,
                 "metric": "median RTF over all timed repeats (LLaMA generation + VQGAN decode)",
                 "median_rtf": None, "passed": False,
                 "note": "all planned repeats measured"},
        "environment": {"machine": platform.machine(), "cpu_model": cpu_model(),
                        "cpu_count": os.cpu_count(), "threads": state["threads"],
                        "governor": prompts["environment"]["governor"], "device": "cpu",
                        "python": sys.version.split()[0], "torch_version": state["torch_version"],
                        "precision": state["precision"], "packages": package_versions(),
                        "fish_repo": str(args.fish_repo), "fish_revision": fish_revision(args.fish_repo),
                        "available_memory_mb": {"before_llama_load": state["available_memory_mb_before_load"],
                                                "after_generate": state.get("available_memory_mb_after_generate"),
                                                "after_decode": available_memory_mb()},
                        "peak_rss_mb": {"generate_stage": state["peak_rss_mb"],
                                        "encode_stage": prompts["environment"]["peak_rss_mb"],
                                        "decode_stage": peak_rss_mb()},
                        "cpu_freqs_khz_end": cpu_freqs_khz(),
                        "temps_after_decode_c": temps_c()},
        "model": {"checkpoint_dir": str(args.checkpoint), "files": {},
                  "llama_load_seconds": state["load_seconds"],
                  "vqgan_load_seconds": round(vqgan_load_seconds, 2),
                  "sample_rate": sample_rate,
                  "voice_mode": ("reference voice prompt per paragraph: mova-tts evidence wav of the same "
                                 "fixture text (results/mova-tts/*-repeat.wav), first "
                                 f"{args.prompt_window_seconds} s window, VQGAN-encoded once per paragraph "
                                 "(per-voice setup, excluded from RTF)"),
                  "sampling": {"temperature": args.temperature, "top_p": args.top_p,
                               "repetition_penalty": args.repetition_penalty,
                               "chunk_length": args.chunk_length, "seed": args.seed,
                               "compile": False, "iterative_prompt": True},
                  "abort_rtf_above": args.abort_rtf_above},
        "prompts": {name: meta for name, meta in prompts.items()
                    if isinstance(meta, dict) and "prompt_tokens" in meta},
        "paragraphs": entries}
    for name in ("model.pth", "firefly-gan-vq-fsq-8x1024-21hz-generator.pth"):
        path = args.checkpoint / name
        if path.exists():
            report["model"]["files"][name] = {"bytes": path.stat().st_size, "sha256": sha256(path)}
    if state["aborted"]:
        report["early_abort"] = state["aborted"]
        report["gate"]["note"] = state["aborted"]["reason"]

    if only is not None:
        # single-repeat mode: just accumulate decode-state.json, no report yet
        print(json.dumps({"decoded": only, "total_done": len(done)}, ensure_ascii=False))
        return

    report["median_rtf"] = round(statistics.median(all_rtfs), 3) if all_rtfs else None
    report["max_rtf"] = round(max(all_rtfs), 3) if all_rtfs else None
    report["gate"]["median_rtf"] = report["median_rtf"]
    report["gate"]["passed"] = report["median_rtf"] is not None and report["median_rtf"] <= GATE_THRESHOLD

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_readme(args.out.parent / "README.md", report)
    print(json.dumps({"median_rtf": report["median_rtf"], "gate_passed": report["gate"]["passed"],
                      "early_abort": bool(state["aborted"])}, ensure_ascii=False))


def sf_write(path, data, sr):
    import soundfile
    soundfile.write(str(path), data, sr)


def fish_revision(fish_repo):
    try:
        return subprocess.run(["git", "-C", str(fish_repo), "rev-parse", "--short", "HEAD"],
                              capture_output=True, text=True, timeout=15).stdout.strip()
    except Exception:
        return ""


def temps_c():
    out = []
    try:
        for zone in sorted(Path("/sys/class/thermal").glob("thermal_zone*/temp"))[:5]:
            out.append(round(int(zone.read_text().strip()) / 1000, 1))
    except Exception:
        pass
    return out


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
              f"Environment: {env['machine']}, cpus {env['cpu_count']} ({env['cpu_model']}), "
              f"torch threads {env['threads']}, governor {env['governor']}, Python {env['python']}, "
              f"torch {env['torch_version']} ({env['precision']}), "
              f"peak RSS {env['peak_rss_mb']['generate_stage']} MB (generation stage).", "",
              f"Voice: {report['model']['voice_mode']}. Sampling {report['model']['sampling']}.", "",
              "Evidence: rtf-cm5.json, sample WAVs next to this file. Generated by "
              "src/benchmarks/fishspeech_rtf_cm5.py (encode/generate/decode stages); not hand-edited.", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def main():
    parser = base_parser()
    sub = parser.add_subparsers(dest="stage", required=True)

    encode = sub.add_parser("encode", help="VQGAN-encode the per-paragraph voice prompts")
    encode.add_argument("--prompt-wav-dir", type=Path, default=PROMPT_WAV_DIR)
    encode.add_argument("--prompt-window-seconds", type=float, default=10.0)
    encode.set_defaults(func=cmd_encode)

    generate = sub.add_parser("generate", help="LLaMA generation over the fixed paragraphs")
    generate.add_argument("--precision", default="fp32", choices=("bf16", "fp32"),
                          help="bf16 is emulated and pathological on RK3588 (measured); fp32 default")
    generate.add_argument("--threads", type=int, default=4,
                          help="torch threads (default: the 4 Cortex-A76 performance cores)")
    generate.add_argument("--repeats", type=int, default=3)
    generate.add_argument("--chunk-length", type=int, default=100)
    generate.add_argument("--temperature", type=float, default=0.7)
    generate.add_argument("--top-p", type=float, default=0.7)
    generate.add_argument("--repetition-penalty", type=float, default=1.2)
    generate.add_argument("--seed", type=int, default=42)
    generate.add_argument("--abort-rtf-above", type=float, default=100.0)
    generate.set_defaults(func=cmd_generate)

    decode = sub.add_parser("decode", help="VQGAN decode of every generated token block; writes the report")
    decode.add_argument("--only", default=None,
                        help="decode a single repeat ('name|repeat'); results accumulate in "
                             "decode-state.json and the report is only written without --only")
    decode.add_argument("--prompt-window-seconds", type=float, default=10.0)
    decode.add_argument("--temperature", type=float, default=0.7)
    decode.add_argument("--top-p", type=float, default=0.7)
    decode.add_argument("--repetition-penalty", type=float, default=1.2)
    decode.add_argument("--chunk-length", type=int, default=100)
    decode.add_argument("--seed", type=int, default=42)
    decode.add_argument("--abort-rtf-above", type=float, default=100.0)
    decode.set_defaults(func=cmd_decode)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
