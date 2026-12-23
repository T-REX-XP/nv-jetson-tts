# Design

## Context

- `plan_book` today: `role = anchor or previous or recent_role(preceding) or ROLE_UNKNOWN` (book_direction.py:~212) — the `previous` fallback cascades errors; `recent_role` grabs any capitalized name.
- Model pass batches 3 groups with a 450-char prior and no cast list; failures are swallowed silently.
- Depends on: `book-cast` (cast list), `direction-rerun-preserves-overrides` (override storage), `direction-scored-benchmark` (measurement).
- Existing tests in `test_book_direction.py` encode current turn-taking behavior — some expectations will intentionally change and must be updated deliberately, not deleted.

## Goals / Non-Goals

**Goals:**
- Cast-aware, chapter-batched model attribution with canonical identity resolution.
- Honest confidence per line + review queue instead of silent wrong guesses.
- Measurable before/after on gold fixtures.

**Non-Goals:**
- No real-time/incremental attribution during import.
- No speaker diarization from audio (text-only attribution).
- No changes to emotion detection beyond carrying it through the new confidence model.

## Decisions

- **Confidence model**: anchor = high; model answer agreeing with cast table = high; model only = medium; rules-only cues (names near verbs) = low; no evidence = review. Threshold configurable via env `TTS_ATTRIBUTION_REVIEW_THRESHOLD` (default: below medium queues for review).
- **Fallback removal**: delete the `previous` inheritance; keep `recent_role` only as a low-confidence cue, never as a silent assignment; turn-taking requires both neighbors identified and distinct.
- **Batching**: one model call per chapter (cap characters per call, split oversized chapters), prompt includes cast list (canonical + aliases), the chapter's dialogue groups with tags and 2-turn history, and instructions to answer `unknown` when uncertain; provider metadata records confidence counts.
- **Review queue**: table `studio_review(project_id, clip_id, suggested_speaker, confidence, method, status)`; API `GET .../review`, `POST .../review/{clip}/confirm|correct`; corrections write to the overrides mechanism (change 2) so re-runs keep them; UI badge on clips (extends the existing draft/review states seen in the Studio). **Keying caveat (learned during change 2 verification)**: save_plan regenerates segment ids on every re-run, so the review queue must key clips by `(chapter_id, ordinal)` or source clip id — never by segment id — or entries orphan on re-run.
- **Measurement**: run `direction-scored-benchmark` fixtures before/after; commit both JSON reports under `results/direction-benchmark/runs/` showing the delta.

## Risks / Trade-offs

- More lines land in the review queue if the threshold is strict — tunable, and the queue is the honest alternative to silent errors; admin can lower the threshold per installation.
- Local RKLLM 1.5B quality for Ukrainian literary attribution is limited — cloud provider recommended for best results; rules fallback behavior preserved for offline use.
- Chapter-sized batches increase per-call latency vs 3-group batches — bounded by the character cap; measured in the benchmark.
- Existing saved plans keep old labels until re-run (force re-run from change 2) — documented in the UI.

## Measured delta (task 4.2, 2026-12-23)

Gold fixtures, speaker accuracy, before (`runs/2026-12-23-baseline`) →
after (`runs/2026-12-23-after-attribution`):

- mistral: explicit-tags 1.0→1.0, pronoun-turns 0.778→**1.0** (batching +
  cast list + history fixed unattributed turns and the c7 hard case),
  collective-narration 1.0→1.0. Average 0.926→**1.0**.
- rules: explicit-tags 1.0→1.0, pronoun-turns 0.889→0.889, collective
  0.857→**0.714** — the removed blind `previous` inheritance turns one
  previously-(silently-)correct clip into an honest low-confidence review
  item. Average 0.915→0.868.

Net: model attribution strictly better; rules trade silent luck for honest
review-queue entries.
