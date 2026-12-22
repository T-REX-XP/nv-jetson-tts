# Jetson Nano Ukrainian TTS research

The [Rust Telegram bot and administration console](bot/README.md) extend this research into a persistent multi-user TTS service.

[Distributed Docker Compose deployment](deploy/README.md) adds independently enrolled RK3588 synthesis workers, audio encoders, storage devices and Prometheus monitoring. Use the existing coordinator's Compute nodes page to create a device invitation.

This project evaluates offline speech synthesis for Home Assistant announcements and Ukrainian audiobook narration on the original Jetson Nano. The working language was inferred from the Ukrainian liltts model in the request.

**Result.** The adapted Ukrainian liltts model ran successfully on the board's Maxwell GPU at about 9.4× real time for narration, 3.6× faster than the equivalent four-thread CPU graph. The original FP32 export also runs on CPU. Piper Lada remains a good existing plug-in option for fast Home Assistant announcements.

## Hardware inspected over SSH

| Component | Device |
| --- | --- |
| Board | NVIDIA Jetson Nano Developer Kit, 4 GB LPDDR4 |
| CPU | Four Arm Cortex-A57 cores |
| GPU | Tegra X1, 128 Maxwell CUDA cores (compute capability 5.3) |
| OS | Ubuntu 18.04.6, aarch64, L4T R32.7.6, kernel 4.9.337-tegra |
| GPU stack | CUDA 10.2, cuDNN 8.2.1, TensorRT 8.2.1 |
| Power mode | MAXN during testing |
| Available memory at initial inspection | 3.2 GiB of 3.9 GiB, with about 2 GiB swap |

The original Nano has FP32/FP16 GPU support and four NEON-capable Arm CPU cores. NVIDIA ended JetPack 4 updates with 4.6.6. The installed GPU software must be considered when choosing a runtime.

Sources [Jetson Nano hardware](https://developer.nvidia.com/embedded/jetson-nano), [JetPack 4.6.6 announcement](https://forums.developer.nvidia.com/t/announcing-end-of-life-for-nvidia-jetpack-4-with-the-release-of-jetpack-4-6-6/314301), [FP16 and FP32 on Nano](https://forums.developer.nvidia.com/t/onnx-tensorrt-engines-fp16-32/346691/7).

## Candidate projects

| Project | Model and deployment fit | Purpose |
| --- | --- | --- |
| [liltts](https://github.com/skypro1111/liltts) | 16.8M parameters, 73.9 MB FP32 ONNX, two voices, emotion controls, 24 kHz. Lightweight dictionary frontend can run without PyTorch. | Primary expressive narration candidate and custom announcements |
| [Piper](https://github.com/OHF-Voice/piper1-gpl) | Lada x-low 20.6 MB at 16 kHz, Ukrainian medium 76.7 MB at 22.05 kHz with three voices. Published [voice catalogue](https://huggingface.co/rhasspy/piper-voices). | Home Assistant service and dependable lightweight synthesis |
| [HolosTTS](https://github.com/patriotyk/HolosTTS) | Ukrainian, 24 kHz, voice embeddings and streaming. The INT8 nonstreaming bundle is about 323 MB, FP32 is about 547 MB. | Compare expressiveness and streaming with larger hardware |
| [jetson-voice](https://github.com/dusty-nv/jetson-voice) | Native JetPack 4 TensorRT project with FastPitch and HiFiGAN, English example voice. | Existing GPU TTS implementation for the original Jetson generation |
| [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) | C/C++ and Python edge speech runtime with VITS and other model families, including documented CUDA 10.2 build. | Existing ARM64/GPU runtime and alternative model deployment |
| [PrimeTTS](https://github.com/vieenrose/jetson-tts) and [edge-speech-gpu-bench](https://github.com/vieenrose/edge-speech-gpu-bench) | Nano-specific 8 kHz Chinese/English models, CPU measurements, and GGML CUDA patches. | GPU performance engineering reference |

For English-only experiments, the jetson-voice implementation is worth retaining. Piper and liltts have direct Ukrainian voice support. HolosTTS also supplies preset voice embeddings, and its repository states that some preset voices were used without their owners' consent. Review model and voice licenses before distributing synthesized audiobooks.

The Nano-specific [published GPU measurements](https://github.com/vieenrose/edge-speech-gpu-bench#-real-jetson-nano-gen1--the-device-measurements-2026-06-15) are useful context. Its author reports a warm Matcha 8 kHz GGML CUDA RTF of 0.184 and a sherpa CPU RTF of 0.347, while the much smaller Melo 8 kHz model ran faster with the CPU backend than CUDA ORT. The measurements use different models and audio sampling rates from this research.

## Experimental approach

The harness renders three original Ukrainian scenarios with the same input text for each engine. Four presegmented narration sentences approximate chapter production. Warm tests use a median of three requests after one cold announcement. Timing includes the text frontend and generation, and excludes WAV serialization. First-audio time is the delay until the first nonempty generated chunk is available to the caller. The audio files are mono PCM WAV and the benchmark rejects empty, silent or non-finite output.

For all engines the shared lightweight liltts normalizer expands numbers and common units. The Piper medium voice receives lowercase text with stress marks removed. Holos uses its upstream IPA frontend with the same packed dictionary in dictionary-only mode. Piper Lada emitted warnings about an unmapped dental articulation mark from eSpeak. Listen to the samples and check pronunciation before choosing a voice for long production use.

RTF is synthesis wall time divided by generated audio duration. Values below 1.0 generate speech faster than playback. First-audio latency and process peak sampled RSS are independent metrics, and `tegrastats` records system-wide RAM, clock and GPU utilization during the hardware runs.

## Measured on the Jetson Nano

These are actual device results from the 4 GB board in MAXN mode, four CPU threads, ONNX Runtime 1.20.1. All tested engines emitted finite, non-silent PCM audio.

| Engine | Alert first audio | Status first audio | Narration RTF | Narration speed | Peak process RSS |
| --- | ---: | ---: | ---: | ---: | ---: |
| Piper Lada x-low | 0.124 s | 0.235 s | 0.193 | 5.18× | 269 MiB |
| Piper Ukrainian medium | 0.755 s | 2.091 s | 0.316 | 3.16× | 460 MiB |
| liltts Siren FP32 | 0.936 s | 2.920 s | 0.388 | 2.58× | 387 MiB |
| HolosTTS INT8 | 2.895 s | 8.478 s | 1.110 | 0.90× | 856 MiB |
| HolosTTS INT8 streaming | 1.947 s | 2.635 s | 2.038 | 0.49× | 823 MiB |

GPU utilization remained at 0% in these CPU-only runs. The maximum system RAM reading was 1,385 MB and the maximum CPU temperature was 49.5°C; the board recorded no swap usage during the captured sample. The generated narration lasted approximately 18–22 seconds depending on the voice. A 60-minute audiobook would take approximately 12 minutes with Piper Lada, 19 minutes with Piper medium, or 23 minutes with liltts at these measured RTFs, excluding translation and final encoding.

Audio samples generated on the actual device are available for [Piper Lada](results/nano/piper-lada-cpu-4t-narration.wav), [Piper medium](results/nano/piper-medium-cpu-4t-narration.wav), [liltts](results/nano/liltts-cpu-4t-narration.wav), and [HolosTTS](results/nano/holos-int8-cpu-4t-narration.wav). Full JSON medians and individual runs are saved in [results/nano](results/nano/).

The workstation runs in `results/workstation/` establish a separate x86 CPU reference and verify the exported model format. They should be used for compatibility and regression checks across exports.

### CPU optimizations on Nano

| liltts configuration | Alert first audio | Status first audio | Narration RTF | Peak RSS |
| --- | ---: | ---: | ---: | ---: |
| Four threads, original FP32 | 0.936 s | 2.920 s | 0.388 | 387 MiB |
| Four threads, INT8 matrix weights | 0.857 s | 2.500 s | 0.349 | 297 MiB |
| Four threads, sentence-split FP32 announcements | 0.396 s | 0.529 s | — | 376 MiB |
| Two threads, FP32 narration | — | — | 0.627 | 370 MiB |

INT8 matrix weights saved about 90 MiB of sampled process memory and reduced generation time by about 10% for narration. Two threads free additional CPU time for other services while maintaining real-time synthesis. Sentence splitting makes both measured FP32 CPU announcements playable within 0.53 seconds of generation beginning. The two-thread result uses two warm narration repetitions; each other result uses three.

## Reproduce the CPU benchmark

Run the following in the project directory using Python 3.11 in a virtual environment. The original Nano needs a newer user-space Python because the system interpreter is 3.6.9. A separate environment avoids replacing system Python or NVIDIA libraries.

```bash
python3.11 -m venv .venv
.venv/bin/python -m pip install numpy==1.26.4 onnxruntime==1.20.1 num2words==0.5.14 psutil==7.2.2 piper-tts==1.9.2
.venv/bin/python -m pip install 'ipa-uk @ git+https://github.com/patriotyk/ipa-uk.git@3faf05ec50fd4880965b6c76f8e479a4f82117f5'
.venv/bin/python prepare.py liltts piper holos-int8
.venv/bin/python benchmark.py liltts --threads 4 --repeats 3 --output results/nano
.venv/bin/python benchmark.py piper-lada --threads 4 --output results/nano
.venv/bin/python benchmark.py piper-medium --threads 4 --output results/nano
.venv/bin/python benchmark.py holos-int8 --threads 4 --output results/nano
.venv/bin/python benchmark.py holos-int8-stream --threads 4 --output results/nano
```

On the inspected Nano, a standalone musl `uv` binary from the [official releases](https://github.com/astral-sh/uv/releases) created a compatible Python 3.11 environment with `uv venv --python 3.11`, and `uv pip install --python .venv/bin/python` installed the listed packages. On Windows use `.venv/Scripts/python.exe` for the same commands.

`prepare.py` records exact Git and Hugging Face revisions. Models and transient build outputs live under `.cache/`.

Enable tegrastats alongside a run for hardware records.

```bash
tegrastats --interval 500 > results/nano/cpu-tegrastats.log &
MON=$!
.venv/bin/python benchmark.py liltts --threads 4 --output results/nano
kill "$MON"
```

## Model compatibility investigation

The exported liltts model uses ONNX opset 17. The CUDA 10.2 ONNX Runtime build documented for Nano by sherpa-onnx is version 1.11, which supports up to opset 16. The published graph contains 130 `LayerNormalization` nodes introduced in opset 17. ONNX's direct version conversion rejects these nodes.

`legacy_liltts.py` expands those FP32 normalizations into equivalent primitive operations and converts the graph to opset 16. The transformed model ran on the Windows CPU using both ONNX Runtime 1.20.1 and actual 1.11.0. All three test cases produced the same sample counts as the original and a waveform correlation greater than 0.9999997. See [the comparison](results/legacy-parity.json).

```bash
python -m pip install onnx
python legacy_liltts.py .cache/models/liltts/model.onnx .cache/models/liltts/model-opset16.onnx
```

An independent CPU optimization experiment dynamically quantizes matrix multiply and GEMM weights to INT8. It reduced the file from 73.9 MB to 43.7 MB. Its sample lengths and waveforms changed, so it remains a candidate for listening tests.

```python
from onnxruntime.quantization import quantize_dynamic, QuantType

quantize_dynamic(
    ".cache/models/liltts/model.onnx",
    ".cache/models/liltts/model-int8-matmul.onnx",
    op_types_to_quantize=["MatMul", "Gemm"],
    weight_type=QuantType.QInt8,
    per_channel=True,
)
```

Sources [ONNX Runtime opset compatibility](https://onnxruntime.ai/docs/reference/compatibility.html), [CUDA EP version matrix](https://onnxruntime.ai/docs/execution-providers/CUDA-ExecutionProvider.html), [sherpa-onnx CUDA 10.2 build instructions](https://k2-fsa.github.io/sherpa/onnx/install/linux.html).

## Native GPU benchmark

The Nano CUDA build from [csukuangfj/onnxruntime-libs v1.11.0](https://github.com/csukuangfj/onnxruntime-libs/releases/tag/v1.11.0) is an ARM64 C++ library with CUDA and TensorRT providers. `native_inputs.py` creates real phoneme and stress tensors, and `native_probe.cpp` runs those inputs against the opset-16 model with the CPU or GPU execution provider. This lower-level benchmark times graph inference and validates the produced waveform. It enables profiling separately to inspect operation placement.

The first CUDA attempt failed in cuDNN's transposed convolution algorithm search during the iSTFT synthesis stage and reported a CUDA launch timeout. `tegrastats` captured 99% GPU utilization before the error. The device recovered after the probe exited.

The two `ConvTranspose` operations implement overlap-add with a 1,024-sample kernel and a 256-sample stride. `legacy_liltts.py --overlap-add` replaces these two operations with matrix multiplication, four shifted 256-sample blocks and summation. The result is a GPU-compatible mathematical implementation of the same operations. The workstation CPU comparison showed all sample counts matching and waveform correlations above 0.9999997. See [overlap-add parity](results/overlap-parity.json).

### Native measurements from the actual Nano

Both successful runs used the same opset-16 model with overlap-add, the same real Ukrainian phonemes, 24 kHz audio, and two warm repetitions per utterance. The model remained loaded across all measurements.

| Backend | Alert inference | Status inference | Narration RTF | Narration speed | Peak system RAM | Peak GPU utilization |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| CPU, 4 threads | 0.967 s | 2.701 s | 0.3851 | 2.60× | 1,111 MB | 0% |
| CUDA FP32, 4 CPU threads | 0.319 s | 0.746 s | 0.1065 | 9.39× | 1,678 MB | 99% |

CUDA accelerated narration by **3.61×** over the same graph on CPU. The 60-minute audiobook estimate is about 6.4 minutes of warm inference, excluding text frontend, translation, file encoding and startup. On all six tested utterances the CPU and CUDA WAVs have exactly matching sample counts and waveform correlation above 0.9999999. The [GPU narration](results/native-overlap-cuda/narration.wav) and [CPU narration](results/native-overlap-cpu/narration.wav) can be auditioned side by side. See the [parity report](results/native-gpu-parity.json) and [native timings](results/native-summary.json).

The CUDA model took 11.75 seconds to load and 2.28 seconds for its first cold alert, versus 0.32 seconds on a warm alert. This favors a persistent inference worker with a warm-up request on startup. A separate alert profiling run recorded 8,128 CUDA node execution events and 1,078 CPU node execution events. Its CUDA provider accounted for approximately 98.3% of the recorded node-event durations. The old runtime emitted trailing commas in its profile JSON; the summary parser removed those separators. See [provider placement](results/native-overlap-cuda-profile/placement-summary.json).

A follow-up CUDA run completed 40 warm inferences across eight utterances from the same resident model, generating 162.51 seconds of audio in 18.86 seconds of graph inference. It reached 99% GPU utilization, 1,672 MB peak system RAM, 44°C peak GPU temperature and zero swap usage. The median graph time for the first sentence of the two announcements was 0.200 and 0.211 seconds. See [the stress test summary](results/native-overlap-cuda-stress/summary.json).

A separate expressive-voice test selected Boyd with the `happy` style. The native CPU and CUDA paths produced identical sample counts and 0.99999998 waveform correlation. Warm CUDA generated the 2.70-second utterance in a median of 0.361 seconds versus 1.060 seconds for CPU. The generated [expressive GPU audio](results/native-boyd-happy-cuda/alert.wav) and [parity measurement](results/native-emotion-parity.json) demonstrate that the alternate voice and emotion conditioning also work on the adapted graph.

A direct FP16 TensorRT 8.2 engine build attempt reached the ONNX parser and failed at the style conditioning `OneHot` operator because the necessary TensorRT plugin was unavailable. The [build log](results/tensorrt/build.log) records the exact error. The successful FP32 CUDA path uses the existing installed GPU stack.

The adapted GPU graph is the strongest candidate for an expressive Ukrainian audiobook worker on this particular Nano. Piper Lada remains the fastest complete CPU-only path for short automation alerts and the existing Wyoming integration.

```bash
mkdir -p .cache/ort111gpu results/native-cpu results/native-cuda
curl -fL https://github.com/csukuangfj/onnxruntime-libs/releases/download/v1.11.0/onnxruntime-linux-aarch64-gpu-1.11.0.tar.bz2 -o .cache/ort111gpu/ort.tar.bz2
tar -xjf .cache/ort111gpu/ort.tar.bz2 -C .cache/ort111gpu
ORT=.cache/ort111gpu/onnxruntime-linux-aarch64-gpu-1.11.0
g++ -std=c++14 -O2 -I"$ORT/include" native_probe.cpp -L"$ORT/lib" -lonnxruntime -o .cache/native_probe
export LD_LIBRARY_PATH="$PWD/$ORT/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
.venv/bin/python native_inputs.py .cache/inputs.txt
.cache/native_probe .cache/models/liltts/model-opset16-overlap.onnx .cache/inputs.txt cpu 4 2 results/native-cpu
.cache/native_probe .cache/models/liltts/model-opset16-overlap.onnx .cache/inputs.txt cuda 4 2 results/native-cuda
```

Generate the adapted model on the workstation with `python legacy_liltts.py .cache/models/liltts/model.onnx .cache/models/liltts/model-opset16-overlap.onnx --overlap-add`, then copy the new model into the Nano's matching cache directory. This is the process used for the tests.

The native binary also accepts `trt-fp32` and `trt-fp16`, and an optional final `profile` argument. The GPU provider must execute real graph nodes and generate valid audio before claiming acceleration. The profiling records expose CPU fallback.

For the expressive native probe set `LILTTS_VOICE_INDEX=1 LILTTS_STYLE_INDEX=3` before running the command. Voice IDs follow the model metadata and style IDs are one-based, with zero used for neutral synthesis.

The inspected device has the benchmark workspace at `~/nv-jetson-tts-research`, with the Python environment, models, native binary and GPU runtime already available there.

## Deployment design

The Audiobook Studio and live CUDA streaming API are deployed on the Nano. The [accelerator validation report](results/studio-nano/README.md) includes actual Holos and Mova tests, the chaptered book export, and Ukrainian Piper vocoder conversion for RK3588. The [Studio documentation](bot/README.md#audiobook-studio) describes the workflow and streaming endpoint.

The Orange Pi CM5 is now connected as an independent RK3588 NPU worker. See the [physical NPU benchmark, concurrent streaming tests and sound-design framework evaluation](results/cm5/README.md), including real three-role audio scenes rendered by upstream Audiobooker and AI Storyteller through our two devices.

**Home Assistant.** Keep one loaded TTS process on the Jetson and use the local [Wyoming protocol](https://www.home-assistant.io/integrations/wyoming/) to connect it to Home Assistant. Piper already has an upstream [Wyoming server](https://github.com/OHF-Voice/wyoming-piper). liltts could be wrapped with the same TTS protocol and yield one sentence's PCM audio at a time. Cache frequent fixed announcements and let the worker prioritize automation speech.

**Audiobooks.** Translate the source text separately, normalize and split the translated text into sentences or short paragraphs, render with a persistent model and consistent voice, and combine chapter WAV files into the desired output. Keep the translated segment text and checkpoint progress for restart after interruption. The process can run offline after model and dictionary setup.

Targets for a deployment decision are a warm announcement first-audio time below 0.7 seconds, narration RTF below 0.5, and a memory budget that retains enough RAM for the operating system and other home services. Audio should remain intelligible across a representative sample of numeric, accented and dialogue-rich passages.
