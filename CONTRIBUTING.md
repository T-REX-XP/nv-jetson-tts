# Contributing

Thanks for helping improve this project — bug reports, documentation,
benchmarks on new hardware and code are all welcome. Please read
[CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) and [SECURITY.md](SECURITY.md) first.

## Repository map

| Path | Contents |
| --- | --- |
| `src/benchmarks/` | Python benchmark harnesses (CPU/GPU/NPU, streaming, upstream tools) |
| `src/engines/` | Importable synthesis backends (liltts, Piper RKNN, Holos, Supertonic, GrainSpeech, Audiobooker adapter) |
| `src/prepare/` | Model download/conversion scripts and the liltts graph adapter (`legacy_liltts.py`) |
| `src/cluster/` | Enrollment agent and the RK3588 worker service (`cluster_agent.py`, `cm5_worker.py`) |
| `src/books/` | Book direction and Audiobooker production pipeline |
| `src/native/` | C++ probes/bridges against the Jetson GPU runtime |
| `scripts/` | Host install/prepare shell scripts + `check_doc_links.py` |
| `tests/` | Python unit tests (`python -m unittest discover -s tests`) |
| `bot/` | Rust Telegram bot + admin console (see [bot/README.md](bot/README.md)) |
| `deploy/` | Docker Compose deployment, Dockerfiles, Prometheus (see [deploy/README.md](deploy/README.md)) |
| `docs/` | User documentation; `docs/rules/` holds the working rules |
| `results/` | Measured evidence (JSON reports, audio samples) — do not edit by hand |
| `.vibe/` | Project-local AI skills and agents (see [AGENTS.md](AGENTS.md)) |

## Development setup

```bash
# Python research tooling (workstation or the Nano with Python 3.11+)
python3.11 -m venv .venv
.venv/bin/pip install -r requirements/dev.txt        # includes the benchmark deps

# Rust bot
cd bot && cargo build --release --locked && cargo test
```

On the original Jetson Nano use a standalone musl `uv` binary or a newer
user-space Python; the system Python is 3.6.9. See [docs/quickstart.md](docs/quickstart.md).

## Checks before opening a PR

```bash
# Python syntax + unit tests
python -m compileall -q src tests bot scripts
PYTHONPATH=. python -m unittest discover -s tests -v

# Lint (ruff: pyflakes + pycodestyle errors only, so legacy code stays untouched)
ruff check .

# Shell syntax
bash -n scripts/*.sh deploy/*.sh bot/install-service.sh

# Markdown links inside the repo
python scripts/check_doc_links.py

# Rust
cd bot && cargo fmt --check && cargo clippy --all-targets -- -D warnings

# Or run everything through pre-commit
pip install pre-commit && pre-commit run --all-files
```

CI (`.github/workflows/ci.yml`) runs the same checks on every pull request.

## Rules of the road

The detailed rules live in [`docs/rules/`](docs/rules/README.md). The short
version:

- **Evidence over claims.** Any performance or quality statement in docs or PRs
  must link to a JSON report or audio sample under `results/` produced by the
  scripts in this repo (see [docs/rules/benchmarking.md](docs/rules/benchmarking.md)).
- **Never commit secrets or generated data.** `*.env`, `.cache/`, `.venv/`,
  `bot/data/`, `bot/target/` are git-ignored; keep them that way.
- **Preserve model licenses.** Downloaded models keep their upstream licenses;
  record them in [docs/model-licenses.md](docs/model-licenses.md).
- **Small, reversible changes.** Match the existing style of the file you touch;
  commits are short imperative messages ("Add …", "Fix …"), see `git log`.
- **Docs and code together.** A behavior change updates the relevant
  `docs/` page, `README.md` links and the AI-facing `AGENTS.md`/skills when
  the workflow changes.

## Pull requests

1. Fork the repo and create a branch from `main` (`feature/…`, `fix/…`).
2. Keep one logical change per PR; describe the motivation and the evidence.
3. Use the PR template and link related issues.
4. Make sure CI is green. Maintainers review within a few days.
