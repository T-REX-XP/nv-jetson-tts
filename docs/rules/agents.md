# Rules: working with AI agents in this repo

[AGENTS.md](../../AGENTS.md) is the entry point loaded by Vibe (and other
agents) at startup; this page is the human-readable version of the same
rules. Project skills live in [`.vibe/skills/`](../../.vibe/skills/) — load the
matching skill instead of re-deriving a workflow.

1. **Read `AGENTS.md` first**, then the doc for the area you are changing
   (`docs/`, `bot/README.md`, `deploy/README.md`).
2. **Respect the layout.** Sources are under `src/<topic>/`; imports are
   `src.<topic>.<module>` with the repo root on `sys.path`; repo-root anchors
   in `src/**` scripts use `parents[2]`; run everything from the repo root.
3. **Run the checks before claiming done** (see
   [CONTRIBUTING.md](../../CONTRIBUTING.md)): `compileall`, `unittest`,
   `ruff check .`, `bash -n`, `check_doc_links.py`, and for `bot/` changes
   `cargo fmt --check && cargo clippy --all-targets --locked -- -D warnings && cargo test --locked`.
4. **Evidence over claims** for any measurement — [benchmarking.md](benchmarking.md).
5. **Never touch secrets or generated data** — [security.md](security.md);
   `results/` is regenerated, not edited.
6. **Keep docs in sync** — [documentation.md](documentation.md), including
   `AGENTS.md` and the skills themselves when a workflow changes.
7. **Small, reversible diffs.** Don't reformat legacy files; don't move files
   without updating code, Dockerfiles, scripts, smoke tests and docs in the
   same change.
8. **Hardware claims need hardware.** Benchmarks that require the Jetson Nano
   or the CM5 must say so and link to committed evidence; simulate nothing
   silently.
