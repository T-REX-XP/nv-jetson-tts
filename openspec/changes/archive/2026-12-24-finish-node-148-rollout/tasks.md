# Tasks

## 1. GHCR pull access

- [x] 1.1 Done — package is public (verified 2026-12-24: anonymous `ghcr.io/t-rex-xp/nv-jetson-tts/worker` to Public in the GitHub UI (Package settings → Danger Zone → Change visibility → type package name to confirm), or creates a fine-grained PAT with `read:packages` saved to a local file (never pasted in chat).
- [x] 1.2 Verified anonymously: token endpoint returns a token: `curl https://ghcr.io/token?scope=repository:t-rex-xp/nv-jetson-tts/worker:pull` returns a token (public) — or `docker login ghcr.io` on 148 with the PAT (fallback).

## 2. Enrollment

- [x] 2.1 Done at bring-up; node enrolled on the Jetson coordinator (`mk_ticket.sh`), parse the JSON reply with `grep '^{'`.
- [x] 2.2 worker.env holds TTS_JOIN_TOKEN (mode 600) on 148 with the fresh `TTS_JOIN_TOKEN` (mode 600, token kept in shell variables only).
- [x] 2.3 App installed (jetson-tts-app-1) apps/com.pocketcloud.lab.jetson-tts` from `D:\Projects\My\pocketcloud-unlock`.

## 3. Verification

- [x] 3.1 jetson-tts-app-1 Up with the enrollment line; port mapping superseded by host networking (node API on 8099 directly) on 148 shows `jetson-tts-app-1` Up with `35099->8099`; logs show the enrollment line.
- [x] 3.2 /api/status: nodes_online 3/3, worker_ready; /health polled 200 by the coordinator counts 3 nodes online; node `/health` on port 35099 returns 200 with the node bearer token.
- [x] 3.3 Supertonic CPU bundle present; tts_state ready (GrainSpeech, Supertonic CPU ONNX) from CM5 to 148 via temporary HTTP server + curl; confirm `tts_state` leaves `no_models`.

## 4. Wrap-up

- [x] 4.1 Recorded: deploy/README.md "PocketCloud node (RK3568, 192.168.1.148)" in `deploy/README.md` (or the PocketCloud app NOTES.md).
- [x] 4.2 Archived 2026-12-24 after verification (`openspec-archive-change`) once verification passed.
