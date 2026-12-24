# Tasks

## 1. Spike (gate)

- [ ] 1.1 `scripts/prepare-cm5-liltts-rknn.sh`: stage the lilTTS ONNX model (HF skypro1111/liltts web subfolder, pinned rev + sha256) and a compiler venv (rknn-toolkit2==2.5.0, onnxsim, numpy) on the CM5 — mirroring prepare-cm5-holos.sh.
- [ ] 1.2 Graph inspection + conversion attempt: record ops/dynamic shapes; convert ONNX → RKNN or record the exact unsupported ops.
- [ ] 1.3 `src/benchmarks/liltts_rknn_cm5.py`: fixture paragraphs (war-prologue + explicit-tags joined, 3 repeats, warm-up), ORT CPU baseline vs RKNN (rknn-lite) vs int8 ORT plan B; script-generated `results/liltts-rknn/rtf-cm5.json` + README with the decision.
- [ ] 1.4 Gate decision recorded: PROCEED only if RKNN converts and median RTF ≤ 0.5× the ORT CPU baseline; otherwise STOP with evidence (clean up big temp files per the STOP rule, keep the model staging only if the gate passed).

## 2. Integration (only if the gate passes)

- [ ] 2.1 Engine `liltts-rknn` in bot/src/model.rs (voices Siren/Boyd, styles/speeds as liltts-cpu, backend "RK3588 NPU (RKNN)", correct stream rate) + voices.catalog.json entries.
- [ ] 2.2 Worker registration in cm5_worker (RKNN runtime path like the other -rknn engines) + model bundle layout under models/liltts-rknn.
- [ ] 2.3 Load/unload integration (control helper engine→unit mapping if a resident service is needed; otherwise the worker's resident-slot lifecycle).
- [ ] 2.4 Verify: engine advertised on the CM5, one clip rendered through the queue with measured RTF recorded in results/.

## 3. Wrap-up

- [ ] 3.1 Battery + archive (either outcome: integration complete or STOP with evidence, like fish-speech).
