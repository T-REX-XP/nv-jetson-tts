# Design

## Context

- Cluster: Jetson Nano (coordinator, CUDA 10.2 frozen) + Orange Pi CM5
  (RK3588S worker). Engines are declared in `bot/src/model.rs` `ENGINES`,
  implemented in the worker container, and listed in
  `src/books/voices.catalog.json` for casting.
- The worker image is kept lean (onnxruntime only, no torch) — a deliberate
  optimization from the docker-work.
- Precedent for CPU-only heavy models on the CM5: mova-tts runs as GGUF via
  llama.cpp on CPU. Fish Speech 1.5 has no working GGUF path (dual-AR
  architecture; upstream llama.cpp supports only the newer S2-Pro).

## Decisions

- **Spike first (gate)**: before any integration, run the merged model
  directly on the CM5 (host Python venv, not container) and measure RTF on a
  fixed Ukrainian paragraph set (the `results/direction-benchmark` fixture
  texts). Decision rule: median RTF ≤ 20 → proceed; > 20 → stop, record the
  negative result under `results/fish-speech/` and close the change.
- **Sidecar service, not main image**: new optional compose file
  `compose.fishspeech.yaml` (profile `fishspeech`) with its own image
  (`deploy/fishspeech.Dockerfile`: torch CPU + fish-speech inference code +
  merged model weights mounted from the models volume). The main worker
  image is untouched. The worker's engine client calls the sidecar over HTTP
  on localhost (same pattern as other engine boundaries).
- **Engine surface**: `fish-speech-uk` engine id, `batch` tier, speeds [1.0],
  styles ["neutral"]; registered in `ENGINES` with `remote_engine()` true
  (CM5-side); exposed in the studio engine list only when the sidecar is
  up (health-probe gated, same as other remote engines).
- **Voices**: curate ~8 studio speakers from the 55 (balanced m/f, distinct
  timbres) with gender metadata for the casting system; the full set stays
  available via the sidecar API for manual pinning.
- **Queue isolation**: jobs for `fish-speech-uk` run in the worker's batch
  lane (lowest priority, long timeouts) so interactive engines keep latency.

## Risks / Trade-offs

- Slow rendering is acceptable for overnight audiobook batches; the spike
  quantifies it before we commit.
- Sidecar image is large (torch CPU) but isolated; main image size unchanged.
- Non-commercial license recorded in docs/model-licenses.md; cluster is
  personal-use.
