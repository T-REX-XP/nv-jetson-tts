# Configuration

All secrets come from environment files that are git-ignored (`*.env`,
`~/.config/jetson-tts-bot.env`, `/etc/jetson-tts-cm5.env`). Never commit them.

## Native bot service (Jetson)

Set in `~/.config/jetson-tts-bot.env` (created by `bot/install-service.sh`):

| Variable | Default | Meaning |
| --- | --- | --- |
| `TTS_BOT_TOKEN` | empty | BotFather token; admin console works without it |
| `TTS_ADMIN_PASSWORD` | generated, ≥ 16 chars | Admin Basic-auth password |
| `TTS_ADMIN_BIND` | `0.0.0.0:8098` | Listen address; keep on a trusted LAN or behind TLS/VPN |
| `TTS_RESEARCH_DIR` | `..` from `bot/` | Repository root with `.cache/` and `.venv/` |
| `TTS_PYTHON` | `$TTS_RESEARCH_DIR/.venv/bin/python` | Python for the synthesis bridge |
| `TTS_WORKER` | `bot/tts_worker.py` | Python bridge script |
| `TTS_DATA_DIR` | `bot/data` | SQLite + job files |
| `TTS_ARTIFACTS_DIR` | same as data dir | Job/studio artifacts; may be a shared mount |
| `TTS_REQUIRE_SHARED_MOUNT` | `0` | `1` requires the `.tts-shared-volume` marker |
| `TTS_MAX_CHARS` | `50000` | Per synthesis |
| `TTS_DAILY_CHARS` | `100000` | Per Telegram account per 24 h |
| `TTS_PER_USER_LIMIT` | `3` | Active jobs per user |
| `TTS_QUEUE_LIMIT` | `50` | Active jobs globally |
| `TTS_RETENTION_HOURS` | `24` | Job audio + source text retention |
| `TTS_PREWARM_GPU` | `1` | Warm the CUDA engine on startup |
| `TTS_LOCAL_WORKER` | `1` | Enable the local synthesis worker |
| `TTS_MASTER_NAME` | `Jetson Nano` | Node display name |
| `TTS_CLUSTER_DISCOVERY_PORT` | `8100` | UDP discovery port |
| `TTS_METRICS_TOKEN` | empty | Optional dedicated Prometheus scrape token |
| `TTS_CM5_URL` / `TTS_CM5_TOKEN` | empty | Legacy CM5 worker endpoint + bearer secret (≥ 32 chars); set both or neither |
| `TTS_TELEGRAM_BASE` | `https://api.telegram.org` | Bot API base (test doubles) |
| `TTS_FFMPEG` | `ffmpeg` | Encoder binary |
| `TTS_DIRECTION_PROVIDER` | `worker` | Default book-direction provider: `worker` (CM5 RKLLM), `rules` (deterministic, local) or `mistral` (cloud) |
| `TTS_MISTRAL_API_KEY` | empty | Mistral API key; enables the `mistral` direction provider (keep in the protected env file, never in git) |
| `TTS_MISTRAL_MODEL` | provider preference | Default cloud model for direction |
| `TTS_MISTRAL_BASE_URL` | `https://api.mistral.ai` | Mistral API base URL |
| `TTS_MISTRAL_TEMPERATURE` | unset | Explicit temperature; reasoning models reject it, so leave unset for them |

## Compose cluster

`deploy/master.env.example` (coordinator) and `deploy/node.env.example`
(worker) are the templates.

| Variable | Side | Meaning |
| --- | --- | --- |
| `TTS_ADMIN_PASSWORD`, `TTS_BOT_TOKEN` | coordinator | As above |
| `TTS_MASTER_STATE` | coordinator | State directory |
| `TTS_ARTIFACTS_HOST` | coordinator | Artifact directory in the container |
| `TTS_NODE_NAME`, `TTS_NODE_ROLES` | worker | `tts,transcode,storage` |
| `TTS_JOIN_TOKEN` | worker | One-time enrollment invitation (remove after enrollment) |
| `TTS_COORDINATOR_URL` | worker | Skip UDP discovery when set |
| `TTS_NODE_PORT`, `TTS_DISCOVERY_PORT` | worker | HTTP 8099 / UDP 8100 |
| `TTS_NODE_ADVERTISE_PORT` | worker | Port the coordinator connects to when a port mapping sits in front (default: same as `TTS_NODE_PORT`) |
| `TTS_NODE_HOME` | worker | Persistent identity + models (`identity/identity.json`, `models/`) |
| `TTS_SHARED_HOST` | storage node | Exported shared path for the artifact volume |
| `TTS_PREPARE_SUPERTONIC` | worker | `1` downloads Supertonic bundles on first start |
| `TTS_NODE_EXPORTER_PORT` | worker | Set `9100` only with the exporter profile |
| `TTS_STRESS_NEURAL` | worker | `1` enables the lilstressor-uk neural stress stage (Supertonic + Holos) |
| `TTS_LILSTRESSOR_DIR` | worker | lilstressor-uk model dir override (default `<repo>/.cache/models/lilstressor-uk`) |
| `TTS_STRESS_OVERRIDES` | worker | Per-book JSON `{word: marked-form}` stress overrides |
| `TTS_STRESS_NAHOLOS` | worker | `hybrid`/`model`/`dictionary` enables the optional naholos provider (offline, torch) |

## CM5 legacy worker

`scripts/install-cm5-service.sh` reads `TTS_CM5_DIR` (default
`/opt/jetson-tts-worker`), `TTS_CM5_SOURCE_DIR`, `TTS_CM5_BIND` (default
`127.0.0.1`), `TTS_CM5_COORDINATOR` and `TTS_CM5_TOKEN` (written to
`/etc/jetson-tts-cm5.env`, mode 600).
