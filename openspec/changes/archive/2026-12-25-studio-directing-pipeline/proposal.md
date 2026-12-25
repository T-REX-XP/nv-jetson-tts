# Proposal: Audiobook Studio becomes a gated 7-step directing pipeline

## Why

User decision 2026-12-24: the audiobook creation pipeline must be redone as
**steps for directing the book** — extract characters/cast, map voices, etc.
Today the Studio exposes everything as free-form tabs (Script & clips /
Character voices / Sound design / Export) with no guided order, no per-step
status, and render buttons everywhere. All backend capabilities already exist
(cast extraction, voice catalog + lab, attribution/direction, review queue,
sound design, render/export); what is missing is the guided, gated pipeline
that sequences them.

## What changes

- **Stepper replaces the tab bar** in the Audiobook Studio (user-confirmed).
  Seven steps, one visible at a time, Back/Next navigation, per-step status
  (done / current / blocked + hint), checkmarks on completed steps.
- **The seven steps** (bodies reuse the existing tab screens):
  1. Book & chapters (import, chapter split, titles; hosts the clip list and
     the prosody toolbar from liltts-prosody-controls)
  2. Extract cast (rules baseline or Mistral cloud; review/edit character table)
  3. Map voices (engine + voice + speed per character; Voice lab auditioning)
  4. Direct (line attribution, emotion/style, direction method)
  5. Review (listen to samples, approve direction)
  6. Sound design (ambient/effects; optional step)
  7. Render & export (batch render with progress, export)
- **Gating** (user-confirmed): Next is disabled until the step's output exists,
  with a hint what is missing; completed steps show a checkmark and stay
  revisitable. Gate inputs: chapters present → cast non-empty → every character
  mapped → direction run → direction approved → (sound design optional) → render.
- **Render only in step 7** (user-confirmed): the Render chapter / render
  buttons move out of the clip list into the final step.
- **Server-computed step status**: new `GET /api/studio/projects/{id}/pipeline`
  returns per-step status + hint computed from DB state (chapters, cast table,
  voice mapping completeness, direction state, review queue), so gating logic
  lives in one testable place instead of scattered client heuristics.
- No schema changes; existing projects keep working (status derived from
existing data).

## Capabilities

- `studio-playback`: added requirement (gated directing pipeline).

## Impact

bot/src/studio.rs (pipeline endpoint + tests), bot/web/{studio.js, studio.html,
studio.css} (stepper shell + gating + render relocation). Jetson bot rebuild +
live verify. No Python, no node/agent, no schema changes.
