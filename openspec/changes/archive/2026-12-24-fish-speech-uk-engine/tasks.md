# Tasks

> **Outcome (2026-12-23): STOPPED at the gate.** The CM5 RTF spike measured a
> median RTF of **44.04** across both fixture paragraphs (fp32, 4×Cortex-A76,
> upstream v1.5.0 inference code) — above the ≤20 gate — so the sidecar was
> never built. Evidence: `results/fishspeech/rtf-cm5.json` (spike instruction
> named `results/fishspeech/`; tasks below said `results/fish-speech/` — the
> instruction was followed). A 10-hour audiobook would render in ~11 days on
> one CM5; findings worth keeping: the UK LoRA ships full merged weights, bf16
> is emulated and pathological on RK3588 (RTF ≈ 430), 8 mixed big.LITTLE
> threads are 1.7× slower than 4 A76 threads, random timbre is unreliable for
> this LoRA, and full-block VQGAN decode OOMs 8 GB (decode must chunk).

## 1. Feasibility spike (gate)

- [x] 1.1 On the CM5 host: fetch base + LoRA, merge weights, run the fixed Ukrainian paragraph set with PyTorch CPU, measure RTF; write `results/fish-speech/rtf-cm5.json` via a repo script. — done as `results/fishspeech/rtf-cm5.json` via `src/benchmarks/fishspeech_rtf_cm5.py`; no merge needed (LoRA ships full merged weights, sha256-recorded)
- [x] 1.2 Decision: median RTF ≤ 20 → continue; > 20 → record negative result, stop. — **STOP** (median 44.04 > 20)

## 2. Sidecar service

- [x] 2.1 `deploy/fishspeech.Dockerfile` + `compose.fishspeech.yaml` (profile `fishspeech`): HTTP service wrapping fish-speech inference, model weights mounted, health endpoint; main worker image unchanged. — **cancelled at the gate (STOP)**, not built
- [x] 2.2 Worker engine client for `fish-speech-uk` (HTTP, batch lane, long timeout); engine registered in `bot/src/model.rs` + catalog subset with genders; studio list gated on sidecar health. — **cancelled at the gate (STOP)**, not built

## 3. Docs and licenses

- [x] 3.1 `docs/model-preparation.md`: base + LoRA merge and export steps; `docs/model-licenses.md`: CC BY-NC-SA 4.0 non-commercial entry; `docs/engines.md`: engine section with measured RTF. — **cancelled at the gate (STOP)**; license note: skypro1111/fish-speech-1.5-ukrainian is CC BY-NC-SA 4.0 (non-commercial) — only relevant if a future gate passes
- [x] 3.2 Evidence: RTF JSON + a rendered sample under `results/fish-speech/`; update `docs/results.md`. — evidence in `results/fishspeech/` (2 sample WAVs + JSON + README); negative result indexed in `docs/results.md`

## 4. Verify, deploy, archive

- [x] 4.1 Full check battery; deploy sidecar + worker update to CM5; render one real chapter end-to-end via the studio. — **cancelled at the gate (STOP)**; board cleaned per the STOP rule (spike venv/weights/checkout removed, 7.2 GB free, worker untouched)
- [x] 4.2 Archive this change. — archived 2026-12-23
