---
name: enroll-cluster-node
description: Load when adding an RK3588 (or other Linux) worker to the Compose cluster: coordinator invitation flow, node.env, compose profiles, roles, shared artifact volume and monitoring.
---

# Enroll a cluster node (Docker Compose)

Full guide: [deploy/README.md](../../../deploy/README.md). Env templates:
`deploy/master.env.example`, `deploy/node.env.example`.

## Flow

1. On the coordinator: **Compute nodes → Add node** — name it, choose roles
   (`tts`, `transcode`, `storage`), generate the one-time invitation
   (valid 15 minutes).
2. On the new device: clone this repo, save the invitation as `node.env` at
   the repo root, `chmod 600 node.env`.
3. Start the agent:

   ```bash
   docker compose --env-file node.env -f compose.yaml -f compose.rk3588.yaml \
     --profile worker --profile exporter up -d --build
   ```

   Discovery is UDP broadcast on port 8100 with an HMAC challenge; if
   broadcast is blocked, set `TTS_COORDINATOR_URL=http://<coordinator>:8098`.
4. Remove the invitation from `node.env` after enrollment; the persistent
   identity lives in `TTS_NODE_HOME/identity/identity.json`.

## Roles and extras

- Transcode-only/storage-only node: `--profile worker` without the rk3588 overlay.
- Models: persistent under `TTS_NODE_HOME/models`; set `TTS_PREPARE_SUPERTONIC=0`
  after copying the `supertonic3` bundle. Host `librknnrt.so` can be overridden
  via `TTS_NODE_HOME/lib`.
- Shared artifacts: export NFS/SMB from a storage node
  (`deploy/export-storage.sh`), mount on the coordinator, set
  `TTS_ARTIFACTS_DIR` (native) / `TTS_ARTIFACTS_HOST` (Compose),
  optionally `TTS_REQUIRE_SHARED_MOUNT=1`.
- Monitoring: `docker compose --profile monitoring --profile exporter up -d`;
  `/metrics` accepts loopback or admin/`TTS_METRICS_TOKEN` auth.

## Gotchas

- Host networking is used so discovery/callbacks work across hosts; keep all
  ports on the trusted private network.
- Jobs keep their engine: an offline node's compatible jobs stay queued.
- Pause a node from Compute nodes to stop new assignments; running work finishes.
