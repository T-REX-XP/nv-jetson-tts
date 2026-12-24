# Proposal: Ignore/restore engines from the Engines & limits page

## Why

The ignore-list UI exists only as checkboxes in the Studio's Casting tab
("Engines" card) — undiscoverable: the user asked "how do I add an engine to
the ignore list?". They also want mova-tts ignored (registered but not
deployed on any node), and a way to revert ignored engines.

## What changes

- **Engines & limits page** (`engines.html` + `app.js`):
  - each catalog row gains an **Ignore** button;
  - a separate **Ignored engines** section (hidden when empty) lists ignored
    engines with their availability and a **Restore** button;
  - both write through the existing `GET/PUT /api/studio/engines/config`
    (validated ignore list in coordinator settings); the studio Casting card
    keeps working — both views edit the same setting.
- **Seed**: mova-tts is put on the ignore list during deployment (restore is
  one click when the sidecar gets deployed).

No backend changes; the admin UI ships inside the bot binary (Jetson rebuild
only).

## Capabilities

- `cluster-visibility`: ADDED requirement — ignore/restore controls on the
  Engines & limits page.

## Impact

`bot/web/engines.html`, `bot/web/app.js`, deploy/README note; Jetson deploy;
ignore-list seeded with `mova-tts`.
