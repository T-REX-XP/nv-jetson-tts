# Proposal: Model load/unload + ignore-button lock fix

## Why

1. **Bug**: after clicking Ignore, the other engines' buttons stay locked
   until the next poll — the busy flag is reset in `finally` without a
   re-render, so the drawn buttons keep `disabled=true` for up to 3.5 s.
2. **Missing capability**: ignoring only hides an engine from dropdowns; the
   user must be able to **load/unload the model on the device** — e.g. free
   the CM5's 4.8 GB by unloading mova-tts when it is not needed, and load it
   back from the UI without SSH.

## What changes

- **Lock fix** (`bot/web/app.js`): re-render after the busy flag resets in
  `ignoreEngine`/`restoreEngine`.
- **Node-side control helper** (`src/cluster/mova_control.py`, new): a tiny
  token-authenticated HTTP service on the node host (127.0.0.1:8301) that
  starts/stops/reports the mova sidecar systemd unit. Installed on the CM5
  during deployment.
- **Agent** (`src/cluster/cluster_agent.py`): when a control helper is
  configured (`TTS_MOVA_CONTROL_URL`/`TTS_MOVA_CONTROL_TOKEN`), the node API
  gains `POST /model/{engine}/load|unload` (node-token auth) proxying to the
  helper, and the health payload reports `"managed_engines": ["mova-tts"]`.
  Fail-soft everywhere: no helper configured → no routes, health unchanged.
- **Coordinator** (`bot/src/cluster.rs`): `EngineView` gains `managed_on`
  (node names reporting the engine in `managed_engines`); admin endpoints
  `POST /api/studio/nodes/{id}/engines/{engine}/load|unload` forward to the
  node with its stored credential.
- **UI** (`engines.html` + `app.js`): engines with `managed_on` render
  per-node Load/Unload buttons in the Actions column (state derived from
  whether the node currently advertises the engine).

## Capabilities

- `voice-lab`/`cluster-visibility`: ADDED requirement — managed engines can be
  loaded/unloaded from the engines page; the ignore flow never locks the
  other controls.

## Impact

New helper + systemd unit on the CM5; agent change ships via the worker image
(CI) to CM5 + 148; coordinator + UI ship in the bot (Jetson rebuild); mova
test-render before/after unload to prove the RAM is really freed.
