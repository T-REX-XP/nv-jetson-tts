# Native GPU path on the Jetson Nano

How the liltts graph was made to run on the Nano's JetPack 4 CUDA 10.2 stack,
and how to reproduce the measurements. Code: `src/prepare/legacy_liltts.py`,
`src/native/native_probe.cpp`, `src/native/native_inputs.py`.

## The two adaptations

1. **Opset 16.** The exported liltts model uses ONNX opset 17 with 130
   `LayerNormalization` nodes; the CUDA 10.2 ONNX Runtime build for Nano
   (1.11) supports up to opset 16 and direct version conversion rejects those
   nodes. `legacy_liltts.py` expands the FP32 normalizations into equivalent
   primitive operations and converts the graph to opset 16.

   ```bash
   python src/prepare/legacy_liltts.py .cache/models/liltts/model.onnx .cache/models/liltts/model-opset16.onnx
   ```

   Parity on the workstation CPU with ORT 1.20.1 and real 1.11.0: identical
   sample counts, waveform correlation > 0.9999997 —
   [results/legacy-parity.json](../results/legacy-parity.json).

2. **Overlap-add.** The first CUDA attempt failed in cuDNN's transposed
   convolution algorithm search during iSTFT (CUDA launch timeout, 99% GPU).
   The two `ConvTranspose` ops implement overlap-add with a 1,024-sample
   kernel and 256-sample stride; `legacy_liltts.py --overlap-add` replaces
   them with a MatMul plus four shifted 256-sample blocks and summation:

   ```bash
   python src/prepare/legacy_liltts.py .cache/models/liltts/model.onnx .cache/models/liltts/model-opset16-overlap.onnx --overlap-add
   ```

   Workstation parity: identical sample counts, correlation > 0.9999997 —
   [results/overlap-parity.json](../results/overlap-parity.json).

## The probe

`src/native/native_probe.cpp` runs real phoneme/stress tensors (produced by
`src/native/native_inputs.py`) against the adapted model with the CPU or GPU
execution provider of the ARM64 ORT 1.11 GPU library
([csukuangfj/onnxruntime-libs v1.11.0](https://github.com/csukuangfj/onnxruntime-libs/releases/tag/v1.11.0)):

```bash
mkdir -p .cache/ort111gpu
curl -fL https://github.com/csukuangfj/onnxruntime-libs/releases/download/v1.11.0/onnxruntime-linux-aarch64-gpu-1.11.0.tar.bz2 -o .cache/ort111gpu/ort.tar.bz2
tar -xjf .cache/ort111gpu/ort.tar.bz2 -C .cache/ort111gpu
ORT=.cache/ort111gpu/onnxruntime-linux-aarch64-gpu-1.11.0
g++ -std=c++14 -O2 -I"$ORT/include" src/native/native_probe.cpp -L"$ORT/lib" -lonnxruntime -o .cache/native_probe
export LD_LIBRARY_PATH="$PWD/$ORT/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
.venv/bin/python src/native/native_inputs.py .cache/inputs.txt
.cache/native_probe .cache/models/liltts/model-opset16-overlap.onnx .cache/inputs.txt cpu 4 2 results/native-cpu
.cache/native_probe .cache/models/liltts/model-opset16-overlap.onnx .cache/inputs.txt cuda 4 2 results/native-cuda
```

The binary also accepts `trt-fp32` / `trt-fp16` and an optional trailing
`profile` argument. **The GPU provider must execute real graph nodes and
produce valid audio before claiming acceleration** — the profile records
show CPU fallback. A direct FP16 TensorRT 8.2 engine build reached the ONNX
parser and failed at the style-conditioning `OneHot` operator (plugin
unavailable); see [results/tensorrt/build.log](../results/tensorrt/build.log).
The successful FP32 CUDA path uses the installed GPU stack.

For the expressive probe set `LILTTS_VOICE_INDEX=1 LILTTS_STYLE_INDEX=3`
(voice IDs follow the model metadata; style IDs are one-based, 0 = neutral).

## Operational notes

- The CUDA model takes ~11.75 s to load and 2.28 s for the first cold alert vs
  0.32 s warm — favor a **persistent inference worker** with a warm-up request
  on startup (`bot/tts_worker.py --serve` does exactly this).
- Alert profiling recorded 8,128 CUDA vs 1,078 CPU node-execution events; the
  CUDA provider accounted for ≈ 98.3% of recorded node-event durations —
  [results/native-overlap-cuda-profile](../results/native-overlap-cuda-profile/placement-summary.json).
- The deployed service keeps one resident GPU process per engine and releases
  it when switching engines, to fit the shared 4 GB RAM.

## Model compatibility extras

- Dynamic INT8 quantization of MatMul/GEMM weights shrank the model 73.9 →
  43.7 MB; sample lengths and waveforms changed, so it remains a listening-test
  candidate only:

  ```python
  from onnxruntime.quantization import quantize_dynamic, QuantType
  quantize_dynamic(".cache/models/liltts/model.onnx",
      ".cache/models/liltts/model-int8-matmul.onnx",
      op_types_to_quantize=["MatMul", "Gemm"], weight_type=QuantType.QInt8,
      per_channel=True)
  ```

Sources: [ORT opset compatibility](https://onnxruntime.ai/docs/reference/compatibility.html),
[CUDA EP version matrix](https://onnxruntime.ai/docs/execution-providers/CUDA-ExecutionProvider.html),
[sherpa-onnx CUDA 10.2 build](https://k2-fsa.github.io/sherpa/onnx/install/linux.html).
