# Design

## Context

- `cloud_direction.py` already provides pluggable providers (rules / RKLLM / Mistral) with model catalogs — extraction reuses the same provider contract.
- `voice_registry.py` mapping currently infers gender locally (lexicon/patronymic/verb/pronoun/ending); cast-table metadata should take precedence over local inference but below manual pins.
- Direction input JSON already carries request-scoped data (`engines`, soon `casting` from `admin-casting-console`); cast metadata travels the same way so the worker path needs no extra sync.
- Privacy constraint: book text leaves the LAN only with explicit cloud opt-in (owner requirement from the earlier design discussion).

## Goals / Non-Goals

**Goals:**
- Stable book-level cast with metadata, admin-editable, consumed by mapping and (later) attribution.
- Opt-in cloud usage; local fallback always available.
- Staleness detection via sampled-text hash.

**Non-Goals:**
- No automatic extraction on book import (admin-triggered only, to keep cloud usage explicit).
- No voice-cloning from cast samples in this change.
- No per-chapter cast drift tracking (book-level table only).
- Attribution context consumption is specified here but implemented in `attribution-cast-context`.

## Decisions

- **Sampling**: first chapter + up to 2 dialogue-dense chapters (by dialogue-line ratio), capped total characters (e.g. 24k) to bound cost/latency; sample hash stored for staleness.
- **Extraction contract**: provider prompt returns strict JSON array `{name, aliases[], gender: male|female|unknown, age: child|young|adult|mature|unknown, prominence: main|secondary|minor, description, sample_quote}`; parser validates and normalizes; unparseable output → fallback rows from local name cues flagged low-confidence.
- **Storage**: `studio_cast(project_id, name, aliases JSON, gender, age, prominence, description, sample_quote, confidence, source, updated_at)` + `studio_cast_meta(project_id, sample_hash, provider, model, extracted_at)`.
- **API**: `POST /api/studio/projects/{id}/cast/extract` (provider/model optional), `GET/PUT /api/studio/projects/{id}/cast` (list/edit rows), stale flag in GET.
- **Integration**: direction input gains `input.cast` (array of `{name, aliases, gender, age, prominence}`); `map_cast` precedence: request pin > cast table gender/age > local inference; attribution prompt includes the cast list (implemented in the follow-up change).
- **UI**: Studio Cast tab — table editor (name, aliases, gender, age, prominence), extract/re-extract button with provider picker, stale badge, confidence indicators.
- **Evidence**: run extraction on a real book sample (owner's book), commit anonymized result JSON under `results/cast-extraction/` produced by the repo script.

## Risks / Trade-offs

- LLM-hallucinated characters — mitigated by confidence flags, admin review, and the edit-wins rule; extraction is advisory until confirmed.
- Cost: 1–3 calls per book — negligible; sampling cap bounds it.
- Privacy: explicit opt-in + documentation; local fallback keeps air-gapped operation possible.
- Alias merges can be wrong — admin edit + re-extraction conflict flags.
