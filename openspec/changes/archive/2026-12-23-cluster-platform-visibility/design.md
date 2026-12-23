# Design

## Context

- Node health already flows agent → bot (`cluster.rs` stores per-node health
  JSON; `target_engines` reads advertised engines). The agent's `telemetry()`
  already reads `/sys/kernel/debug/rknpu/load` (empty on nodes without the
  NPU driver) and system stats.
- Engines are registered in `bot/src/model.rs` (`ENGINES`); the studio engine
  list is `cluster::engines()` = configured engines ∪ advertised node
  engines, filtered by the registry.
- Settings storage (single key/value) already exists (`direction_default`
  uses it); the Casting tab already lists the catalog and engines.

## Decisions

- **Detection (agent, Python)**: extend `telemetry()` with a `platform`
  object: `arch` = `platform.machine()`; `soc` parsed from
  `/proc/device-tree/compatible` (last compatible entry, e.g.
  `rockchip,rk3588s`) falling back to `/sys/devices/soc0/{machine,family}`;
  `accelerator` = `npu` when `/dev/rknpu` exists (RK NN runtime device),
  `gpu` when CUDA is available (`nvidia-smi` on PATH or `/dev/nvhost-*`
  present), else `cpu`. Pure reads, no subprocess storms; failures default
  to `cpu`/unknown — the agent must never fail startup on this.
- **Transport**: the platform object rides inside the existing health payload
  (`value.update(...)` in `cluster_agent.py` health handler); the bot stores
  the latest platform per node alongside health and exposes it in the
  cluster status the UI reads. The local (coordinator) node reports its own
  platform the same way (computed in Rust or by shelling the same logic —
  simplest: the bot computes its own platform with the same rules in Rust).
- **UI badges**: cluster panel node cards get a platform badge chip
  (`arm64 · NPU` / `arm64 · GPU` / `arm64 · CPU` + soc name in the tooltip /
  small text). Manage nodes shows per-node engine chips (from the health
  payload's engines list, already transported).
- **Ignore list**: settings key `engine_ignorelist` (JSON array). New
  endpoints: `GET /api/studio/engines/config` → `{engines: [{id, name,
  ignored}], ignorelist: [...]}` and `PUT /api/studio/engines/config` with
  `{ignorelist: [ids]}` (validate ids against the ENGINES registry; unknown
  id → 400). The studio-facing engine lists (voices endpoint engines,
  casting engines, cast editor options) filter ignored ids out; cluster
  routing (`default_prefs`, dispatch) unchanged; the casting candidate
  filter respects the list (casting works from the same `engines()` list —
  filter applied at the single choke point `cluster::engines()` would change
  routing too, so instead filter at the two UI-facing call sites and pass
  unfiltered list to casting? NO — decision: casting candidates SHOULD
  respect the ignore list (the admin does not want those voices offered at
  all); routing fallback keeps the full list. Implement: `engines()`
  unchanged; new `engines_for_ui()` = engines() minus ignored, used by the
  voices endpoint + casting GET + cast editor population).
- **Gender badges**: pure UI — the catalog payload already carries `gender`;
  add a colored dot span (existing badge classes + two new accent classes in
  the stylesheet if needed — CSP-safe, in the CSS the app already ships)
  keyed male=#3b82f6-ish blue, female=#ec4899-ish pink, unknown=gray.
- **System report**: the agent's health payload gains `version` (git sha of
  the running code, read from a version file baked at image build or
  `identity`), joining the existing uptime/memory/storage/telemetry fields;
  the nodes UI renders a compact report block per node (version, arch · SoC,
  disk, memory, uptime). The bot reports its own version in the cluster
  status.
- **Engines union**: `cluster::engines()` already unions configured +
  advertised engines but FILTERS by the static ENGINES registry — advertised
  ids without a registry entry are dropped today. Change: keep a registry
  lookup for metadata but pass through unregistered advertised ids with
  synthesized metadata (name = id, empty voices/styles); the studio engine
  dropdowns then list them (voice selection falls back to the catalog when
  it has entries, else the engine is listed but not voice-selectable, with a
  hint). Health refresh already updates the list live (monitor loop) — no
  restart needed; covered by a test that a fake node advertising an unknown
  engine widens the studio list.

## Risks / Trade-offs

- Two engine lists (routing vs UI) can drift — mitigated by deriving both
  from `engines()` with one filter function and testing the filter.
- The ignore list is global; per-node control deliberately out of scope.
