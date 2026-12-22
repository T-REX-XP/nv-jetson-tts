# Rules: benchmarking and evidence

1. **Evidence over claims.** Any performance, latency, memory or quality
   statement in docs, READMEs, PRs or commit messages must link to a JSON
   report or audio sample under `results/` (or `bot/smoke-results/`) produced
   by a script in this repository. State the device, backend, thread count,
   model revision and date.
2. **Use the shared protocol.** Same input text across engines; median of
   three warm runs after one cold run; first-audio latency, RTF and peak RSS
   reported separately; reject empty/silent/non-finite audio. See
   [docs/benchmarking.md](../benchmarking.md).
3. **GPU/NPU claims require provider placement proof.** A run that fell back
   to CPU is a CPU result. Use the `profile` argument of `src/native/native_probe.cpp`
   or NPU load readings (`/sys/kernel/debug/rknpu/load`) to prove accelerator
   execution, and report waveform parity against the reference backend
   (correlation threshold used so far: > 0.9999).
4. **Never hand-edit `results/`.** Regenerate with the scripts; local throwaway
   output goes to `results/local/` (git-ignored).
5. **Record revisions.** `src/prepare/prepare.py` pins and prints exact Git /
   Hugging Face revisions — quote them in the report README.
6. **Thermals and concurrency are part of the measurement.** Note power mode,
   thread counts, whether runs were thermally isolated, and peak
   RAM/temperature/swap from `tegrastats`.
7. **Negative results are evidence too.** Failed conversions (e.g. the
   Supertonic all-NPU estimator, FP16 TensorRT `OneHot`) stay in `results/` with
   the failure log and the corrected configuration that replaced them.
