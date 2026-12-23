# AGENTS.md — nv-jetson-tts

Offline Ukrainian TTS research + benchmarking for Jetson Nano / RK3588, a
Rust Telegram bot & admin console (`bot/`), and a Docker Compose cluster
(`deploy/`). Read [README.md](README.md) and [docs/README.md](docs/README.md)
for the human docs; the working rules are in [docs/rules/](docs/rules/README.md).

## Layout (sources live under `src/`)

```
src/benchmarks/  CPU/GPU/NPU benchmark harnesses (benchmark.py, rk_piper_benchmark.py, …)
src/engines/     importable backends: rk_piper, holos_accelerated, supertonic_backend,
                supertonic_stress, ukrainian_stress, grainspeech_backend, audiobooker_adapter
src/prepare/    prepare.py (pinned downloads), graph converters, legacy_liltts.py
src/cluster/    cluster_agent.py (enrollment), cm5_worker.py (RK3588 worker)
src/books/      book_direction.py, book_production.py, cloud_direction.py,
                voice_registry.py + voices.catalog.json (automatic casting)
src/native/     native_probe.cpp, native_inputs.py, holos_cuda.cpp, grain_stream.cpp
tests/          python unit tests (PYTHONPATH=. python -m unittest discover -s tests)
scripts/        install-cm5-service.sh, prepare-cm5-*.sh, check_doc_links.py
bot/            Rust bot + web console (bot/README.md); deploy/ = Compose deployment
docs/           documentation + docs/rules/;  results/ = committed evidence
.vibe/skills/   project skills for agents (load instead of re-deriving workflows)
.vibe/agents/   subagent profiles
```

## Conventions agents must follow

- **Imports:** `src` is a namespace package — use `from src.engines.rk_piper import …`.
  Runnable scripts put the repo root on `sys.path` themselves:
  `sys.path.insert(0, str(Path(__file__).resolve().parents[2]))`.
- **Repo-root anchor in `src/**` scripts:** `Path(__file__).resolve().parents[2]`.
  The model cache is always `<repo>/.cache` (git-ignored). Run commands from the repo root.
- **Checks before done** (CI runs the same, see `.github/workflows/ci.yml`):
  `python -m compileall -q src tests bot scripts` · `PYTHONPATH=. python -m unittest discover -s tests`
  · `ruff check .` · `bash -n scripts/*.sh deploy/*.sh bot/install-service.sh`
  · `python scripts/check_doc_links.py` · in `bot/`: `cargo fmt --check && cargo clippy --all-targets --locked -- -D warnings && cargo test --locked`.
- **Evidence rule:** any performance/quality claim must link to JSON/audio under `results/`
  produced by repo scripts (docs/rules/benchmarking.md). Never hand-edit `results/`.
- **Secrets:** never read/write/commit `*.env`, node.env, master.env, or the service env files.
- **Docs stay in sync:** behavior change → update the matching `docs/` page + links in
  `README.md`/`bot/README.md`/`deploy/README.md`, and this file / the skills if the workflow changed.
- **Style:** match the file; legacy `src/` scripts are compact and not auto-formatted.
  Commits: short imperative ("Add …"), one logical change each.
- **Skills:** load the relevant `.vibe/skills/` skill for repeatable workflows
  (prepare-models, run-benchmarks, adapt-liltts-cuda, deploy-rk3588-worker,
  enroll-cluster-node, smoke-test-bot, produce-audiobook).

## Hardware-dependent work

Benchmarks marked Jetson Nano / CM5 need the real boards. On other machines, run
only the CPU tests and the workstation-compatible scripts, and say explicitly
what was not measured.
