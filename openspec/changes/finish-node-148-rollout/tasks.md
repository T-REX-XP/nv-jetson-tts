# Tasks

## 1. GHCR pull access

- [ ] 1.1 Owner flips `ghcr.io/t-rex-xp/nv-jetson-tts/worker` to Public in the GitHub UI (Package settings → Danger Zone → Change visibility → type package name to confirm), or creates a fine-grained PAT with `read:packages` saved to a local file (never pasted in chat).
- [ ] 1.2 Verify anonymously: `curl https://ghcr.io/token?scope=repository:t-rex-xp/nv-jetson-tts/worker:pull` returns a token (public) — or `docker login ghcr.io` on 148 with the PAT (fallback).

## 2. Enrollment

- [ ] 2.1 Mint a fresh ticket on the Jetson coordinator (`mk_ticket.sh`), parse the JSON reply with `grep '^{'`.
- [ ] 2.2 Rewrite `/mnt/docker/jetson-tts/worker.env` on 148 with the fresh `TTS_JOIN_TOKEN` (mode 600, token kept in shell variables only).
- [ ] 2.3 Re-run `node scripts/pc-app.mjs install apps/com.pocketcloud.lab.jetson-tts` from `D:\Projects\My\pocketcloud-unlock`.

## 3. Verification

- [ ] 3.1 `docker ps` on 148 shows `jetson-tts-app-1` Up with `35099->8099`; logs show the enrollment line.
- [ ] 3.2 Coordinator `/api/status` counts 3 nodes online; node `/health` on port 35099 returns 200 with the node bearer token.
- [ ] 3.3 Copy CPU-capable model bundles (GrainSpeech, Supertonic CPU ONNX) from CM5 to 148 via temporary HTTP server + curl; confirm `tts_state` leaves `no_models`.

## 4. Wrap-up

- [ ] 4.1 Record the final node state in `deploy/README.md` (or the PocketCloud app NOTES.md).
- [ ] 4.2 Archive this change (`openspec-archive-change`) once verification passed.
