# Distributed audiobook and Orange Pi CM5 validation

The original Jetson Nano 4 GB and Orange Pi CM5 (RK3588S, 8 GB) run two independent synthesis slots coordinated by the existing Rust service. The CM5 runs DietPi on Debian 13, Linux 6.1.172-vendor-rk35xx, RKNPU driver 0.9.8 and RKNN Runtime 2.5.0. The ONNX CPU encoder generates variable-length latents and the fixed-window decoder executes on the physical NPU.

## Physical NPU benchmark

Three warm runs of the same original 332-character Ukrainian scene on each backend, using a two-thread ONNX CPU encoder and the same fixed-window decoder graph.

| Model | CPU speed | NPU speed | NPU first audio | CPU time per CPU → NPU run | Waveform correlation |
|---|---:|---:|---:|---:|---:|
| Piper Lada | 5.29× | **12.46×** | 0.239 s | 6.67 → 1.69 s | 0.9999986 |
| Piper Ukrainian Medium | 3.66× | **8.74×** | 1.21 s | 14.00 → 3.83 s | 0.9999972 |

The NPU decoder reduced CPU time by 75% and 73%, respectively. NPU load peaked at 41% and 50% on a core. CPU and NPU trials were consecutive rather than thermally isolated, so the recorded sensor readings describe the test runs. A longer temperature-controlled endurance test is needed to quantify thermal benefits. The driver's successful execution and nonzero NPU load establish physical accelerator use. [Raw metrics](cm5-benchmark.json) · [Lada NPU audio](lada-npu.wav) · [Medium NPU audio](medium-npu.wav)

## Concurrent synthesis

Two simultaneous HTTP PCM streaming requests generated 77.75 seconds on Jetson CUDA and 94.91 seconds on the CM5 NPU in 12.19 seconds wall time. The first PCM arrived after 1.25 seconds on the Jetson and 0.45 seconds on the CM5 in this test. Both streams matched the corresponding finalized WAV sample-for-sample. The coordinator observed simultaneous running jobs. [Concurrent test](cluster-smoke.json)

The Studio rendered four clips on both devices concurrently and assembled a two-chapter M4B containing 81.11 seconds of speech. The four clips completed in 10.61 seconds. [Studio report](studio-parallel.json) · [M4B sample](studio-parallel.m4b)

## Audiobook production frameworks

We tested actual rendering pipelines with the local hardware backends, using the same six-line Ukrainian scene and three roles. For the experiments, the source dialogue and cast were manually assigned. Narration uses Piper Medium on the CM5, Olena uses liltts Siren with happy delivery, and Andrii uses liltts Boyd with thoughtful delivery.

| Project | Test | Assessment |
|---|---|---|
| [Audiobooker](https://github.com/draca-glitch/Audiobooker), MIT, a42f4d5 | 59 upstream parser, render, effects and book tests passed on CM5. Actual GPU/NPU scene rendered in 2.83 seconds, mixed in 0.051 seconds, 32.24 seconds of output. Six cached clips reused without synthesis. | Adopt the segment renderer, deterministic cast mapping, resumable cache, per-character effects, ambient and one-shot SFX mixing. Its LLM dialogue attribution still needs Ukrainian validation. |
| [AI Storyteller](https://github.com/Ahmad1765/ai-storyteller), bafea4d | 9 upstream English attribution tests passed. Actual Voicebox-adapted scene rendered and mixed on CM5 in 7.27 seconds, 33.34 seconds of audio. | Useful web-oriented soundscape and FFmpeg mixing reference. Its default heuristic failed a Ukrainian em-dash dialogue example, and its renderer runs lines sequentially. |
| [Folivox](https://github.com/vatavale/folivox) | 21 prior reader and markup tests passed. | Strong reference for Whisper-based quality assurance, book intake, chapter checkpoints and expressive voice cloning. Its native neural engines require separate compatibility and quality tests on these boards. |
| [Kenkui](https://github.com/D1zzl3D0p/kenkui) | 57 prior EPUB and dialogue-tag tests passed in Linux. | Strong cast/alias tracking and structured book workflow. Its Pocket-TTS CPU engine requires separate Ukrainian and device evaluation. |
| [TTS-Story](https://github.com/Xerophayze/TTS-Story) and [AudioBard](https://github.com/oscarbol09/audiobard) | Research candidates; source and feature descriptions reviewed. | Consider their editor and character-planning workflows. AudioBard's Piper-based offline mode is particularly relevant. |
| [Soundbox](https://github.com/mirli-ai/soundbox) | Research candidate; feature descriptions reviewed. | Relevant to soundtrack, SFX and mastering workflows. The generative models need independent hardware benchmarks. |

Listen to the [Audiobooker dry scene](audiobooker-cm5/dry.wav), [mixed scene](audiobooker-cm5/mixed.wav), and [AI Storyteller mix](storyteller/mixed.wav). The sound cues are original procedural test assets, included to validate placement, layering and fades. They demonstrate the mixer functionality and can be replaced with appropriate licensed music and SFX. [Audiobooker metrics](audiobooker-cm5/audiobooker-hardware.json) · [upstream tests](audiobooker-cm5/upstream-tests.log) · [Storyteller metrics](storyteller/storyteller-hardware.json)

The project now includes adapters and reproducible benchmark runners for both reference projects. The Studio can already render mixed-engine clips in parallel. Integrating a full sound-design editor and automatic contextual casting into that UI is a subsequent implementation step. For quality review, use listening tests in addition to waveform metrics and evaluate Ukrainian speech-recognition QA on the CM5.

The [Speech sandbox](http://192.168.1.153:8098/sandbox) auditions voices and emotions, streams audio, compares two engines, and displays the telemetry and independent pause/resume controls for each board. It also exposes dry and mixed previews of the actual Audiobooker sample, with adjustable gains and a cue delay mixed by Audiobooker on the CM5.

The browser verification covers [desktop](sandbox-desktop.png) and [mobile](sandbox-mobile.png), pausing and resuming the CM5, GPU rendering during a CM5 pause, side-by-side streaming, and producing a fresh [adjusted mix](sandbox-custom-mix.wav). See [sandbox-browser.json](sandbox-browser.json) for the observed first-PCM timings and verification results.
