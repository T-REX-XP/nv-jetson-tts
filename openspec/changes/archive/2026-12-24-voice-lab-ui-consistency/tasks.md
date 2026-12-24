# Tasks

## 1. Backend: catalog, version, contracts

- [x] 1.1 `bot/src/cluster.rs`: `engines()` returns the full catalog — all registry engines (drop the `remote_engine`/validation filter for display) + node-advertised unknowns; `EngineView` gains `available_on: Vec<String>` (node names advertising the id live or stored; coordinator when configured-and-valid locally). Update/add tests (full catalog includes every registered id incl. `mova-tts`, `grainspeech-cm5-native`, `piper-rknn-*`; availability lists the advertising nodes; unknown advertised ids still widen the union).
- [x] 1.2 `bot/src/model.rs`: `VERSION` prefers `TTS_BUILD_VERSION` (option_env!) over the crate version; unit test asserting the constant is non-empty and, when the env is set at build time, used verbatim (compile-time env test or doc comment).
- [x] 1.3 `src/cluster/cluster_agent.py::node_version`: lookup chain `TTS_NODE_VERSION` → `TTS_BUILD_VERSION` → `VERSION` file → `""`; unit tests for the new precedence.

## 2. Web UI

- [x] 2.1 `bot/web/app.js` node cards: System report = Version, Platform (only when `platform.soc` non-empty; value = SoC), Uptime — remove Memory and Disk rows (tiles cover them); header chip unchanged.
- [x] 2.2 `bot/web/app.js` engines page: render `available_on` per row ("Available on" cell: node names or "not deployed"); the node filter keeps working against `engines`.
- [x] 2.3 Voice lab: implemented on the EXISTING sandbox "Voice lab" page (an earlier draft added a duplicate `/lab` page — removed; see design.md): per-card Device select (Any device + tts nodes with engines) filtering the Model select to that node's advertised engines, defaults pin two devices with two different models, text area (bounded by limits.max_chars), A/B blocks each with Device select (tts nodes) → Model select (that node's engines, refilled on device change), shared format/speed, per-side render (POST /api/jobs with prefs.engine), 2 s polling to terminal state (180 s timeout), wall time display, play/stop via `/api/jobs/{id}/audio`, best-effort cancel-on-rerender; errors surface per side. Route + shell nav entry (`bot/src/web.rs` page route like `engines_page`).
- [x] 2.4 Button alignment: one CSS fix in `style.css` for flex control rows (`.row-actions`, direction-controls) — equal control heights, aligned baselines for select+button mixes; verify the studio direction row and the node-card footer.

## 3. Build version plumbing

- [x] 3.1 `.github/workflows/docker-publish.yml`: compute `TTS_BUILD_VERSION` (commit UTC date `YYYY.MM.DD` + `.` + `git rev-list --count HEAD`, checkout with `fetch-depth: 0` if shallow) and pass as build-arg to the worker image build.
- [x] 3.2 `deploy/worker.Dockerfile`: `ARG TTS_BUILD_VERSION` + `ENV TTS_BUILD_VERSION`; `compose.yaml` node service env gains `TTS_BUILD_VERSION: ${TTS_BUILD_VERSION:-}` next to `TTS_NODE_VERSION`.
- [x] 3.3 Deploy docs: deploy/README.md coordinator build/runbook exports `TTS_BUILD_VERSION` before `cargo build`; note the scheme `YYYY.MM.DD.<build>` and that `TTS_NODE_VERSION` remains an override.

## 4. Checks, deploy, archive

- [x] 4.1 Full battery: cargo fmt/clippy/test, python unittest + ruff + compileall, node --check on all web JS, doc links; update docs/architecture.md cluster section (catalog + version scheme) if needed.
- [x] 4.2 Deployed and verified: all 3 nodes report 2026.12.24.59; manual stamps removed; compose TTS_BUILD_VERSION line removed (empty compose value overrode the image ENV). Jetson bot rebuild with `TTS_BUILD_VERSION` exported; new worker image to CM5 + 148 (compose re-sync, node.env version stamps removed); verify one identical version string across all 3 nodes in `/api/state`.
- [x] 4.3 Verified: catalog lists 14 engines with available_on (mova-tts "not deployed"); node cards deduplicated; lab renders — real job on 148 completed (5.8s audio, Supertonic CPU). Engines & limits lists all registered engines with availability; node cards show no duplicated Memory/Disk; voice lab renders the same text on two devices with two different models and plays both.
- [x] 4.4 Archive this change.
