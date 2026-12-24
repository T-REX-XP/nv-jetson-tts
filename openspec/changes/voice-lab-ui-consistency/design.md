# Design: voice-lab-ui-consistency

## Context

- Node cards render in `bot/web/app.js` (`renderNode`): live metric tiles
  (load, temperature, memory, active jobs, storage for storage nodes) plus a
  `node-system-report` details block (Version, Platform, Disk, Memory,
  Uptime).
- `/api/state` engines come from `cluster::engines(app)` = configured engines
  (registry minus `remote_engine()` minus validation failures) + per-node
  advertised ids. The Engines & limits page (`engines.html` + `renderEngines`
  in app.js) lists exactly that — hence the gaps.
- Node versions: coordinator `model::VERSION` (`CARGO_PKG_VERSION` = 0.1.0);
  agents `node_version()` = `TTS_NODE_VERSION` env → `VERSION` file → `""`;
  the deployed nodes have a manually stamped `TTS_NODE_VERSION=a86ddf9` in
  `node.env`.
- Job pipeline: `POST /api/jobs` (`Submission {text, prefs}`) → `GET
  /api/jobs/{id}` → `GET /api/jobs/{id}/audio`. Prefs carry `engine`; routing
  picks an eligible node. Admin auth (`X-TTS-Admin: 1`) already gates the
  admin pages.

## Decision

### 1. Node card dedupe (app.js)

- System report rows become: Version, Platform (only when `platform.soc` is
  non-empty; value = `soc` — arch/accelerator already show in the header
  chip), Uptime. Memory and Disk rows are removed (their tiles are live and
  strictly more current).
- The platform chip keeps `arch · accelerator`.

### 2. Voice lab = the existing sandbox page, extended with device selection

The admin sidebar already had a "Voice lab" entry: the sandbox page
("Audition voices and compare synthesis performance on both devices") with
two A/B cards that each submit a job and poll it — exactly the A/B lab the
user asked about, minus device selection. An earlier draft of this change
added a second page (`/lab`); it was removed in favour of extending the
existing one (one lab, no duplication):

- Each card gains a **Device** select ("Any device" + every tts node with
  engines) above the **Model** select (Engine relabelled to Model). Picking a
  device filters that card's models to the node's advertised engines; "Any
  device" keeps the auto-routing behaviour.
- Defaults pin the two sides to two devices with two different models out of
  the box (A: first node hosting `liltts-gpu`; B: the node hosting
  `supertonic-rknn-v3`, falling back to `piper-rknn-medium`/`liltts-cpu`),
  so A vs B compares two devices with two different models immediately.
- Render/cancel/poll/audio/timing flows are the sandbox's existing per-card
  job flow, unchanged (format select shared, streaming mode included). When a
  pinned device's model list becomes empty (node offline), that side's render
  button disables.
- No backend changes — jobs route by engine, and engines are device-exclusive
  in this cluster, so choosing the model pins the device; "Any device" keeps
  auto-routing. If a future change needs same-model-two-device pinning, it
  adds a node preference to job prefs.

### 3. Version scheme (`YYYY.MM.DD.<build>`)

- Derivation (documented, identical everywhere for a commit):
  `TTS_BUILD_VERSION = $(git log -1 --format=%cd --date=format:%Y.%m.%d
  --date=local-exact-utc) . $(git rev-list --count HEAD)` — i.e.
  `git log -1 --format=%cd --date=format:%Y.%m.%d` (UTC via
  `--date=format-local:%Y.%m.%d` with `TZ=UTC`) + `.` + `git rev-list --count
  HEAD`. Example for the change's commit: `2026.12.24.<count>`.
- **Bot binary** (`bot/src/model.rs`): `pub const VERSION: &str =
  match option_env!("TTS_BUILD_VERSION") { Some(v) => v, None =>
  env!("CARGO_PKG_VERSION") };` — build scripts export the env.
- **Worker image** (`deploy/worker.Dockerfile` + `docker-publish.yml`):
  `ARG TTS_BUILD_VERSION` → `ENV TTS_BUILD_VERSION=...` (agent env), workflow
  computes it in a pre-step (`fetch-depth: 0` checkout already present —
  verify; add if missing) and passes `build-args`.
- **Jetson deploy**: the deploy runbook (deploy/README.md coordinator section)
  exports `TTS_BUILD_VERSION` before `cargo build`.
- **Agent** (`cluster_agent.py::node_version`): lookup chain becomes
  `TTS_NODE_VERSION` → `TTS_BUILD_VERSION` → `VERSION` file → `""`. The
  compose `node` service already passes `TTS_NODE_VERSION: ${TTS_NODE_VERSION:-}`;
  add `TTS_BUILD_VERSION: ${TTS_BUILD_VERSION:-}` next to it — the image ENV
  fills it when compose doesn't override.
- **Manual stamping goes away**: the `node.env` stamps added during the last
  deployment are removed on CM5/148 during this change's deployment (compose
  no longer needs them; the image carries the version). `TTS_NODE_VERSION`
  stays supported as an explicit override.
- Same commit ⇒ same version on coordinator + all nodes; the nodes page makes
  drift visible (that's the point).

### 4. Button alignment

- Root cause: mixed control types in one flex row (`button` vs `select`) with
  different intrinsic heights, and `.row-actions` rows relying on default
  stretch/center inconsistently.
- Fix in `style.css`: give `.row-actions` and the direction-controls row
  `align-items: stretch` with a shared `--control-height` (or set explicit
  equal `height` on `select`/`button` inside those rows). One CSS-level fix;
  no HTML restructuring.

### 5. Engines & limits completeness (cluster.rs + web.rs + app.js)

- `cluster::engines(app)` becomes the **full catalog**: start from ALL
  registry engines (`model::ENGINES`, ignoring `remote_engine()` and
  validation) + node-advertised unknown ids (union as today), dedup by id,
  each `EngineView` gains `available_on: Vec<String>` (node names whose live
  health or stored engines list the id; configured-and-valid local engines
  count the coordinator as "coordinator").
- `/api/state` engines payload switches to the catalog (unchanged field name
  and EngineView shape + additive `available_on`), so the Engines & limits
  page lists everything implemented; each row gains an "Available on" cell
  (node names or "not deployed"). Studio dropdowns keep
  `engines_for_ui()`/dispatchable semantics — **no routing change**.
- Telegram engine menu stays registered-filtered (unchanged).

## Risks / trade-offs

- The lab enqueues real jobs — queue litter is mitigated by best-effort
  cancel-on-rerender and the bounded text length; lab jobs are visible in the
  normal Jobs page (a feature, not a bug).
- `rev-list --count` requires full history: CI checkout must set
  `fetch-depth: 0` in docker-publish.yml (verify; the workflow may already be
  shallow — if so, set fetch-depth for that job).
- Removing the manual `node.env` version stamps must happen in the same
  deployment as the new image, or nodes briefly show "—".

## Migration plan

1. Backend + web changes land; CI builds the new image with the baked version.
2. Deploy: Jetson (bot rebuilt with `TTS_BUILD_VERSION` exported), CM5 + 148
   (new image, compose re-synced, `TTS_NODE_VERSION` stamps removed from
   node.env).
3. Verify: `/api/state` shows one identical version string on all three
   nodes; Engines & limits lists all 14 registered engines (+ any node extras)
   with availability; node cards show no duplicated memory/disk; lab renders
   A/B on two devices.

## Open questions

None — the A/B lab semantic was confirmed by the user (TTS device→model
compare; not attribution compare).
