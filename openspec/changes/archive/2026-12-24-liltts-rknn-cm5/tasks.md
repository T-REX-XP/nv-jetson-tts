# Tasks

## 1. Spike (gate) — DONE, outcome STOP

- [x] 1.1 `scripts/prepare-cm5-liltts-rknn.sh`: stage the lilTTS ONNX model (HF skypro1111/liltts web subfolder, pinned rev + sha256) and a compiler venv (rknn-toolkit2==2.5.0, onnxsim, numpy) on the CM5 — mirroring prepare-cm5-holos.sh.
- [x] 1.2 Graph inspection + conversion attempt: record ops/dynamic shapes; convert ONNX → RKNN or record the exact unsupported ops. **FAILED on all 3 attempts** (dynamic inputs; fixed-shape hits `Range` constant-input requirement; onnxsim-simplified same). Verbatim errors in `results/liltts-rknn/.rtf-work/convert.json`.
- [x] 1.3 `src/benchmarks/liltts_rknn_cm5.py`: fixture paragraphs (war-prologue + explicit-tags joined, 3 repeats, warm-up), ORT CPU baseline vs RKNN (rknn-lite) vs int8 ORT plan B; script-generated `results/liltts-rknn/rtf-cm5.json` + README with the decision. ORT-CPU median RTF **0.115**; int8-ort-matmul **0.099** (1.16× only) with quality destroyed (sample corr ≈ 0.006); int8-ort-defaultops FAILED (ConvInteger not implemented); RKNN not run (no .rknn).
- [x] 1.4 Gate decision recorded: **STOP** — RKNN needs a static graph and this export is dynamic at its core (6× `Range` ops); plan-B int8 fails both the speed gate (0.86× ratio vs required ≤0.5×) and output quality. Big temp files cleaned per the STOP rule; mova-sidecar restarted and verified active.

## 2. Integration (only if the gate passes) — NOT STARTED (gate failed)

- [ ] 2.1 Engine `liltts-rknn` in bot/src/model.rs (voices Siren/Boyd, styles/speeds as liltts-cpu, backend "RK3588 NPU (RKNN)", correct stream rate) + voices.catalog.json entries.
- [ ] 2.2 Worker registration in cm5_worker (RKNN runtime path like the other -rknn engines) + model bundle layout under models/liltts-rknn.
- [ ] 2.3 Load/unload integration (control helper engine→unit mapping if a resident service is needed; otherwise the worker's resident-slot lifecycle).
- [ ] 2.4 Verify: engine advertised on the CM5, one clip rendered through the queue with measured RTF recorded in results/.

## 3. Wrap-up

- [x] 3.1 Battery + archive — STOP with evidence (like fish-speech). Evidence commit `1670c98`; spike session report records device footprint cleanup.
