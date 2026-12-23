# Proposal

## Why

Attribution today has no book-level view of characters: the LLM sees batches of 3 dialogue groups with a 450-char prior and no cast list, so character identity drifts across chapters and gender inference relies on local cues only. A book-level cast pass gives stable identities plus metadata (gender, age, aliases, prominence) that both voice mapping and attribution can consume — the foundation the owner asked for ("indexing the voices and their metadata… determine characters sex, and map automatically").

## What Changes

- **Cast extraction**: 1–3 calls to the configured direction provider (Mistral cloud recommended; rules/lexicon fallback offline) over sampled chapters produce a cast table: canonical name, aliases, gender, age, species/type, prominence, short description, sample quote.
- **Cast table storage**: per-book DB table, admin-editable in the Studio; manual edits win over extraction.
- **Integration**: voice mapping consumes cast gender/age when present (precedence: manual pin > cast table > local inference); attribution receives the cast list as context (consumed fully by `attribution-cast-context`).
- **Re-extract action** per book; extraction is **opt-in per book** — no book text leaves the LAN unless the admin explicitly chooses a cloud provider.

## Capabilities

### New Capabilities

- `book-cast`: book-level character cast extraction, storage, editing, and consumption by mapping/attribution.

### Modified Capabilities

None yet.

## Impact

- New `src/books/cast_extraction.py` (prompt, sampling, parser, cache); reuse of `cloud_direction.py` providers.
- Bot: `studio_cast` table, extract/Get/Put endpoints, Studio cast-table UI.
- `voice_registry.py`/`book_direction.py`: consume request-scoped cast metadata.
- Privacy documentation; evidence run on a real book sample under `results/`.
