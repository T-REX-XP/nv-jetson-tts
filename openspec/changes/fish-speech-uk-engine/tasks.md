# Tasks

## 1. Feasibility spike (gate)

- [ ] 1.1 On the CM5 host: fetch base + LoRA, merge weights, run the fixed Ukrainian paragraph set with PyTorch CPU, measure RTF; write `results/fish-speech/rtf-cm5.json` via a repo script.
- [ ] 1.2 Decision: median RTF ≤ 20 → continue; > 20 → record negative result, stop.

## 2. Sidecar service

- [ ] 2.1 `deploy/fishspeech.Dockerfile` + `compose.fishspeech.yaml` (profile `fishspeech`): HTTP service wrapping fish-speech inference, model weights mounted, health endpoint; main worker image unchanged.
- [ ] 2.2 Worker engine client for `fish-speech-uk` (HTTP, batch lane, long timeout); engine registered in `bot/src/model.rs` + catalog subset with genders; studio list gated on sidecar health.

## 3. Docs and licenses

- [ ] 3.1 `docs/model-preparation.md`: base + LoRA merge and export steps; `docs/model-licenses.md`: CC BY-NC-SA 4.0 non-commercial entry; `docs/engines.md`: engine section with measured RTF.
- [ ] 3.2 Evidence: RTF JSON + a rendered sample under `results/fish-speech/`; update `docs/results.md`.

## 4. Verify, deploy, archive

- [ ] 4.1 Full check battery; deploy sidecar + worker update to CM5; render one real chapter end-to-end via the studio.
- [ ] 4.2 Archive this change.
