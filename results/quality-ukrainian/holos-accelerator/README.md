# HolosTTS hardware acceleration

The published [HolosTTS](https://github.com/patriotyk/HolosTTS) FP32 streaming decoder at model revision `5d40fbaa99e55ebd3359a161bc86728ffdbd5c5f` is adapted to ONNX opset 16. The adaptation preserves the 40-frame output and 20-frame context on either side. Host-side indexing makes the decoder window independent of text length. The Ukrainian frontend and voice pack come from the original prepared Holos INT8 bundle.

## Physical device results

| Backend and state | Audio | First PCM | Elapsed | Live WAV parity |
|---|---:|---:|---:|---|
| Jetson Holos INT8 CPU | 7.47 s | 11.91 s | 14.64 s | yes |
| Jetson Holos CUDA, cold | 7.47 s | 16.11 s | 21.61 s | yes |
| Jetson Holos CUDA, warm | 7.47 s | 1.55 s | 7.13 s | yes |
| Jetson Holos CUDA, short utterance | 1.08 s | 0.97 s | 1.39 s | yes |
| Orange Pi Holos NPU acoustic, cold | 7.47 s | 4.69 s | 9.58 s | yes |
| Orange Pi Holos NPU acoustic, warm | 7.47 s | 1.13 s | 5.88 s | yes |
| Orange Pi Holos short CPU window | 0.90 s | 0.51 s | 0.51 s | yes |

[Live report](live-report.json) · [Cluster report](cluster-report.json) · [CPU sample](holos-cpu.wav) · [CUDA sample](holos-cuda-warm.wav) · [CM5 sample](holos-cm5-warm.wav)

The Jetson CUDA window output matches the original FP32 ONNX decoder with waveform correlation 0.9999999996 and maximum absolute error 0.000084 on the captured 7.1-second utterance. ONNX Runtime profiling recorded 7,112 CUDA kernel events and 56 CPU events. The CPU still performs text encoding, prosody, source generation and small shape operations. A cold CUDA request incurs session loading and kernel planning costs. Consecutive Holos jobs reuse the resident process. See the [parity measurements](jetson-decoder-parity.json) and [decoder benchmark](jetson-decoder-benchmark.json).

On the Orange Pi CM5, compiling the entire window decoder with RKNN Toolkit2 2.5.0 succeeded but produced corrupt audio (waveform correlation 0.0023). Its [measurements](cm5-full-npu-rejected.json) are recorded for diagnosis. The validated split places the acoustic feature generation on the NPU and the remaining FP32 vocoder on the CPU.

| CM5 decoder stage, eight real windows | Time |
|---|---:|
| FP32 acoustic CPU reference | 0.692 s |
| RK3588 acoustic NPU | 0.095 s |
| Remaining FP32 CPU vocoder | 5.170 s |

The split generated 7.1 seconds of speech with 0.99958 waveform correlation against the original FP32 decoder. The acoustic-stage acceleration was about 7.2×. See the [physical NPU parity report](cm5-hybrid-report.json). The short-utterance path uses the original dynamic CPU decoder. Full end-to-end NPU performance includes the CPU frontend and vocoder. The production worker streamed the same passage in 5.88 seconds warm, while the Jetson streamed its own request concurrently. The final PCM matched its downloadable WAV in each test, including switching back to Supertonic. Both boards recovered to healthy service status after the failed full-NPU experiment required a CM5 restart.

## Reproduce the Jetson build

Prepare the INT8 frontend using `src/prepare/prepare.py holos-int8` as in the main project. Fetch the pinned streaming decoder and convert it in a Python environment with ONNX and NumPy:

```bash
mkdir -p .cache/holos-accelerator
curl -fL 'https://huggingface.co/patriotyk/HolosTTS/resolve/5d40fbaa99e55ebd3359a161bc86728ffdbd5c5f/onnx/decoder_window.onnx' \
  -o .cache/holos-accelerator/decoder_window.onnx
python src/prepare/prepare_holos_accelerator.py .cache/holos-accelerator/decoder_window.onnx \
  .cache/holos-accelerator/decoder_cuda.onnx
```

Copy the converted model into `.cache/holos-accelerator/` on the Jetson. Build the resident bridge using the existing Jetson-compatible ONNX Runtime 1.11 GPU distribution:

```bash
ORT=.cache/ort111gpu/onnxruntime-linux-aarch64-gpu-1.11.0
g++ -std=c++14 -O2 -I"$ORT/include" src/native/holos_cuda.cpp -L"$ORT/lib" \
  -lonnxruntime -o .cache/holos-accelerator/holos_cuda
.venv/bin/python src/benchmarks/benchmark_holos_accelerator.py --output .cache/holos-accelerator/benchmark
```

Rebuild and restart the Rust service when idle. **HolosTTS · Jetson CUDA decoder + CPU frontend** will appear in the Sandbox and Studio when its model files are present.

## Reproduce the Orange Pi build

Use the existing CM5 Python 3.12 worker environment and RKNN Runtime 2.5.0. Run `bash scripts/prepare-cm5-holos.sh` from the worker’s source checkout. This installs the original frontend, prepares the fixed 80-frame ONNX window, extracts the acoustic and vocoder graphs at the feature boundary, builds the acoustic model with RKNN Toolkit2 and places both validated components under `models/holos-rknn`. The conversion environment is separate from the production worker.

The coordinator must contain the new `holos-rknn-acoustic` engine registry entry. Restart the CM5 worker when idle and select **HolosTTS · RK3588 NPU acoustic + CPU vocoder**. The report's hardware test used [benchmark_holos_rknn.py](../../../src/benchmarks/benchmark_holos_rknn.py) with captured Ukrainian speech windows and the original ONNX reference.
