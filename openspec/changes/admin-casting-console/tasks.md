# Tasks

## 1. Request-scoped casting config

- [x] 1.1 Teach `plan_book`/`map_cast` to consume `input.casting` (weights, overrides, narrator pin) with precedence request > env > defaults.
- [x] 1.2 Python tests: request config overrides env; invalid request config raises a clear error; legacy inputs without `casting` unchanged.

## 2. Admin API and persistence

- [x] 2.1 Add `studio_casting_config` table and `GET/PUT /api/studio/casting` with validation (weights numeric, pins vs catalog, narrator format).
- [x] 2.2 Inject saved config into direction inputs for both local and worker paths; include live engine list and last-run gender evidence in GET.
- [x] 2.3 Rust tests: validation rejections, persistence across reload, injection into input JSON.

## 3. Studio UI

- [x] 3.1 Casting tab: catalog table (read-only), weight inputs, overrides editor, narrator pin, save with error display.
- [x] 3.2 Gender-evidence list from the last direction run (method/confidence/conflict badges).

## 4. Verify, deploy, archive

- [ ] 4.1 Full check battery (cargo fmt/clippy/test, python unittest, ruff, compileall, doc links).
- [ ] 4.2 Deploy bot (Jetson) and worker image (CI → CM5) together; verify a UI-saved override changes the next direction run without restart.
- [ ] 4.3 Rewrite the casting section of `docs/audiobook-studio.md`; archive this change.
