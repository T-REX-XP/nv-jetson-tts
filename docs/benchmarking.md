# Benchmarking

How we measure, and how to reproduce it. The working rules for evidence live in
[rules/benchmarking.md](rules/benchmarking.md).

## Protocol

- The harness renders three original Ukrainian scenarios with the same input
  text for each engine: a short **alert**, a **status** sentence and four
  presegmented **narration** sentences approximating chapter production.
- Warm tests use the **median of three** requests after one cold announcement.
  Timing includes the text frontend and generation, excludes WAV serialization.
  **First audio** is the delay until the first nonempty chunk is available.
- Output is mono PCM WAV; the benchmark rejects empty, silent or non-finite audio.
- **RTF** = synthesis wall time / generated audio duration. First-audio
  latency and peak sampled RSS are independent metrics; `tegrastats` records
  system-wide RAM, clock and GPU utilization during hardware runs.
- For all engines the shared lightweight liltts normalizer expands numbers
  and common units. Piper medium receives lowercase text with stress marks
  removed. Holos uses its upstream IPA frontend in dictionary-only mode.
- Repeat each short case three times and run a longer stability sample; record
  model hash/revision, hardware configuration, settings, reference voices and
  generated samples.

## Entry points

All run from the repository root with the benchmark venv active
(`pip install -r requirements/benchmark.txt`); outputs are written to
`--output` (default `results/local/`):

| Command | What it measures |
| --- | --- |
| `python src/benchmarks/benchmark.py <engine> --threads N --repeats 3 --output …` | CPU harness: liltts, piper-lada, piper-medium, holos-int8, holos-int8-stream (engines: `--help`) |
| `python src/benchmarks/studio_benchmark.py` | Small Ukrainian scene with alternating audiobook voices on real hardware |
| `python src/benchmarks/rk_piper_benchmark.py` | Warm CPU vs physical RK3588 NPU Piper decoding, identical streams |
| `python src/benchmarks/benchmark_holos_accelerator.py` | Real Holos windows through the Jetson CUDA decoder |
| `python src/benchmarks/benchmark_holos_rknn.py` | Fixed RKNN windows on RK3588 vs captured FP32 speech |
| `python src/benchmarks/benchmark_audiobooker.py` | Upstream Audiobooker rendering/cache/effects/mixing on both devices |
| `python src/benchmarks/benchmark_storyteller.py` | AI Storyteller chapter renderer + ambience mixer with local voices |
| `python src/benchmarks/mova_nano_probe.py` | Compatibility probe: legacy CUDA llama.cpp + NeuCodec decoder (not production quality) |
| `python src/benchmarks/benchmark_stress.py --out results/stress-benchmark/<host>` | Stress front-end providers (dictionary/neural/chain/naholos): heteronym accuracy vs gold fixture, coverage, latency, agreement |
| `python src/benchmarks/benchmark_direction.py --fixtures results/direction-benchmark/fixtures --providers rules,mistral --output results/direction-benchmark/runs/<name>` | Cast-direction providers over gold fixtures: per-fixture speaker/gender/emotion scores (see [audiobook-studio.md](audiobook-studio.md)) |
| `python src/benchmarks/score_direction.py --plan PLAN.json --fixture FIXTURE.json [--output OUT.json]` | Score one cast plan against one gold fixture (same metrics, CLI) |
| `.cache/native_probe <model> <inputs> <cpu\|cuda\|trt-fp32\|trt-fp16> <threads> <repeats> <out>` | Native graph-inference benchmark (see [native-gpu.md](native-gpu.md)) |
| `python bot/smoke_test.py --research .. --binary bot/target/release/jetson-tts-bot --output bot/smoke-results` | End-to-end bot integration test against a mock Telegram server (real GPU/CPU voices) |
| `python bot/cluster_enrollment_smoke.py …` | Cluster enrollment/routing integration test (spawns `src/cluster/cluster_agent.py`) |

## Where evidence goes

Committed evidence lives under `results/<topic>/` with a `README.md` and JSON
summaries; see [results.md](results.md). Default local outputs go to
`results/local/` (git-ignored). Never hand-edit files under `results/` —
regenerate them with the scripts.
