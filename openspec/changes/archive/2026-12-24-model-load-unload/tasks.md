# Tasks

## 1. Node side (python + host)

- [x] 1.1 `src/cluster/mova_control.py`: token-authed helper on 127.0.0.1:8301 — `GET /status`, `POST /load`, `POST /unload` (systemctl start/stop/is-active of mova-sidecar); token from `MOVA_CONTROL_TOKEN` (>=32 chars).
- [x] 1.2 `src/cluster/cluster_agent.py`: `TTS_MOVA_CONTROL_URL`/`TTS_MOVA_CONTROL_TOKEN` envs; node API routes `POST /model/{engine}/load|unload` (node bearer auth) forwarding only engine ids the helper accepts; health payload gains `managed_engines` when the helper is configured; fail-soft without it.
- [x] 1.3 Tests: helper (status/load/unload with a fake systemctl) + agent routes (auth, unknown engine 404, forwarding) + health flag.

## 2. Coordinator + UI

- [x] 2.1 `bot/src/cluster.rs`: `managed_engines` parsed from health; `EngineView.managed_on`; catalog union picks it up.
- [x] 2.2 `bot/src/web.rs`: admin proxy routes `POST /api/studio/nodes/{node}/engines/{engine}/load|unload` → node API with the node's stored credential; 404 on unknown node/engine; errors surfaced.
- [x] 2.3 UI: engines page Actions column renders Load/Unload per managed node (loaded = the node advertises the engine); buttons disabled while a call is in flight; **fix the ignore/restore lock** (re-render after busy reset).
- [x] 2.4 Tests: catalog managed_on union; proxy happy path + node offline; rustfmt/clippy.

## 3. Deploy + verify + archive

- [x] 3.1 Battery: cargo fmt/clippy/test, python unittest + ruff + compileall, node --check, doc links.
- [x] 3.2 CI image → CM5 + 148 (agent change); Jetson bot rebuild; install mova-control unit on the CM5.
- [x] 3.3 Verified live: unload freed 6.2->2.3 GB RAM and removed mova from advertisement; load restored it (6.1 GB) and available_on+managed_on both show orange-pi-cm5; dropdown fix verified (selectable_engines excludes ignored). unload mova-tts from the UI path (RAM freed, engine leaves the offer list, no locked buttons), load it back, render one clip with mova-tts; archive.
