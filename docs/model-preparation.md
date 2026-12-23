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

## mova-tts sidecar models (RK3588 batch lane)

`scripts/prepare-cm5-mova.sh` fills the sidecar volume (`TTS_MOVA_HOME`,
default `/opt/jetson-tts-worker/state/mova`) that `deploy/compose.mova.yaml`
mounts at `/var/lib/mova`:

- `mova-tts-Q8_0.gguf` (802,658,528 bytes) from the public
  [Mikhailo/mova-tts](https://huggingface.co/Mikhailo/mova-tts) repo, pinned to
  revision `281164c6b17fff77d5fdcc28db20ea19ee4c812b`, sha256
  `7c5bae961ae1c94b6f0b13cdce30b1310f3d23ae686d9c607d765ed8da5957da` (measured
  on the CM5, recorded in [../results/mova-tts/rtf-cm5.json](../results/mova-tts/rtf-cm5.json)).
- The [NeuCodec ONNX decoder](https://huggingface.co/neuphonic/neucodec-onnx-decoder)
  (revision `ac01424f74ea25b245132252168e2191b3d859fa`, sha256
  `2a43d034d7537a9251c547eba77204c3c77de7f1fb918ed494b6b71ba400ecd1`)
  pre-seeded into a Hugging Face cache under `hf-cache/` so the sidecar can run
  with `HF_HUB_OFFLINE=1`. The decoder repo is **gated**: accept the terms once
  (granted immediately) and export `HF_TOKEN`, or set `MOVA_DECODER` to an
  existing `model.onnx` copy (e.g. from the Jetson research cache).

```bash
HF_TOKEN=… scripts/prepare-cm5-mova.sh   # or MOVA_DECODER=/path/to/model.onnx
docker compose --env-file node.env -f compose.yaml -f compose.mova.yaml \
  --profile worker --profile mova up -d --build
```

The front-end models (naholos tagger, m2m100 verbalization) download into the
same HF cache on first use; the [RTF spike](../results/mova-tts/README.md) ran
fully offline after they were fetched once.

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
