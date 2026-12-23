# Proposal

## Why

The compare endpoint shows side-by-side speaker labels but no scoring against ground truth — there is no way to know which provider/model is actually better, to catch regressions, or to satisfy the repo evidence rule for direction quality. The owner asked for "a proper tool for testing that procedure".

## What Changes

- **Gold fixtures**: hand-verified dialogue→speaker label sets (same discipline as the stress fixtures: verified against dictionaries/sources, documented), versioned under `results/direction-benchmark/fixtures/`.
- **Scoring harness**: metrics for speaker accuracy, cast consistency (same character → same canonical name everywhere), gender-mapping correctness vs the voice catalog, and emotion accuracy where labeled.
- **CLI benchmark** producing JSON evidence under `results/` via repo scripts only (never hand-edited).
- **Compare UI scoring**: run up to 4 provider/model configs against fixtures or selected chapters, see per-config scores next to the existing side-by-side table, and **promote a config** to book/default default.

## Capabilities

### New Capabilities

- `direction-benchmark`: gold fixtures, scoring metrics, and the evaluation workflow for direction configs.

### Modified Capabilities

None yet.

## Impact

- New `src/benchmarks/score_direction.py` + extension of `benchmark_direction.py`; fixtures + outputs under `results/direction-benchmark/`.
- Bot compare endpoint extension (score action, promotion); Studio UI score column + promote button.
- Book-level default provider/model storage (DB).
- Consumed later by `attribution-cast-context` to measure before/after.
