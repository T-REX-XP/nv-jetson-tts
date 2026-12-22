---
name: adapt-liltts-cuda
description: Load when adapting the liltts ONNX graph for the Jetson Nano GPU runtime (opset 16, overlap-add) or working with src/native/ native_probe.cpp / native_inputs.py. Includes parity requirements and build/run commands.
---

# Adapt liltts for the Jetson Nano CUDA runtime

Details: [docs/native-gpu.md](../../../docs/native-gpu.md).

## Why two adaptations

1. **Opset 16** — the export uses opset 17 `LayerNormalization` (130 nodes);
   the Nano's CUDA 10.2 ORT 1.11 build supports opset ≤ 16.
2. **Overlap-add** — the two `ConvTranspose` iSTFT ops crash cuDNN's algorithm
   search on this GPU (launch timeout); replaced with MatMul + shifted blocks.

## Commands (from repo root)

```bash
# 1. Fetch the pinned model + build the ORT 1.11 GPU probe on the Nano
.venv/bin/python src/prepare/prepare.py liltts
mkdir -p .cache/ort111gpu
curl -fL https://github.com/csukuangfj/onnxruntime-libs/releases/download/v1.11.0/onnxruntime-linux-aarch64-gpu-1.11.0.tar.bz2 -o .cache/ort111gpu/ort.tar.bz2
tar -xjf .cache/ort111gpu/ort.tar.bz2 -C .cache/ort111gpu
ORT=.cache/ort111gpu/onnxruntime-linux-aarch64-gpu-1.11.0
g++ -std=c++14 -O2 -I"$ORT/include" src/native/native_probe.cpp -L"$ORT/lib" -lonnxruntime -o .cache/native_probe
export LD_LIBRARY_PATH="$PWD/$ORT/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"

# 2. Adapted graphs (do this on a workstation, copy into the Nano's .cache)
python src/prepare/legacy_liltts.py .cache/models/liltts/model.onnx .cache/models/liltts/model-opset16.onnx
python src/prepare/legacy_liltts.py .cache/models/liltts/model.onnx .cache/models/liltts/model-opset16-overlap.onnx --overlap-add

# 3. Inputs + runs
.venv/bin/python src/native/native_inputs.py .cache/inputs.txt
.cache/native_probe .cache/models/liltts/model-opset16-overlap.onnx .cache/inputs.txt cpu 4 2 results/local/cpu
.cache/native_probe .cache/models/liltts/model-opset16-overlap.onnx .cache/inputs.txt cuda 4 2 results/local/cuda
# expressive voice: LILTTS_VOICE_INDEX=1 LILTTS_STYLE_INDEX=3 (styles 1-based, 0=neutral)
```

## Parity requirements

- CPU vs CUDA: identical sample counts and waveform correlation > 0.9999999 on
  all utterances; workstation graph-conversion parity > 0.9999997. Save the JSON
  under `results/` and link it (e.g. `results/native-gpu-parity.json`).
- The probe also accepts `trt-fp32` / `trt-fp16` and a trailing `profile`
  argument; FP16 TRT currently fails at the `OneHot` style op (see
  `results/tensorrt/build.log`) — don't claim TRT without provider-placement proof.
- The deployed worker keeps the probe resident: `bot/tts_worker.py` runs
  `.cache/native_probe --serve <model> cuda 4`; warm it on startup
  (`TTS_PREWARM_GPU=1`) — cold CUDA load ≈ 11.75 s, warm alert ≈ 0.32 s.
