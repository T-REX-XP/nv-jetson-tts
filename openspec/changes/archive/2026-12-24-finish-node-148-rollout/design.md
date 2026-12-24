# Design

## Context

- Image `ghcr.io/t-rex-xp/nv-jetson-tts/worker:latest` is already on 148 via `docker load`, but the backend force-pulls on install and gets `401 unauthorized` (package private; verified via anonymous GHCR token request).
- The stored git PAT has scopes `gist, repo, workflow` only — `GET /user/packages` returns 403, so visibility cannot be flipped via API with it.
- App package validated (`0 problem(s), 0 warning(s)`); install API previously returned 200 but the pull failed; partial extract exists under the PocketCloud app data dir.
- `worker.env` (mode 600) holds an expired `TTS_JOIN_TOKEN`; tickets are single-use with 900 s expiry.
- 148 facts: RK3568B2, 4× Cortex-A55, ~3.4 GiB RAM, dockerd 20.10.22, bridge containers can reach the LAN, device API on 9500, `/mnt/docker` has ~34 GB free.

## Goals / Non-Goals

**Goals:**
- Enroll 148 as a `tts,transcode` cluster node advertised on host port 35099 (PocketCloud packaging rules: 35000+ ports, one `app` container, reversible via uninstall).
- Keep all secrets out of chat, logs, and committed files (tokens in shell variables only).
- Leave the node able to serve TTS with CPU model bundles.

**Non-Goals:**
- No RKNN model support on 148 (RK3568 NPU cannot load RK3588-compiled models).
- No changes to the app package contents unless verification reveals a defect.
- No GHCR visibility change performed by the agent (owner-only UI action or owner-created PAT).

## Decisions

- **Access path**: public package first (owner UI action); PAT + `docker login ghcr.io` on 148 as fallback — works regardless of visibility and keeps the package private.
- **Fresh ticket per attempt**: mint on the Jetson coordinator with the existing `mk_ticket.sh` helper, parse the JSON line with `grep '^{'` (the helper appends `[exit=N]`), rewrite `worker.env` without echoing the token.
- **Verification triple**: `docker ps` (container Up, `35099->8099`) + container logs (enrollment line) + coordinator `/api/status` (node counted online) + node `/health` on 35099 with the node bearer token.
- **CPU models last**: copy GrainSpeech (`quality-lab/talktome`, ~75 MB) and Supertonic CPU ONNX bundles from CM5 via temporary HTTP server + curl (avoids key copying); without them the node enrolls with `tts_state: no_models`.

## Risks / Trade-offs

- Ticket expiry between mint and install → re-mint and retry (runbook step, not a defect).
- Public package exposes the worker image to anyone with the URL — accepted earlier by the owner; PAT fallback avoids it.
- Model bundle copy adds ~1.2 GB to 148 — fits in the 34 GB free space.
