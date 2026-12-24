# Results index

Committed measurement evidence. Every directory holds JSON reports and audio
samples produced by the scripts in `src/`; regenerate, never hand-edit.

| Path | Evidence |
| --- | --- |
| `results/nano/` | CPU benchmark on the 4 GB Jetson Nano (per-engine JSON medians + narration WAVs) |
| `results/workstation*/` | x86 CPU reference runs and export compatibility checks |
| `results/native-cpu/`, `results/native-cuda/` | Native probe CPU/CUDA runs |
| `results/native-overlap-*/` | Overlap-add adapted graph: CPU/CUDA, profiling, 40-inference stress test |
| `results/native-boyd-happy-*/`, `results/native-emotion-parity.json` | Expressive voice (Boyd/happy) CPU vs CUDA parity |
| `results/native-summary.json`, `results/native-gpu-parity.json`, `results/legacy-parity.json`, `results/overlap-parity.json` | Aggregate summaries and graph-conversion parity |
| `results/tensorrt/` | Failed FP16 TensorRT 8.2 engine build log (OneHot plugin missing) |
| `results/quality-ukrainian/` | Six-voice Ukrainian comparison incl. Supertonic correction, stress dictionary, Holos accelerator ([README](../results/quality-ukrainian/README.md)) |
| `results/cm5/` | Orange Pi CM5: physical NPU benchmark, concurrent streaming, Audiobooker/Storyteller scenes ([README](../results/cm5/README.md)) |
| `results/studio-nano/` | Audiobook Studio validation on the Nano, incl. Piper RKNN preparation |
| `results/full-book/`, `results/full-book-supertonic/` | Complete Фарбований Лис production (68 clips) on both devices |
| `results/book-library/` | UABooks crawler/reader/Studio-import evidence |
| `results/cluster/` | Cluster enrollment and routing reports |
| `results/direction-benchmark/` | Book-direction provider benchmarks (rules vs Mistral, side-by-side) |
| `results/mova-tts/` | mova-tts (llama.cpp) RK3588 CPU RTF spike — gate PASSED, median RTF 3.37 ([README](../results/mova-tts/README.md)) |
| `results/fishspeech/` | fish-speech 1.5 Ukrainian CM5 feasibility spike — gate STOPPED, median RTF 44.0 > 20; integration not built ([README](../results/fishspeech/README.md)) |
| `results/stress-benchmark/` | Ukrainian stress front-end: heteronym accuracy, coverage, latency on desktop + CM5 ([README](../results/stress-benchmark/README.md)) |
| `results/ui-redesign/` | Browser verification of the admin console (desktop/mobile) |
| `bot/smoke-results/` | Bot integration reports: queue, codecs, progress, forwarding, typing, article, guide |

The top-level root README of this project links the headline numbers.
