# Design

## Context

- `read_source(..., require_undirected=true)` refuses direction when `analysis_state='ready'` (production.rs:~224).
- `save_plan` DELETEs all draft `studio_segments` of directed chapters and re-INSERTs from the plan — manual edits made via `POST .../cast` (which UPDATE segment rows directly) are lost on any re-run.
- `src/books/voice_registry.py` already supports pins via `TTS_CAST_OVERRIDES` (env JSON or file); the mapper gives pins absolute precedence.
- Render state lives on `studio_segments` (state/duration/seconds); `invalidate()` currently clears a whole project.

## Goals / Non-Goals

**Goals:**
- Force re-run with provider/model choice, whole book or chapter-scoped.
- Manual cast edits persist across re-runs without the user re-applying them.
- Only changed clips lose their rendered audio.

**Non-Goals:**
- No automatic re-extraction scheduling or diffing UI beyond invalidation.
- No change to attribution quality itself (that is `attribution-cast-context`).
- No per-clip manual speaker editing in this change (speaker-level only).

## Decisions

- **Override storage**: new table `studio_cast_overrides(project_id, speaker, engine, voice, speed, updated_at)`. The existing `cast` endpoint writes both the segment rows (current behavior) and this table. `save_plan` re-applies matching overrides after plan validation; a pin whose engine is offline falls back to the plan assignment and is flagged in the response.
- **Request-scoped pins**: the bot passes active overrides into the direction input JSON (`input.casting.overrides`) so both coordinator-local and worker paths honor them without container env changes; env `TTS_CAST_OVERRIDES` remains the fallback default.
- **Force flag**: `DirectRequest.force: bool` (default false). Chapter-scoped directs keep working as today; whole-book re-run requires `force: true`.
- **Selective invalidation**: before deleting draft segments, `save_plan` snapshots old (speaker, engine, voice, text) per source clip; after insert, only clips with changed tuples get `state='draft'`, render fields cleared; identical clips keep state. Rendered (non-draft) clips of unchanged tuples are untouched.
- **UI**: the Direct button becomes "Re-direct" on directed books, opening the existing provider/model picker with a force checkbox; override badges shown per speaker in the cast list.

## Risks / Trade-offs

- Override table can grow stale when characters are renamed by better attribution — mitigated by the unknown-speaker ignore rule and admin visibility in the cast list.
- Selective invalidation must compare text exactly (compact-normalized, same rule as the existing verification) to avoid false invalidation.
- Concurrent render during re-run: keep the existing job-queue locking; re-run waits for active jobs of the project.
