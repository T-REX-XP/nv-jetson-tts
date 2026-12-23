# Proposal: cluster platform visibility, engine ignore list, gender badges

## Why

The cluster UI shows three "Ready" nodes but hides what each can actually do.
PocketCloud-148 (RK3568) and Orange Pi CM5 (RK3588S) have similar SoCs, yet
offer different engines — the PocketCloud does not expose its NPU (no
`/dev/rknpu` in its firmware), and RKNN models compiled for RK3588 cannot run
there. Engine availability is already computed correctly per node (each agent
probe-loads every engine at startup and advertises only what works), but the
UI shows none of it, so missing models look like a bug. Additionally the
admin has no way to hide engines they never want offered, and voice dropdowns
do not show gender even though the catalog knows it.

## What changes

1. **Platform metadata per node**: the cluster agent reports
   `platform: {arch, soc, accelerator}` where `accelerator` is `npu` (RKNN
   device present), `gpu` (CUDA present), or `cpu`; soc from
   `/proc/device-tree/compatible` or `/sys/devices/soc0`. The bot stores it
   with the node health and the cluster panel shows a badge per node
   (`arm64 · NPU`, `arm64 · GPU`, `arm64 · CPU`).
2. **Per-node engine visibility**: Manage nodes shows each node's advertised
   engines as chips; a short "why models differ" note (probe-based
   availability) is documented in `docs/architecture.md` and linked from the
   panel. This is the validation answer: engines are absent when their model
   files are missing on that node or the accelerator cannot run them — not a
   sync bug.
3. **Admin engine ignore list**: a settings-backed list
   (`engine_ignorelist`, JSON array of engine ids) editable in the admin UI
   (new small "Engines" card in the Casting tab: checkbox per known engine).
   Ignored engines are excluded from user-facing dropdowns (per-speaker cast
   editor, narrator pin, casting catalog filter) via the studio endpoints —
   internal routing/fallback logic is untouched, so hidden engines keep
   working for existing jobs and the director may still assign them unless
   also excluded there (documented choice: casting candidates DO respect the
   ignore list; render routing unchanged).
4. **Gender badges in voice dropdowns**: male = blue dot, female = pink dot
   (from the catalog `gender` field) in the narrator pin, per-speaker cast
   editor, and casting catalog table rows; unknown = neutral dot.
5. **System report per node** (user request): the nodes UI shows a compact
   system report per node — software version (agent/bot build), CPU arch and
   SoC, disk free/total, memory used/total, uptime — from the health payload
   (`platform` from this change; version/uptime/memory mostly already
   reported; the agent gains a version field = git sha or package version).
6. **Engines union guarantee** (user request): the studio-facing engine list
   SHALL be the union of every ONLINE node's advertised engines plus the
   coordinator's own, refreshed from health without a restart; engines
   advertised by nodes but missing from the bot's static registry still
   appear (metadata from the registry when available, engine id + node names
   otherwise), so a node offering a new model is selectable without a bot
   update.

## Non-Goals

- No change to engine routing, health checks, or model distribution.
- No per-node engine enable/disable (the ignore list is global and
  admin-only; per-node control is a follow-up if needed).
- No new engine onboarding.

## Risks

- Ignored engines silently disappearing from dropdowns may confuse an admin
  who forgot the list — mitigated by showing the ignore list state in the
  same card and a count badge where engines are filtered.
- NPU detection on unknown vendors must fail soft (`cpu`) — never crash the
  agent.
