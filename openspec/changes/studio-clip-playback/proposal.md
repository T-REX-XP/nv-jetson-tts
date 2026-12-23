# Proposal: studio clip playback (inline + whole chapter)

## Why

Rendered clips can only be checked by downloading files. The admin needs
one-click auditioning: an inline play button per clip and a play-all control
per chapter, to review casting, emotions and splits without leaving the clip
list.

## What changes

- Per-clip inline play button (▶) on rendered clips (state `completed`):
  plays that clip's audio via the existing `GET /api/studio/segments/{id}/audio`
  endpoint; unrendered clips show a disabled control. The playing clip is
  visually highlighted; clicking ▶ again stops.
- Chapter-level "Play all" control (next to "Render chapter"): sequentially
  plays every rendered clip of the chapter in ordinal order, skipping
  unrendered ones, with the current clip highlighted and a stop control;
  auto-advances to the next clip when one finishes.
- Playback uses fetch-with-auth → object URLs (the audio element cannot send
  the admin auth headers); URLs are revoked on stop/advance to avoid leaks.
- Only one audio stream plays at a time (starting a new one stops the
  previous).

## Non-Goals

- No waveform editing, no seek UI beyond the browser default controls.
- No playback of still-rendering clips (poll state changes instead).

## Risks

- Large chapters: object URLs are created lazily per clip (never
  pre-fetched) — memory stays flat.
