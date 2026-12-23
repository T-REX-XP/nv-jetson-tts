# Deployment

Two ways to run the service: the **native systemd service** on the Jetson
(recommended for the coordinator) and the **Docker Compose cluster** for
additional RK3588 workers.

## Native service on the Jetson Nano

The repository root is the research workspace; models, the native binary and
the Python environment live under it.

```bash
cd ~/nv-jetson-tts          # this repository
.venv/bin/python src/prepare/prepare.py liltts piper holos-int8
ORT=.cache/ort111gpu/onnxruntime-linux-aarch64-gpu-1.11.0
g++ -std=c++14 -O2 -I"$ORT/include" src/native/native_probe.cpp -L"$ORT/lib" -lonnxruntime -o .cache/native_probe
cd bot
cargo build --release --locked -j2
bash install-service.sh     # creates the user systemd unit + ~/.config/jetson-tts-bot.env (0600)
../.venv/bin/python set-token.py   # enter the BotFather token once, without echoing it
```

- Admin console: `http://<jetson-ip>:8098/`, user `admin`, generated
  `TTS_ADMIN_PASSWORD`. Put it behind HTTPS/VPN if reachable beyond the LAN.
- `systemctl --user status|restart jetson-tts-bot`, logs via
  `journalctl --user -u jetson-tts-bot -f`; user lingering is enabled.
- Verification: `../.venv/bin/python smoke_test.py --research .. --binary target/release/jetson-tts-bot --output smoke-results`
  (mock Telegram server, real GPU/CPU voices; no external token needed).

## Legacy CM5 worker (systemd on the Orange Pi)

> Legacy fallback. New deployments should use the Compose `worker` profile
> below; the systemd path remains for existing installs.

```bash
# on the CM5, with the repo copied to /opt/jetson-tts-worker
bash scripts/install-cm5-service.sh    # TTS_CM5_COORDINATOR + TTS_CM5_TOKEN required
bash scripts/prepare-cm5-voices.sh      # Supertonic 3 + GrainSpeech
bash scripts/prepare-cm5-holos.sh     # Holos RKNN acoustic split
```

Coordinator side: set `TTS_CM5_URL=http://<cm5-ip>:8099` and
`TTS_CM5_TOKEN=<shared secret ≥ 32 chars>` in the protected coordinator
environment. Keep the env file out of Git.

### Migrating a systemd CM5 worker to Compose

1. Prepare a node home (e.g. `/opt/jetson-tts-worker/node`) with `models/`,
   `identity/` and `shared/`; copy the existing model bundles into
   `node/models/`. **Gotcha:** relative symlinks inside `models/` (for example
   `supertonic3 -> ../quality-lab/supertonic`) break when the tree is copied
   one level deeper — replace them with real directories
   (`cp -al <target> node/models/<name>`, hardlinks cost no extra space).
2. Create `compose.local.yaml` next to the compose files for host-specific
   mounts, e.g. the model cache Holos reads (`<repo>/.cache` → `/app/.cache:ro`).
3. On the coordinator, create an enrollment ticket (Compute nodes → Add node)
   and put it in `node.env` as `TTS_JOIN_TOKEN` together with
   `TTS_COORDINATOR_URL`, `TTS_NODE_HOME` and the port settings
   (see `deploy/node.env.example`).
4. **Remove `TTS_CM5_URL`/`TTS_CM5_TOKEN` from the coordinator environment and
   restart it first** — the enrollment endpoint rejects a node whose address
   matches the legacy `TTS_CM5_URL` (HTTP 409), so the Compose worker cannot
   enroll while the legacy mapping exists.
5. Stop and disable the legacy unit (`systemctl disable --now jetson-tts-cm5`),
   then `docker compose --env-file node.env -f compose.yaml -f compose.rk3588.yaml
   -f compose.local.yaml --profile worker up -d --build`.
6. Verify on the coordinator's Compute nodes page: the node appears once,
   online, with its engines. Delete `TTS_JOIN_TOKEN` from `node.env` after
   enrollment (the ticket is single-use); the node re-enrolls with its
   persisted identity afterwards.

## Home Assistant integration

Keep one loaded TTS process on the Jetson and connect it to Home Assistant
over the local [Wyoming protocol](https://www.home-assistant.io/integrations/wyoming/)
(Piper has an upstream [wyoming-piper](https://github.com/OHF-Voice/wyoming-piper)
server; liltts can be wrapped the same way to yield one sentence of PCM at a
time). Cache frequent fixed announcements and let the worker prioritize
automation speech.

## Docker Compose cluster

Full guide: [deploy/README.md](../deploy/README.md). In short:

```bash
# coordinator host (can be the existing native service)
docker compose --env-file master.env -f compose.yaml --profile master up -d --build

# on each new RK3588 worker: save the invitation from Compute nodes → Add node as node.env
chmod 600 node.env
docker compose --env-file node.env -f compose.yaml -f compose.rk3588.yaml \
  --profile worker --profile exporter up -d --build

# monitoring on the coordinator
docker compose --profile monitoring --profile exporter up -d
```

Roles: coordinator, speech worker, transcoder, storage, host exporter.
Enrollment is a one-time, 15-minute invitation with HMAC challenge over UDP
8100 discovery (or `TTS_COORDINATOR_URL`). See
[deploy/README.md](../deploy/README.md) for the shared NFS/SMB artifact
volume, `TTS_ARTIFACTS_DIR`, Prometheus `/metrics` and per-node pause controls.

## Container images

- `deploy/coordinator.Dockerfile` — Rust bot + `bot/tts_worker.py`,
  `TTS_LOCAL_WORKER=0`, `TTS_RESEARCH_DIR=/app`.
- `deploy/worker.Dockerfile` — two stages: a minimal `cluster_agent.py`
  agent, and the `rk3588` stage adding `src/cluster/cm5_worker.py` with
  `src/engines/`, `src/books/`, the pinned Python runtime from
  `requirements/worker.txt` (ONNX Runtime 1.22.1, RKNN Lite2 2.5.0, the
  `ipa-uk` phonemizer Holos needs), `libutf8proc3`/`libgomp1` for the native
  GrainSpeech binary, and the pinned Rockchip runtime (`librknnrt.so`
  sha256-verified). The base is `python:3.12-slim-trixie` because the
  host-built `grain_stream` binary requires GLIBC 2.38+. ffmpeg comes from a
  sha256-pinned static LGPL arm64 build (BtbN) — the apt package would drag
  a ~430 MB shared-library chain; piper-tts is currently excluded (Piper
  engines skip until re-added). Built by GitHub Actions
  (`.github/workflows/docker-publish.yml`) to GHCR with BuildKit cache
  mounts and `pip --no-compile`; devices pull the image or load the
  exported `worker-arm64.tar.gz` artifact.
