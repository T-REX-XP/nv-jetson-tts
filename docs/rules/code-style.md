# Rules: code style

1. **Match the file you touch.** The legacy research scripts are intentionally
   compact (long lines, dense expressions) — do not reformat them; `ruff
   format` is opt-in for new files only (see `.pre-commit-config.yaml`).
2. **Imports across `src/` topics** are package-style:
   `from src.engines.rk_piper import StreamingPiper`, with the repository root
   on `sys.path` via `Path(__file__).resolve().parents[2]` in runnable scripts.
   Tests run with `PYTHONPATH=.`.
3. **Anchors:** the repository root in any `src/**` script is
   `Path(__file__).resolve().parents[2]`; the model cache is `<root>/.cache`.
   Never introduce cwd-relative paths for repo assets.
4. **Lint gate:** `ruff check .` (pyflakes + hard errors, configured in
   `pyproject.toml`) must pass; `python -m compileall -q src tests bot scripts`
   must pass; `bash -n` on every shell script.
5. **Rust (`bot/`):** `cargo fmt --check` and
   `cargo clippy --all-targets --locked -- -D warnings` must pass; keep
   `--locked` builds.
6. **Shell scripts** start with `#!/usr/bin/env bash` + `set -euo pipefail`
   and stay LF (`.gitattributes` enforces it) because they run on the Linux
   devices.
7. **Line endings:** the index stores LF (`* text=auto`); Windows checkouts use
   CRLF via `core.autocrlf`. Don't commit CRLF-only fixes.
8. **Commits:** short imperative subject ("Add …", "Fix …", "Redesign …"),
   matching `git log`; one logical change per commit.
9. **Generated artifacts:** `results/` is committed evidence;
   `.cache/`, `.venv/`, `bot/target/`, `bot/data/`, `results/local/` are not.
