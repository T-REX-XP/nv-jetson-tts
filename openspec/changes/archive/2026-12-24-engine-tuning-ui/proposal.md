# Proposal: admin per-engine tuning UI

## Why

The user asked that admins can tune models/engines from the UI — turn stress
dictionaries, neural stress, the verbalizer etc. on/off. Today every frontend
toggle is an env var read once at worker startup (`TTS_STRESS_NEURAL`,
`TTS_VERBALIZER`, `TTS_STRESS_OVERRIDES`, `TTS_PART_PAUSE_MS`, …): changing one
means SSH + edit + restart, and there is no per-engine visibility of what is
active. The lilTTS quality work made the stress chain correct but left it
env-only.

## What changes

- Coordinator settings key `engine_tuning` (JSON map engine id -> {key: value}),
  managed through the EXISTING `GET/PUT /api/studio/engines/config` (same
  mechanism as `engine_ignorelist` in studio/production.rs); unknown engines or
  keys are rejected with 400 and nothing is stored.
- A static capabilities map (engine id -> supported tuning keys + defaults +
  labels) lives in `bot/src/cluster.rs` and rides in the `/api/state` engines
  payload (`EngineView` gains `tuning`), so the UI renders controls generically.
- Transport: the bot's bridge request (`worker.rs` render) gains an optional
  `"tuning"` object merged from settings for the job's engine; remote dispatch
  (`remote.rs`) forwards it in the node request; `cluster_agent.py` passes it
  through to `cm5_worker.py`. **Prefs and the jobs table are untouched.**
- Workers apply tuning per request with a config-keyed cache:
  `bot/tts_worker.py` builds the lilTTS frontend per distinct tuning
  (`neural_stress`, `dictionary_stress`, `verbalizer`, `part_pause_ms`;
  unset keys preserve today's env-derived behavior); `cm5_worker.py` applies
  the keys its engines support and ignores unknown keys. Diagnostics stay on
  stderr — worker stdout is the JSON protocol channel.
- Engines page: per-row "Tuning" panel with controls per supported key; save
  via PUT; the effective config is shown. Busy-state handling must not regress
  the ignore/restore lock fix (re-render after busy reset).
- Specs: `ukrainian-front-end` + `cluster-visibility` gain requirements.

## Capabilities

- `ukrainian-front-end`: added requirement (runtime-tunable stress chain).
- `cluster-visibility`: added requirement (tuning controls on the engines page).

## Impact

`bot/src/{cluster.rs, worker.rs, remote.rs, studio/production.rs}`,
`src/cluster/{cluster_agent.py, cm5_worker.py}`, `bot/tts_worker.py`,
`bot/web/{app.js, engines.html}`, tests on both sides; Jetson bot rebuild +
bridge restart, CM5 + 148 redeploy.
