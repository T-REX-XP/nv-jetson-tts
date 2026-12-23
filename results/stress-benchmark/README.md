# Stress front-end benchmark evidence

Produced by `src/benchmarks/benchmark_stress.py` (see
[docs/model-radar.md](../../docs/model-radar.md) for the analysis). Do not
hand-edit the generated files.

- `fixtures/` — gold-labeled heteronym sentences + the war-prologue book
  excerpt, with provenance notes.
- `windows/` — desktop baseline (Python 3.14, onnxruntime 1.32, 4 threads).
- `cm5/` — Orange Pi CM5 worker container (Python 3.12, onnxruntime 1.22.1,
  aarch64, 4 threads): heteronym accuracy 97.1 % neural vs 52.9 % dictionary,
  7.3 ms/sentence neural latency.

Each host directory contains `summary.json` (full metrics), `README.md`
(tables) and `samples/` (annotated outputs per mode and fixture).
