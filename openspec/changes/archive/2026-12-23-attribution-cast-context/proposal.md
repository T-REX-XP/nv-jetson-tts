# Proposal

## Why

Current attribution falls back to `previous or recent_role(preceding)` — one wrong guess cascades through a whole dialogue scene — and the LLM batches (3 groups, 450-char prior, no cast list) cannot keep character identity consistent. Low-confidence guesses are saved silently as fact, which is why the owner's screenshot showed mislabeled clips. This change makes attribution cast-aware, honest about uncertainty, and reviewable.

## What Changes

- Attribution prompts receive the **cast list** (from `cast-extraction-mistral`) and recent dialogue turns, batched per chapter instead of per 3 groups.
- **No silent inheritance**: the blind `previous`-speaker fallback is removed; turn-taking applies only between known-distinct speakers; unattributed lines without evidence are marked low-confidence instead of being assigned.
- **Per-line confidence** recorded in the plan; low-confidence lines surface in a Studio **review queue** instead of being saved as final; admin confirmations/corrections become overrides (mechanism from `direction-rerun-preserves-overrides`).
- Explicit anchors (speech tags naming the speaker) always win, as today.
- Before/after measurement on the `direction-scored-benchmark` fixtures, committed as evidence.

## Capabilities

### New Capabilities

- `speaker-attribution`: speaker identification behavior — evidence rules, confidence, and review workflow.

### Modified Capabilities

None yet (introduces the capability; interacts with `book-direction` run semantics).

## Impact

- `src/books/book_direction.py` (`plan_book` attribution rework, prompt, confidence model).
- Bot: review-queue storage + API, clip review badges in Studio, save_plan confidence handling.
- Fixtures/metrics from `direction-scored-benchmark`; evidence JSON under `results/`.
- Existing `test_book_direction.py` expectations updated deliberately where behavior intentionally changes.
