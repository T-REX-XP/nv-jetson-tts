---
name: smoke-test-bot
description: Load when running the Telegram bot / admin console integration tests (bot/smoke_test.py, books_smoke.py, studio_smoke.py, cluster_smoke.py, cluster_enrollment_smoke.py) or changing bot/ behavior.
---

# Smoke-test the bot and cluster

Docs: [bot/README.md](../../../bot/README.md) (Verification section).

## Build first

```bash
cd bot && cargo build --release --locked && cargo fmt --check && cargo clippy --all-targets --locked -- -D warnings
```

## Integration test (mock Telegram server, real local voices)

```bash
cd bot
../.venv/bin/python smoke_test.py --research .. \
  --binary target/release/jetson-tts-bot --output smoke-results
```

Covers messages/forwards/documents, settings, per-user limits, queue
pause/resume, blocking, cancellation, all four codecs, admin auth, persistence
across restart. Uses a temporary SQLite DB — safe against the deployed service.

## Feature tests

```bash
python bot/books_smoke.py …            # book crawler/reader/Studio import
python bot/studio_smoke.py …          # Studio production flow
python bot/cluster_smoke.py …          # local two-node routing
python bot/cluster_enrollment_smoke.py --research .. --binary target/release/jetson-tts-bot …
                                       # spawns src/cluster/cluster_agent.py locally
```

## Rules

- Reports and captured media go under `bot/smoke-results/<topic>/` and are
  committed as evidence; quote them in docs, never edit them by hand.
- Tests must not need a real BotFather token; mock the Telegram API.
- Run `python -m compileall -q src tests bot scripts`, `ruff check .` and
  `python scripts/check_doc_links.py` before opening a PR that touches bot/.
