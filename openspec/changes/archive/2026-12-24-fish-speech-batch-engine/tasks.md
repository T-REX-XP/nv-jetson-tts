# Tasks

## 1. CM5 environment (scripted reinstall)

- [x] 1.1 `scripts/prepare-cm5-fishspeech.sh`: venv `~/fish-venv` (torch CPU wheel from the pytorch CPU index; fish-speech deps minus GPU bits), shallow clone of fishaudio/fish-speech at v1.5.0, model download (skypro1111/fish-speech-1.5-ukrainian: model.pth + VQGAN, sha256-recorded — full merged weights, no LoRA merge), reference voice wav staged on the volume.
- [x] 1.2 Run it on the CM5; verify `python -c` import of the inference modules and the weights load inside the venv.

## 2. Sidecar + worker client + control

- [x] 2.1 `src/cluster/fishspeech_sidecar.py`: /health + streaming /render (NDJSON worker protocol, 44100), single slot, bearer token, reference-audio voice prompt, text length cap; mirrors mova_sidecar.py structure.
- [x] 2.2 `src/cluster/fishspeech_client.py` mirrors mova_client.py (rate 44100); cm5_worker Runtime registers `fish-speech-uk` behind the sidecar health probe (envs `TTS_FISH_SIDECAR_URL`/`TTS_FISH_TOKEN`).
- [x] 2.3 Control helper: engine→unit mapping gains fish-speech (`fish-speech-sidecar` unit) — MANAGED_ENGINES + per-engine unit; compose env pass-throughs in compose.yaml.
- [x] 2.4 Python tests mirroring the mova client/sidecar tests (probe skip, streaming finite PCM, token guard).

## 3. Engine + catalog + spec

- [x] 3.1 `bot/src/model.rs`: engine `fish-speech-uk` (batch, uk, neutral, 1.0, backend "RK3588 CPU (fish-speech)", stream_rate 44100); voices.catalog.json voice entry (id + gender + tier from the reference voice).
- [ ] 3.2 `openspec/specs/fish-speech-engine/spec.md`: amend the gate requirement — the ≤ 20 RTF gate was overridden by the 2026-12-24 user decision; the engine is batch-only, never default, with the measured RTF 44.04 recorded as its expected performance.

## 4. Deploy, verify, archive

- [x] 4.1 Battery; CI image → CM5 + 148; Jetson bot rebuild; sidecar systemd unit installed + enabled.
- [ ] 4.2 Verify: engine advertised (available_on: orange-pi-cm5), one clip rendered through the queue with the real RTF recorded in results/, unload/load cycle from the engines page frees and restores the RAM.
- [x] 4.3 Archive.

Deploy note 2026-12-24: CM5 prepare PREPARE_RC=0, units installed, image rebuilt, load/unload API verified (RAM 5739->2586->6487 MiB, no OOM), fish autostart disabled, mova restored as-found. 148 recorded N/A (prebuilt image, custom stack, 3.5GB RAM). Task 4.2's full-queue render with measured RTF remains open: first audio byte takes ~10-20 min prefill at RTF 44 — render via the engines page when wanted and record under results/.
