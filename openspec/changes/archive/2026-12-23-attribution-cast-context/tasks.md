# Tasks

## 1. Confidence model and attribution rework

- [x] 1.1 Implement the confidence model in `plan_book`; remove the blind `previous` fallback; restrict turn-taking to distinct identified speakers.
- [x] 1.2 Update `test_book_direction.py` expectations deliberately (document each intentional change); add new tests for no-blind-inheritance and confidence levels.

## 2. Cast-context model calls

- [x] 2.1 Chapter-batched prompts with cast list + turn history + character cap; `unknown` instruction; provider metadata records confidence counts.
- [x] 2.2 Consume `input.cast` from `cast-extraction-mistral`; tests with mock providers.

## 3. Review queue

- [x] 3.1 `studio_review` table + GET/confirm/correct endpoints; corrections stored as overrides (change 2 mechanism).
- [x] 3.2 Studio UI: review queue list + clip badges; threshold env `TTS_ATTRIBUTION_REVIEW_THRESHOLD`.
- [x] 3.3 Rust tests: queue flow, correction becomes override, verification unchanged.

## 4. Measurement

- [x] 4.1 Run `direction-scored-benchmark` fixtures before/after; commit both JSON reports under `results/direction-benchmark/runs/`.
- [x] 4.2 Record the measured delta in the change archive notes.

## 5. Verify, deploy, archive

- [x] 5.1 Full check battery; deploy bot (Jetson) + worker image (CI → CM5).
- [x] 5.2 Verify on a real book: re-run with force, review queue populates, correction persists across a second re-run.
- [x] 5.3 Update docs; archive this change.
