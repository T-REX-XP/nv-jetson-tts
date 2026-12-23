---
name: prepare-models
description: Load when fetching, converting or compiling TTS models (liltts, Piper, Holos, Supertonic) or working under .cache/. Covers src/prepare/ scripts, RKNN compilation and CM5 voice bundles.
---

# Prepare TTS models

All model assets live under `<repo>/.cache/` (git-ignored). `src/prepare/` scripts
pin exact upstream Git/Hugging Face revisions — always quote the printed revision
in any report.

## Common commands (run from the repo root)

```bash
# Benchmark models (workstation or Nano, Python 3.11+ venv, requirements/benchmark.txt)
.venv/bin/python src/prepare/prepare.py liltts piper holos-int8   # add holos-fp32 if needed
.venv/bin/python src/prepare/prepare.py lilstressor   # neural stress tagger (sha256-verified ONNX) for TTS_STRESS_NEURAL=1

# liltts graph adaptation for the Jetson GPU runtime (see adapt-liltts-cuda skill)
python src/prepare/legacy_liltts.py .cache/models/liltts/model.onnx .cache/models/liltts/model-opset16.onnx
python src/prepare/legacy_liltts.py .cache/models/liltts/model.onnx .cache/models/liltts/model-opset16-overlap.onnx --overlap-add

# Piper split for the RK3588 NPU (fixed-window decoder)
python src/prepare/prepare_piper_npu.py …
python src/prepare/compile_piper_rknn.py …        # needs rknn-toolkit2 on x86-64

# Holos accelerator adaptation/split/compile (CUDA bridge or RKNN)
python src/prepare/prepare_holos_accelerator.py decoder_window.onnx out.onnx --frames 80
python src/prepare/split_holos_rknn.py out.onnx
python src/prepare/compile_holos_rknn.py out.acoustic.onnx

# Ukrainian stress dictionary for Supertonic (no Stanza dependency)
python src/prepare/prepare_supertonic_stress.py <supertonic3-dir>

# Licensed/original soundtrack assets for book production
.venv/bin/python src/prepare/prepare_book_assets.py --out book-assets
```

## CM5 worker bundles (run on the Orange Pi)

```bash
bash scripts/prepare-cm5-voices.sh   # Supertonic 3 ONNX+RKNN bundles + GrainSpeech build
bash scripts/prepare-cm5-holos.sh    # Holos acoustic NPU + CPU vocoder split
```

Both resolve the repo root relative to themselves; override with
`TTS_CM5_SOURCE_DIR` if the checkout lives elsewhere. Install the Rockchip
`librknnrt.so` from the official SDK into the system library path.

## Gotchas

- Never commit `.cache/` or model files; record revisions instead.
- Model/voice licenses are upstream's (Supertonic 3 = OpenRAIL-M; some Holos
  preset voices lack owner consent) — see docs/model-licenses.md before
  distributing synthesized audio.
- The published FP16 Supertonic RKNN vector estimator produced corrupted speech;
  use the original FP32 estimator on CPU (see results/quality-ukrainian/README.md).
- Docs: [docs/model-preparation.md](../../../docs/model-preparation.md).
