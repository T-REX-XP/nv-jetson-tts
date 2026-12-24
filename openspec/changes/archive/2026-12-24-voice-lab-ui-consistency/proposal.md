# Proposal: Voice lab A/B, version consistency, UI fixes

## Why

The user reported six issues after using the deployed cluster:

1. **Duplicated memory info** on node cards — the Memory stat tile and the
   System report show the same numbers; Disk is duplicated the same way on
   storage nodes.
2. **No way to compare two devices with two different models** — the admin UI
   has no TTS A/B comparison: you cannot render the same text on two devices
   (e.g. Supertonic on the CM5 vs lilTTS CUDA on the Jetson) and listen side
   by side.
3. **Inconsistent versions** across nodes — the coordinator reports `0.1.0`
   (crate version) while workers report whatever `TTS_NODE_VERSION` was
   manually stamped into `node.env` (`a86ddf9`). No single source of truth.
4. **Misaligned buttons** — "Compare side by side" sits below the select row
   baseline in the studio direction controls; node-card footer buttons
   (Pause/Remove) render with inconsistent heights.
5. **Engines & limits page is incomplete** — it hides implemented models.

## What changes

- **Node cards**: System report stops repeating live tiles. It keeps Version,
  SoC (Platform — only when the SoC is known, since arch/accelerator already
  live in the header chip), and Uptime. Memory and Disk rows are removed
  (the tiles already show them live).
- **Voice lab (new admin page)**: pick **Device A + model A** and **Device B +
  model B** (device select → that node's advertised TTS engines), enter text
  (bounded by the service limit), render both through the normal job pipeline,
  and play the two results side by side with per-side timing. Devices with
  different models compare naturally; the same model on two devices compares
  devices.
- **Version scheme**: every build reports `YYYY.MM.DD.<build>` where the date
  is the built commit's UTC date and `<build>` is `git rev-list --count HEAD`
  (same number everywhere for the same commit). The string is baked at build
  time (`TTS_BUILD_VERSION`): CI passes it to the worker image, the Jetson
  deploy exports it for the source build, the bot binary prefers it over the
  crate version, and the agent prefers it over manual env stamps. Same commit
  ⇒ identical version on the coordinator and every node, no manual stamping.
- **Button alignment**: one control-height/alignment fix for the direction
  controls row and the node-card footer action buttons.
- **Engines & limits completeness**: `/api/state` engines become the full
  catalog — every registered engine (including all implemented remote/RKNN/CM5
  engines that no node currently advertises) plus anything a node advertises
  beyond the registry — each with an "available on" list. The page shows the
  availability; studio dropdowns and routing stay dispatchable-only.

## Root cause of the missing models (finding)

`Config::engines()` filters the registry with `!remote_engine(id) &&
validate_engine(id).is_ok()`; `remote_engine()` matches every `-rknn-` /
`-cm5-` id and `mova-tts`. Seven of the fourteen registered engines
(`piper-rknn-lada`, `piper-rknn-medium`, `holos-rknn-acoustic`,
`supertonic-rknn-v3`, `supertonic-cm5-v3`, `grainspeech-cm5-native`,
`mova-tts`) are therefore invisible unless a node happens to advertise them in
its current health payload — so implemented models with no live bundle
(mova-tts sidecar off, grainspeech bundle absent) or on an offline node simply
vanish from the page. The fix separates "implemented catalog" (registry, always
listed) from "dispatchable now" (studio dropdowns, unchanged).

## Capabilities

### New capabilities

- `voice-lab`: device→model A/B comparison rendering through the job pipeline.

### Existing capabilities modified

- `cluster-visibility`: node system report deduplicated; engines endpoint
  returns the full catalog with availability; node versions follow one
  build-derived scheme.

## Impact

- **Code**: `bot/src/cluster.rs` (catalog union + availability), `bot/src/web.rs`
  (state payload), `bot/src/model.rs` (build version), `bot/src/studio.rs` (none —
  studio dropdowns untouched), `src/cluster/cluster_agent.py` (version lookup
  chain), `bot/web/*` (nodes page, engines page, new lab page, style fixes),
  `.github/workflows/docker-publish.yml` + `deploy/worker.Dockerfile` (build
  version), deploy docs.
- **Deployment**: bot rebuild on the Jetson, new worker image to CM5 + 148.
- **No routing, queue, or studio-dropdown behavior changes.**
