---
name: deploy-rk3588-worker
description: Load when installing or updating the Orange Pi CM5 worker on RK3588 hardware. Primary path is the Docker Compose worker profile (compose.yaml + compose.rk3588.yaml + deploy/worker.Dockerfile); the legacy systemd service (scripts/install-cm5-service.sh, TTS_CM5_* env) is a fallback for existing installs. Covers Piper RKNN voices, Supertonic/GrainSpeech/Holos bundles and enrollment.
---

# Deploy the RK3588 (Orange Pi CM5) worker

Docs: [docs/deployment.md](../../../docs/deployment.md) (Compose cluster +
systemd→Compose migration), [docs/model-preparation.md](../../../docs/model-preparation.md)
(model prep), [docs/configuration.md](../../../docs/configuration.md) (env vars),
[deploy/README.md](../../../deploy/README.md) (compose reference).

## Compose install (primary)

```bash
# repo on the CM5, models prepared (see docs/model-preparation.md)
# 1. enrollment ticket from the coordinator (Compute nodes → Add node)
chmod 600 node.env   # TTS_JOIN_TOKEN, TTS_COORDINATOR_URL, TTS_NODE_HOME, ports
# 2. host-specific mounts (model cache, extra model dirs) in compose.local.yaml
docker compose --env-file node.env -f compose.yaml -f compose.rk3588.yaml \
  -f compose.local.yaml --profile worker up -d --build
```

- The `rk3588` image stage installs `requirements/worker.txt` (numpy,
  onnxruntime 1.22.1, piper-tts 1.9.2, rknn-toolkit-lite2 2.5.0, soundfile,
  psutil, ipa-uk) plus `libgomp1`/`libsndfile1`/`libutf8proc3` and the
  sha256-pinned `librknnrt.so`; base `python:3.12-slim-trixie` (the host
  `grain_stream` binary needs GLIBC 2.38+).
- Node state (identity, models) lives in `TTS_NODE_HOME` (mounted at
  `/var/lib/tts-node`); delete `TTS_JOIN_TOKEN` from `node.env` after the
  first successful enrollment.
- Migrating from the systemd service: follow the step-by-step in
  docs/deployment.md — remove the coordinator's `TTS_CM5_URL`/`TTS_CM5_TOKEN`
  **before** enrolling (the register endpoint rejects the legacy address),
  and replace relative symlinks inside `models/` with real directories
  (`cp -al`) when copying the tree into the node home.

## Legacy systemd install (fallback)

```bash
bash scripts/install-cm5-service.sh   # needs TTS_CM5_COORDINATOR + TTS_CM5_TOKEN (>=32 chars)
bash scripts/prepare-cm5-voices.sh    # Supertonic 3 + GrainSpeech bundles
bash scripts/prepare-cm5-holos.sh     # Holos RKNN acoustic split
systemctl restart jetson-tts-cm5      # restart when the queue is idle
```

The service writes `/etc/jetson-tts-cm5.env` (mode 600) — never commit it.
Coordinator side: `TTS_CM5_URL=http://<cm5>:8099` + same `TTS_CM5_TOKEN`.

## Verify

- Coordinator Compute nodes page (or `GET /api/state` → `nodes`) shows the
  CM5 online with its engines: piper-rknn-lada/medium, supertonic-rknn-v3,
  supertonic-cm5-v3, grainspeech-cm5-native, holos-rknn-acoustic.
- Node logs: `docker compose … logs node` — "Skipping unavailable model …"
  lines name the exact reason an engine did not load.
- `python src/benchmarks/rk_piper_benchmark.py …` for physical NPU vs CPU parity.
- Keep the worker on the trusted LAN; it only accepts the coordinator IP +
  bearer token.

## Gotchas

- FP16 Supertonic RKNN estimator outputs noise — the worker uses the CPU FP32
  estimator with NPU duration/text-encoder/vocoder (see results/quality-ukrainian).
- GrainSpeech builds `native/grain_stream.cpp` against the pinned talktome checkout.
- Holos needs the research `.cache` (liltts + holos_onnx sources, holos-int8
  bundle) mounted into the container at `/app/.cache` — see compose.local.yaml.
