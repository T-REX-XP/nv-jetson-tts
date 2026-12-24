# Proposal

## Why

The node 148 (PocketCloud RK3568 NAS) rollout was fully prepared — worker image pre-loaded, app package `com.pocketcloud.lab.jetson-tts` validated and committed, enrollment env written — but the install fails because the PocketCloud backend force-pulls the image from GHCR and the package is private. The rollout has been blocked since, and later work moved ahead of it. This change closes it out first.

## What Changes

- Operational only — **no code behavior change** (hence `skip_specs`).
- Obtain GHCR pull access for `ghcr.io/t-rex-xp/nv-jetson-tts/worker`: flip the package to Public in the GitHub UI (primary, already chosen by the owner) or create a fine-grained PAT with `read:packages` and `docker login` on the device (fallback, keeps the package private).
- Mint a fresh cluster enrollment ticket (the previous one expired; tokens are single-use, 900 s) and rewrite `/mnt/docker/jetson-tts/worker.env` on 148.
- Re-run the app install (`pc-app.mjs install`) and verify enrollment, health on port 35099, and coordinator inventory.
- Copy CPU-capable model bundles to 148 so it can serve TTS (its RK3568 NPU cannot load RK3588-compiled RKNN models).

## Capabilities

### New Capabilities

None — operational deployment runbook, no spec-level behavior change.

### Modified Capabilities

None.

## Impact

- Node `root@192.168.1.148` (PocketCloud), app package in `D:\Projects\My\pocketcloud-unlock\apps\com.pocketcloud.lab.jetson-tts\` (commit `8cd01d7`).
- GHCR package `t-rex-xp/nv-jetson-tts/worker` visibility or a new PAT.
- Jetson coordinator (ticket minting, inventory verification).
- CM5 (model bundle source for the CPU-model copy step).
