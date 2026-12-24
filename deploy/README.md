# Distributed TTS deployment

The existing Jetson Nano service can remain the coordinator. Additional Linux devices join it through the Compose worker. The coordinator owns Telegram, the job queue, Studio project metadata and the node registry. Each online speech worker offers one independent synthesis slot. Jobs retain their engine, voice, style and speed, so a worker only receives compatible work.

## Enroll another RK3588

1. On the existing coordinator, open **Compute nodes → Add node**. Name the device, then generate an invitation. Tickets are single-use node tokens: by default ("Auto-detect roles") the new agent claims exactly the roles it can honour — `tts` when model bundles load, `transcode` when FFmpeg exposes encoders, `storage` when the shared directory is readable. Uncheck auto-detection only to pin an exact role list for stricter deployments; an explicit `--roles` argument on the agent overrides detection the same way.
2. On the new RK3588 board, clone or update this repository. Save the invitation configuration shown in the UI as `node.env` at the repository root. Restrict its permissions with `chmod 600 node.env`.
3. Use a 64-bit Linux kernel with a working Rockchip NPU driver. Check that `/dev/dri`, `/dev/dma_heap` and `/proc/device-tree/compatible` exist. The supplied RK3588 Compose overlay maps these devices and the read-only compatibility entry used by RKNNLite.
4. Start the agent and optional host exporter.

```bash
docker compose --env-file node.env \
  -f compose.yaml -f compose.rk3588.yaml \
  --profile worker --profile exporter up -d --build
docker compose --env-file node.env \
  -f compose.yaml -f compose.rk3588.yaml logs -f node
```

The agent discovers the coordinator over UDP port 8100 on the local network using a challenge authenticated by the invitation. If network isolation prevents broadcast discovery, set `TTS_COORDINATOR_URL=http://192.168.1.153:8098` (or the coordinator's address) in `node.env`. The coordinator observes the source address of enrollment and establishes authenticated HTTP streaming on the worker's port 8099. An explicit address also works across routed private networks.

The invitation is usable once and expires in 15 minutes. A persistent per-node identity is stored under `TTS_NODE_HOME/identity/identity.json`. Restarts and address changes authenticate with that identity. Remove the invitation from the environment file after enrollment. To replace a revoked identity, stop the agent, move its old identity directory to a backup, and enroll it with a new invitation.

## Build versions

Every build reports one version string, `YYYY.MM.DD.<build>`: the built
commit's UTC date plus its position in the history (`git rev-list --count
HEAD`), e.g. `2026.12.24.57` for the 57th commit made on 24 December 2026.
The string is baked at build time through `TTS_BUILD_VERSION`, so the same
commit reports the identical version on the coordinator and every node — no
manual stamping, and drift between nodes is visible on the Compute nodes page.

- **Worker images:** `.github/workflows/docker-publish.yml` checks out the
  repository with full history (`fetch-depth: 0`), computes
  `TTS_BUILD_VERSION` and passes it as a build-arg; `deploy/worker.Dockerfile`
  sets it as an environment variable in the agent and rk3588 stages.
- **Native Jetson coordinator:** export `TTS_BUILD_VERSION` before building
  the bot — the binary prefers it over the crate version:

  ```bash
  export TTS_BUILD_VERSION="$(TZ=UTC git log -1 --format=%cd --date=format-local:%Y.%m.%d).$(git rev-list --count HEAD)"
  cd bot && cargo build --release --locked -j2
  ```

- **Compose:** the `node` service forwards `TTS_BUILD_VERSION` from the
  environment file; the image's baked value fills it when unset.

`TTS_NODE_VERSION` remains supported as an explicit per-node override but is
no longer required — leave it unset and the build version applies.

The RK worker image contains Python 3.12, ONNX Runtime 1.22.1, RKNN Toolkit Lite2 2.5.0 and the pinned Rockchip runtime. Its overlay unsets Docker's system-path masking for the explicit compatibility-file mapping and leaves the device directory mounts scoped to the accelerator and memory heaps. On first startup, it downloads the existing verified Supertonic 3 model bundles and Ukrainian stress dictionary. The node stays visible while model files are prepared. A short synthesis validation determines which installed models it advertises. The native NPU sample from this project uses the CPU FP32 vector estimator and RK3588 NPU duration predictor, text encoder and vocoder.

Model files are persistent under `TTS_NODE_HOME/models`. Copy the existing `supertonic3` bundle there to avoid downloading it again, and set `TTS_PREPARE_SUPERTONIC=0`. Additional compatible Piper, GrainSpeech and Holos bundles can be installed using the repository's existing preparation scripts. Missing models are omitted from the worker's capabilities. An alternate host-compatible `librknnrt.so` can be placed in `TTS_NODE_HOME/lib`; its directory takes precedence over the included SDK runtime. For different Rockchip kernels, adjust the device paths in a Compose override to match the real NPU device nodes.

The Compose services use host networking so discovery and callbacks work across hosts. Keep the worker, coordinator, discovery and exporter ports on the trusted private network. The existing coordinator's HTTP API should stay on that network or behind an authenticated TLS/VPN deployment.

## mova-tts sidecar (batch lane, optional)

The `mova` profile adds a second container next to the speech worker: the
[mova-tts](https://huggingface.co/Mikhailo/mova-tts) GGUF engine (Ukrainian
audiobook narration, llama.cpp on the CPU, 24 kHz). It binds `127.0.0.1:8300`
and streams the same NDJSON events the worker sends to the coordinator; the
worker registers the `mova-tts` engine only while the sidecar answers
`/health` with the matching token. Prepare the model volume first (pinned GGUF
plus the gated NeuCodec decoder — see
[model-preparation.md](../docs/model-preparation.md)), then:

```bash
scripts/prepare-cm5-mova.sh          # or MOVA_DECODER=/path/to/model.onnx
docker compose --env-file node.env \
  -f compose.yaml -f compose.mova.yaml \
  --profile worker --profile mova up -d --build
```

Set a `TTS_MOVA_TOKEN` of at least 32 characters in `node.env`; both the
sidecar and the worker receive it through `compose.mova.yaml`. Renders are
slow (measured median RTF 3.37 on the CM5 — see
[results/mova-tts](../results/mova-tts/README.md)), so the engine is a batch
lane voice: one render at a time, no speed control, styles limited to neutral.
Smoke-check the sidecar with `python scripts/smoke-mova-sidecar.py`.

**Memory warning (8 GB CM5):** the resident sidecar needs ~4.8 GB RSS for the
GGUF + decoder; together with the speech worker's RKNN models the board can
OOM (observed once during bring-up when two model loads ran concurrently).
Start the `mova` profile only for batch rendering runs and stop it afterwards
(`docker compose … --profile mova down`), or run it on a board with 16 GB.

## Device roles

| Role | Function |
|---|---|
| Coordinator | Durable job queue, Telegram, web Studio, books, scheduler, node registry and artifact directory |
| Speech worker | Streams PCM for each advertised compatible engine, with one resident inference slot |
| Transcoder | Receives bounded WAV input over authenticated HTTP and returns MP3, Opus or M4B using FFmpeg |
| Storage | Reports capacity of an attached disk or shared filesystem; can export it to the coordinator and other workers |
| Host exporter | Optional Prometheus node-exporter for Linux CPU, filesystem, network and host metrics |

A transcode-only or storage-only node uses the smaller general-purpose image without installing inference models:

```bash
docker compose --env-file node.env --profile worker --profile exporter up -d --build
```

Roles are auto-detected at enrollment: the agent claims `tts` when model bundles are installed, `transcode` when its FFmpeg exposes encoders and `storage` when the shared directory is readable, and the coordinator stores what it detects. Set `TTS_NODE_ROLES=tts,storage` (or `--roles`) to replace detection with an exact list — the invitation must then carry those same roles, or leave auto-detection checked so any detected set is accepted. Nodes with multiple roles can participate in each compatible operation. Encoding is routed to a free enrolled encoder when available, with local FFmpeg as a fallback. The assigned synthesis and encoding device are recorded on the job. Audio codecs use FFmpeg's supported audio encoders; the agent also reports the video hardware encoder names exposed by its FFmpeg installation. The Compute nodes page shows the live capabilities from each node's health payload — a node whose engines degrade keeps its registered roles but stops advertising the engines that fail.

Pausing a node stops new render and transcode assignments and allows ongoing work to finish. Offline nodes retain their registered capabilities; their compatible queued jobs will be picked up when an eligible worker becomes available. The coordinator continues operating when any worker disconnects. Its local SQLite state resides on the coordinator, and only the coordinator claims job IDs.

## PocketCloud node (RK3568, 192.168.1.148)

A PocketCloud box enrolled as a CPU-only worker (RK3568, no NPU exposed —
Supertonic CPU ONNX only). SSH is key-only (`id_ed25519`). **Its data lives on
the NVMe share, not under /mnt/docker**: the vendor's boot used to loop-mount
a 40 GiB image there and wiped it during a 2026-12-24 update (the AGENTS.md of
pocketcloud-unlock warns the vendor deletes data-root loop images). Everything
now lives in `/mnt/disk/udisk/volume1/jetson-tts`:

- `compose.yaml` — a host-specific two-service stack, not the repo topology:
  `app` runs `ghcr.io/t-rex-xp/nv-jetson-tts/worker:latest` via
  `deploy/rk-entrypoint.sh` with host networking (node API on port 8099
  directly), and `status` is a read-only python:3-alpine status page on port
  35107 sharing the app container's network namespace and Docker socket
  (http://192.168.1.148:35107, `/report` for JSON).
- `worker.env` (0600) holds only `TTS_JOIN_TOKEN`; all other settings are
  inline in the compose file (node name `pocketcloud-148`, roles
  `tts,transcode`, coordinator URL).
- `node/` is the durable node state: identity + `models/` (supertonic3, piper
  lada/medium, grainspeech, lilnormalizer-uk copied from the CM5), bind-mounted
  read-only into the status page.

The box has two IPs; its agent registers from whichever it egresses from
(currently .149) and the coordinator polls that address — both serve port
8099. **Re-enrolling after data loss**: clear `node/identity/identity.json`,
mint a fresh ticket (`POST /api/cluster/tickets` with `{"roles":["*"]}`), put
it in `worker.env`, `docker compose up -d --force-recreate` — and if
enrollment keeps failing with a conflict, revoke the orphaned active node
record on the coordinator (a re-registered identity with a deleted identity
file leaves its old record active, which blocks the address).

Updating it: the GHCR package is public, so from the box run
`docker pull ghcr.io/t-rex-xp/nv-jetson-tts/worker:latest` then
`docker compose up -d --force-recreate` in `/mnt/disk/volume1/jetson-tts`.
When the box has no internet access, load a CI artifact tarball instead
(`docker load -i worker-arm64.tar.gz`). Keep the host-specific compose file:
do not copy the repo's `compose.yaml` over it.

## Shared artifact space

An enrolled storage node reports free and total capacity for `TTS_SHARED_HOST`. To provide the actual shared audiobook and job volume, mount a trusted NFS, SMB or other filesystem on the coordinator. Host-level mounts work with both the existing native Jetson service and the Compose coordinator. The SQLite database remains local to the coordinator.

For example, on a dedicated Linux NFS storage node, install `nfs-kernel-server` and use:

```bash
sudo bash deploy/export-storage.sh /srv/tts/artifacts 192.168.1.0/24
```

Enroll the storage node with `TTS_SHARED_HOST=/srv/tts/artifacts` — a readable directory is detected as the storage role automatically (`TTS_NODE_ROLES=storage` pins it explicitly). The export is root-squashed for the trusted client subnet. On the coordinator, mount the export using the storage node's address:

```bash
sudo mkdir -p /mnt/tts-artifacts
sudo mount -t nfs STORAGE_NODE_IP:/srv/tts/artifacts /mnt/tts-artifacts
```

Configure `TTS_ARTIFACTS_DIR=/mnt/tts-artifacts` in the native coordinator service environment or `TTS_ARTIFACTS_HOST=/mnt/tts-artifacts` in the Compose coordinator environment. Set `TTS_REQUIRE_SHARED_MOUNT=1` to require the export's marker at startup and prevent an accidental startup against an unmounted directory.

For an existing deployment, wait until all jobs and exports are idle, stop the coordinator and copy the existing `data/jobs` and `data/studio` directories into the mounted artifact directory before changing this setting. Verify the copied data and restart the coordinator. Keep the original data until successful playback and download have been verified. Other workers can mount the same export if they need direct access to shared assets. Remote speech uses the existing streaming protocol and the coordinator commits audio to its artifact directory.

## Monitoring

The Compute nodes page automatically refreshes availability, per-node roles, assigned jobs, model capabilities, memory, temperature, CPU/GPU/NPU utilization and attached storage. `/metrics` exposes coordinator queue and audio gauges plus per-node telemetry in Prometheus exposition format. Requests from loopback are accepted, and remote scrapes can authenticate using the administrator credentials or a dedicated `TTS_METRICS_TOKEN`.

Run the Prometheus profile on the coordinator host:

```bash
docker compose --profile monitoring --profile exporter up -d
```

The default Prometheus endpoint is `http://127.0.0.1:9090` on that host. It scrapes the local coordinator at port 8098 and node-exporters enrolled with `TTS_NODE_EXPORTER_PORT=9100`. For a custom coordinator port, edit `deploy/prometheus.yml` accordingly. Set the optional remote exporter port only when the corresponding host exporter is running.

PromQL examples:

```promql
tts_jobs{state="running"}
sum(tts_node_online)
tts_node_npu_percent
tts_node_temperature_celsius
tts_node_storage_free_bytes
sum by (node_id) (up{job="worker-hosts"})
```

## Compose coordinator on another Linux host

If relocating the coordinator, copy `deploy/master.env.example` to `master.env`, set a strong administrator password and any Telegram or legacy worker credentials, then use:

```bash
chmod 600 master.env
docker compose --env-file master.env --profile master --profile monitoring \
  --profile exporter up -d --build
```

The portable coordinator image runs the master scheduling and web/Telegram functions with enrolled workers doing speech synthesis. The Jetson's legacy JetPack/CUDA inference continues to use the existing native installation. Run one active coordinator against a given SQLite database and Telegram bot token. Stop the old coordinator before moving those resources to a different master.

## Verification

`bot/cluster_enrollment_smoke.py` starts an isolated coordinator with temporary state, authenticated synthetic streaming workers and a real FFmpeg agent. It exercises enrollment, role resolution, identity persistence, concurrent claim of the same engine, node pause, transcoding, separate artifact storage, metrics, and Studio clip collection:

```bash
python bot/cluster_enrollment_smoke.py --binary bot/target/release/jetson-tts-bot \
  --research "$PWD" --output results/cluster/enrollment.json
```

The synthetic PCM fixtures test dispatch and stream integrity independently of hardware performance. See the existing model benchmark reports for measured inference quality and speed.

The [cluster enrollment report](../results/cluster/enrollment.json) records the durable scheduler, capability routing and remote MP3, Opus and M4B encoding checks. The [Compose hardware report](../results/cluster/compose-hardware.json) records a real RK3588 Supertonic stream, independent Compose MP3 encoder, LAN discovery, and live scrapes of the containerized coordinator and its exporters. The [browser enrollment report](../results/cluster/browser-enrollment.json) covers invitation creation, consumption and removal on laptop and phone viewports. The [deployed coordinator report](../results/cluster/deployed-coordinator.json) records overlapping physical Jetson and CM5 synthesis, audio validation and the production browser regression checks.
