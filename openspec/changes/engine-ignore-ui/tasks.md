# Tasks

- [x] 1.1 `bot/web/engines.html`: Actions column on the catalog table; "Ignored engines" panel section (hidden when empty) with Engine / Available on / Actions (Restore).
- [x] 1.2 `bot/web/app.js`: fetch `/api/studio/engines/config` on the engines page; split the catalog into visible vs ignored; Ignore button per visible row; Restore button per ignored row; PUT helper (X-TTS-Admin, method PUT) with a busy guard; errors to `#notice`; redraw key includes the ignore list.
- [x] 1.3 Battery: node --check app.js; full python/rust battery untouched files unaffected; doc links.
- [ ] 1.4 Deploy: Jetson bot rebuild; seed the ignore list with `mova-tts` via the API; verify GET config + the page; archive.
