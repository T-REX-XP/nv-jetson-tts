# Design

## Context

- `POST .../direction/compare` already runs up to 4 configs without saving and builds `side_by_side` from primary pieces per source clip (`primary_pieces` in production.rs).
- The stress benchmark established the repo pattern: fixtures under `results/<name>/fixtures/`, hand-verified labels (4 of my own stress labels were wrong initially — verification against ukrainian-word-stress + slovnyk.ua caught them), JSON evidence produced by scripts.
- `benchmark_direction.py` exists but produces no gold-based scores.

## Goals / Non-Goals

**Goals:**
- Gold fixtures with documented verification; deterministic scorer; CLI benchmark writing JSON evidence.
- Compare UI shows scores and can promote a config.
- Metrics reusable by `attribution-cast-context` for before/after measurement.

**Non-Goals:**
- No audio-quality scoring (WER/MOS) in this change — speaker/emotion/casting metrics only.
- No CI gate on scores yet (advisory reporting first; a threshold gate can follow once baselines exist).
- No automatic fixture generation from LLM output (gold stays human-verified).

## Decisions

- **Fixture format**: book input JSON plus `gold` map: clip id → `{speaker, emotion?}`; primary-piece comparison reuses the existing `primary_pieces` semantics so UI and CLI agree.
- **Scorer**: `src/benchmarks/score_direction.py` — pure function `score(plan, gold, catalog) -> metrics` plus CLI; unit-tested with synthetic plans (perfect, swapped, split-cast, wrong-gender cases).
- **Metrics**: speaker_accuracy (clip-weighted), cast_consistency (1 − split characters / characters), gender_mapping_correctness (assigned voice catalog gender vs inferred/gold gender on hard-confidence characters), emotion_accuracy (labeled subset only).
- **Evidence layout**: `results/direction-benchmark/fixtures/*.json` + `results/direction-benchmark/runs/<date>-<config-slug>.json` with config, metrics, per-clip disagreements.
- **Promotion storage**: `studio_production` gains `default_provider`/`default_model` columns (book-scoped); global default remains the env `TTS_DIRECTION_PROVIDER`; resolution order: book default > global env > built-in.
- **UI**: compare dialog gains a fixture selector and a score column; each run row gets a "Promote" action (book-scoped by default, global option).

## Risks / Trade-offs

- Gold label errors — mitigated by the verification-source discipline and review; fixtures are small (2–3 chapters) to keep verification cheap.
- Primary-piece comparison can hide multi-speaker clips — acceptable for v1; per-piece scoring can follow.
- Promotion precedence (book > global > built-in) must be documented to avoid confusion when env and book default disagree.
