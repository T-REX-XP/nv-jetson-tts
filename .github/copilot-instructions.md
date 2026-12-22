# Copilot instructions for nv-jetson-tts

This repository combines offline TTS **research tooling** (Python/C++
benchmarks for Jetson Nano and RK3588) with a **Rust Telegram bot + web admin
console** (`bot/`) and a **Docker Compose cluster deployment** (`deploy/`).

- Sources live under `src/` (`src/benchmarks`, `src/engines`, `src/prepare`,
  `src/cluster`, `src/books`, `src/native`); tests in `tests/`, shell tooling
  in `scripts/`, the Rust service in `bot/`, deployment in `deploy/`.
- Read [AGENTS.md](../AGENTS.md) first — it is the authoritative repo map and
  ruleset, with links to `docs/` and the project skills in `.vibe/skills/`.
- Run checks from [CONTRIBUTING.md](../CONTRIBUTING.md): Python
  `compileall`/`ruff`/`unittest`, `cargo fmt --check && cargo clippy -- -D warnings`
  in `bot/`, `bash -n` on shell scripts, and `python scripts/check_doc_links.py`.
- Never commit secrets (`*.env`, `.cache/`, `bot/data/`, `bot/target/`).
- Performance or quality claims must link to evidence under `results/`
  (see `docs/rules/benchmarking.md`); `src/` modules import each other as
  `src.<topic>.<module>` with the repository root on `sys.path`.
- Downloaded models keep their upstream licenses — see `docs/model-licenses.md`.
- Match the existing style of each file; the legacy research scripts are
  intentionally compact and are not auto-formatted.
