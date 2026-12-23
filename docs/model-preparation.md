# Model preparation

Everything under `.cache/` is transient and git-ignored; the `src/prepare/`
scripts pin exact upstream revisions so runs are reproducible.

## Cache layout

```
.cache/
├── models/liltts/…            model.onnx, config.json, stress.bin.gz (+ derived opset-16 graphs)
├── models/holos-int8/…         HolosTTS INT8 bundle
├── models/piper-split/…      Piper encoder/decoder split for RKNN (prepare_piper_npu.py)
├── liltts/  holos/             pinned git checkouts of upstream inference code
├── ort111gpu/                 ORT 1.11 ARM64 GPU library for the native probe
├── holos-accelerator/        adapted Holos decoder + compiled CUDA bridge
└── native_probe               compiled C++ probe binary
```

## Scripts

| Script | Purpose |
| --- | --- |
| `src/prepare/prepare.py [liltts piper holos-int8 holos-fp32 lilstressor]` | Download pinned checkpoints/voices and record revisions (`lilstressor` fetches the sha256-verified lilstressor-uk v17 ONNX stress tagger) |
| `src/prepare/legacy_liltts.py in.onnx out.onnx [--overlap-add]` | Opset-16 (+ GPU-safe overlap-add) liltts graph — see [native-gpu.md](native-gpu.md) |
| `src/prepare/prepare_piper_npu.py` | Split Piper ONNX voices into dynamic encoder + fixed-window decoder |
| `src/prepare/compile_piper_rknn.py` | Compile the fixed-window Piper decoder with RKNN Toolkit2 (x86-64) |
| `src/prepare/prepare_holos_accelerator.py` | Adapt the published Holos FP32 streaming decoder for legacy CUDA or RKNN |
| `src/prepare/split_holos_rknn.py` / `compile_holos_rknn.py` | Split/compile the fixed Holos window at the acoustic boundary (RK3588) |
| `src/prepare/prepare_supertonic_stress.py <dir>` | Install the pinned Ukrainian stress dictionary without Stanza |
| `src/prepare/prepare_book_assets.py --out book-assets` | Build the licensed/original soundtrack library + `sources.json` manifest |

## RK3588 (Orange Pi CM5) worker models

Prepare on the CM5 (Python 3.12, RKNN Toolkit Lite2 2.5.0, ORT 1.22.1,
Piper 1.9.2 — see `requirements/worker.txt`):

```bash
# Piper NPU voices: encoder.onnx + decoder.onnx + decoder-30.rknn + *.onnx.json
# into models/lada and models/medium on the worker
python src/prepare/prepare_piper_npu.py …
python src/prepare/compile_piper_rknn.py …

# Supertonic 3 bundles + GrainSpeech build (downloads pinned assets)
bash scripts/prepare-cm5-voices.sh

# Holos acoustic NPU + CPU vocoder split
bash scripts/prepare-cm5-holos.sh
```

Install the matching Rockchip `librknnrt.so` from the
[official SDK](https://github.com/airockchip/rknn-toolkit2) into the system
library path, and the worker service with `scripts/install-cm5-service.sh`
(see [bot/README.md](../bot/README.md) and [deploy/README.md](../deploy/README.md)).

## Compose worker image

The RK3588 Compose image downloads the verified Supertonic 3 bundles itself on
first start (`TTS_PREPARE_SUPERTONIC=1`, or copy the bundle into
`TTS_NODE_HOME/models` and set it to `0`). A host-compatible
`librknnrt.so` can be placed in `TTS_NODE_HOME/lib` and takes precedence.
Missing models are simply omitted from the worker's advertised capabilities.

## Licenses

Downloaded models, voices and dictionaries keep their upstream licenses —
see [model-licenses.md](model-licenses.md). `prepare_book_assets.py` writes a
`sources.json` license manifest for the generated soundtrack assets.
