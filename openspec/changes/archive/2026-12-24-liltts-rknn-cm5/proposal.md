# Proposal: lilTTS on the CM5 with hardware acceleration

## Why

lilTTS today runs on the Jetson Nano (liltts-gpu, CUDA) and on CPU
(liltts-cpu). The user wants it on the Orange Pi CM5 with hardware
acceleration — the RK3588 NPU via an RKNN conversion, with a benchmark to
prove the win (or record the honest failure).

## What changes (spike-gated)

1. **Feasibility spike on the CM5**:
   - Stage the lilTTS ONNX model (HF `skypro1111/liltts`, web subfolder,
     pinned rev) + a compiler venv (rknn-toolkit2 2.5.0 + onnxsim — the same
     pattern as `scripts/prepare-cm5-holos.sh`).
   - Inspect the graph (ops, dynamic shapes) and attempt the ONNX → RKNN
     conversion. TTS graphs often hit unsupported ops — the spike records
     exactly which.
   - Benchmark, script-generated, on the two standard fixture paragraphs
     (war-prologue + explicit-tags, 3 repeats each, warm-up first):
     liltts-cpu (ORT baseline) vs the RKNN model (rknn-lite runtime), plus
     an int8-quantized ORT CPU variant as plan B if RKNN fails.
   - Evidence: `results/liltts-rknn/rtf-cm5.json` + README (script-generated).
2. **Gate**: RKNN conversion succeeds AND its median RTF beats the ORT CPU
   baseline clearly (target ≤ 0.5×) → PROCEED to integration (new engine
   `liltts-rknn`, worker registration, catalog, load/unload integration).
   Otherwise record the negative result and STOP with the exact evidence
   (unsupported ops or measured numbers).

## Capabilities

- None modified by the spike itself; integration (if the gate passes) adds a
  `liltts-rknn` engine under `cluster-visibility` catalog rules like every
  other node engine.

## Impact (spike only)

CM5: compiler venv (~1 GB) + model staging (~0.5–1 GB) + benchmark scripts;
repo: `scripts/prepare-cm5-liltts-rknn.sh`, `src/benchmarks/liltts_rknn_cm5.py`,
`results/liltts-rknn/`.
