# Engines and measured results

All numbers below were measured on the actual devices with the harnesses in
`src/benchmarks/`; every table links to the JSON evidence under `results/`.
RTF = synthesis wall time / audio duration (< 1.0 is faster than real time).

## Candidate projects

| Project | Model and deployment fit | Purpose |
| --- | --- | --- |
| [liltts](https://github.com/skypro1111/liltts) | 16.8M parameters, 73.9 MB FP32 ONNX, two voices, emotion controls, 24 kHz. Lightweight dictionary frontend can run without PyTorch. | Primary expressive narration candidate and custom announcements |
| [Piper](https://github.com/OHF-Voice/piper1-gpl) | Lada x-low 20.6 MB at 16 kHz, Ukrainian medium 76.7 MB at 22.05 kHz with three voices. Published [voice catalogue](https://huggingface.co/rhasspy/piper-voices). | Home Assistant service and dependable lightweight synthesis |
| [HolosTTS](https://github.com/patriotyk/HolosTTS) | Ukrainian, 24 kHz, voice embeddings and streaming. INT8 nonstreaming ≈ 323 MB, FP32 ≈ 547 MB. | Compare expressiveness and streaming with larger hardware |
| [jetson-voice](https://github.com/dusty-nv/jetson-voice) | Native JetPack 4 TensorRT project with FastPitch and HiFiGAN, English example voice. | Existing GPU TTS implementation for the original Jetson generation |
| [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) | C/C++ and Python edge speech runtime with VITS and other model families, including a documented CUDA 10.2 build. | Existing ARM64/GPU runtime and alternative model deployment |
| [PrimeTTS](https://github.com/vieenrose/jetson-tts) and [edge-speech-gpu-bench](https://github.com/vieenrose/edge-speech-gpu-bench) | Nano-specific 8 kHz Chinese/English models, CPU measurements, GGML CUDA patches. | GPU performance engineering reference |

The Nano-specific [published GPU measurements](https://github.com/vieenrose/edge-speech-gpu-bench#-real-jetson-nano-gen1--the-device-measurements-2026-06-15)
are useful context (Matcha GGML CUDA RTF 0.184, sherpa CPU RTF 0.347 with
different models and sample rates).

## Hardware inspected over SSH

| Component | Device |
| --- | --- |
| Board | NVIDIA Jetson Nano Developer Kit, 4 GB LPDDR4 |
| CPU | Four Arm Cortex-A57 cores |
| GPU | Tegra X1, 128 Maxwell CUDA cores (compute capability 5.3) |
| OS | Ubuntu 18.04.6, aarch64, L4T R32.7.6, kernel 4.9.337-tegra |
| GPU stack | CUDA 10.2, cuDNN 8.2.1, TensorRT 8.2.1 |
| Power mode | MAXN during testing |

Sources: [Jetson Nano hardware](https://developer.nvidia.com/embedded/jetson-nano),
[JetPack 4.6.6 EOL announcement](https://forums.developer.nvidia.com/t/announcing-end-of-life-for-nvidia-jetpack-4-with-the-release-of-jetpack-4-6-6/314301),
[FP16/FP32 on Nano](https://forums.developer.nvidia.com/t/onnx-tensorrt-engines-fp16-32/346691/7).

## CPU benchmark on the Jetson Nano (ONNX Runtime 1.20.1, 4 threads, MAXN)

| Engine | Alert first audio | Status first audio | Narration RTF | Narration speed | Peak process RSS |
| --- | ---: | ---: | ---: | ---: | ---: |
| Piper Lada x-low | 0.124 s | 0.235 s | 0.193 | 5.18× | 269 MiB |
| Piper Ukrainian medium | 0.755 s | 2.091 s | 0.316 | 3.16× | 460 MiB |
| liltts Siren FP32 | 0.936 s | 2.920 s | 0.388 | 2.58× | 387 MiB |
| HolosTTS INT8 | 2.895 s | 8.478 s | 1.110 | 0.90× | 856 MiB |
| HolosTTS INT8 streaming | 1.947 s | 2.635 s | 2.038 | 0.49× | 823 MiB |

GPU utilization stayed at 0% in these CPU-only runs; max system RAM 1,385 MB,
max CPU temperature 49.5 °C, no swap. Audio samples:
[Piper Lada](../results/nano/piper-lada-cpu-4t-narration.wav),
[Piper medium](../results/nano/piper-medium-cpu-4t-narration.wav),
[liltts](../results/nano/liltts-cpu-4t-narration.wav),
[HolosTTS](../results/nano/holos-int8-cpu-4t-narration.wav);
full JSON in [results/nano](../results/nano/).

### CPU optimizations on Nano

| liltts configuration | Alert first audio | Status first audio | Narration RTF | Peak RSS |
| --- | ---: | ---: | ---: | ---: |
| Four threads, original FP32 | 0.936 s | 2.920 s | 0.388 | 387 MiB |
| Four threads, INT8 matrix weights | 0.857 s | 2.500 s | 0.349 | 297 MiB |
| Four threads, sentence-split FP32 announcements | 0.396 s | 0.529 s | — | 376 MiB |
| Two threads, FP32 narration | — | — | 0.627 | 370 MiB |

INT8 matrix weights saved ≈ 90 MiB and ≈ 10% narration time. A 60-minute
audiobook takes ≈ 12 min with Piper Lada, 19 min with Piper medium, 23 min
with liltts at these RTFs (excluding translation and encoding).

## Native GPU benchmark on the Jetson Nano (ORT 1.11 CUDA)

Same opset-16 overlap-add model, real Ukrainian phonemes, 24 kHz, two warm
repetitions per utterance, model resident across runs:

| Backend | Alert inference | Status inference | Narration RTF | Narration speed | Peak system RAM | Peak GPU |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| CPU, 4 threads | 0.967 s | 2.701 s | 0.3851 | 2.60× | 1,111 MB | 0% |
| CUDA FP32, 4 CPU threads | 0.319 s | 0.746 s | 0.1065 | **9.39×** | 1,678 MB | 99% |

CUDA accelerated narration **3.61×** over CPU; 60-minute audiobook ≈ 6.4 min
of warm inference. CPU/CUDA WAVs match sample counts with correlation >
0.9999999 on all six utterances — audition
[GPU](../results/native-overlap-cuda/narration.wav) vs
[CPU](../results/native-overlap-cpu/narration.wav), see
[parity](../results/native-gpu-parity.json) and
[timings](../results/native-summary.json). Stress run: 40 warm inferences,
162.51 s audio in 18.86 s graph time, 99% GPU, zero swap
([results/native-overlap-cuda-stress](../results/native-overlap-cuda-stress/summary.json)).
Expressive voice Boyd/happy: CUDA 0.361 s vs CPU 1.060 s median
([results/native-boyd-happy-cuda](../results/native-boyd-happy-cuda/alert.wav),
[parity](../results/native-emotion-parity.json)).

## RK3588 (Orange Pi CM5) results

Piper fixed-window NPU decoder: Lada **12.46×** (NPU first audio 0.239 s,
CPU→NPU time 6.67 → 1.69 s, waveform correlation 0.9999986), Ukrainian medium
**8.74×**. GrainSpeech native NEON CPU: 13.6–14.5× with 27–34 PCM blocks.
Supertonic 3 corrected hybrid (NPU duration/encoder/vocoder + CPU FP32
estimator): 1.41×. Full tables and samples:
[results/cm5/README.md](../results/cm5/README.md) and
[results/quality-ukrainian/README.md](../results/quality-ukrainian/README.md).

Ukrainian stress front-end (lilstressor-uk v17 neural + dictionary chain,
`src/engines/ukrainian_stress.py`): heteronym accuracy 97.1 % vs 52.9 %
dictionary-only, 7.3 ms/sentence on the CM5 —
[results/stress-benchmark](../results/stress-benchmark/README.md) and
[model-radar.md](model-radar.md).

### mova-tts batch lane (RTF-gated, admitted)

[mova-tts](https://huggingface.co/Mikhailo/mova-tts) (NeuTTS-Air fine-tune,
0.7 B, Apache-2.0) runs on the CM5 CPU as a GGUF Q8_0 through llama.cpp, behind
the `mova` compose profile sidecar (`deploy/mova.Dockerfile` +
`deploy/compose.mova.yaml`) — the same batch-lane sidecar pattern proposed for
fish-speech. The prescribed mova-tts package samples on top of llama.cpp logits
and decodes through the NeuCodec ONNX decoder; front-end included, the spike
measured **median RTF 3.368** over the fixed direction-benchmark paragraphs
(repeats 3.014–3.42, all takes valid, watermark on, 4 threads) — the ≤ 20 gate
passes with a wide margin, so a ~1 hour audiobook chapter set renders in ~5.6
overnight CPU hours. Evidence: [results/mova-tts/README.md](../results/mova-tts/README.md)
produced by `src/benchmarks/mova_rtf_cm5.py`. Engine id `mova-tts`, 24 kHz,
speeds [1.0], styles ["neutral"]; the worker registers it only while the
sidecar answers `/health`, and curated preset narrator voices (tetiana,
mykyta, oleksa — no cloning in this change) are in
`src/books/voices.catalog.json`.

## Workstation reference

`results/workstation*` establish the x86 CPU reference and verify exported
model formats; use them for compatibility and regression checks across exports.

## Deployment targets

A warm announcement first-audio below **0.7 s**, narration RTF below **0.5**
and a memory budget that leaves RAM for the OS and other home services are
the decision targets. The adapted GPU graph is the strongest candidate for an
expressive Ukrainian audiobook worker on this Nano; Piper Lada remains the
fastest CPU-only path for short automation alerts and Wyoming/Home Assistant.
