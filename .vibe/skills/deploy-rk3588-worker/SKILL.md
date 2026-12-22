---
name: deploy-rk3588-worker
description: Load when installing or updating the Orange Pi CM5 worker (systemd service, Piper RKNN voices, Supertonic/GrainSpeech/Holos bundles) on RK3588 hardware. Covers scripts/*.sh and the legacy TTS_CM5_* configuration.
---

# Deploy the RK3588 (Orange Pi CM5) worker

Docs: [bot/README.md](../../../bot/README.md) (CM5 sections),
[docs/deployment.md](../../../docs/model-preparation.md) (model prep),
[docs/configuration.md](../../../docs/configuration.md) (env vars).

## Prerequisites on the CM5

Python 3.12 venv with `requirements/worker.txt` (numpy, onnxruntime 1.22.1,
piper-tts 1.9.2, rknn-toolkit-lite2 2.5.0, soundfile, psutil); Debian build
prereqs `g++ libutf8proc-dev nlohmann-json3-dev curl git`; Rockchip
`librknnrt.so` in the system library path; NPU device nodes present.

## Install

```bash
# repo copied to /opt/jetson-tts-worker (TTS_CM5_DIR)
bash scripts/install-cm5-service.sh   # needs TTS_CM5_COORDINATOR + TTS_CM5_TOKEN (>=32 chars)
bash scripts/prepare-cm5-voices.sh    # Supertonic 3 + GrainSpeech bundles
bash scripts/prepare-cm5-holos.sh     # Holos RKNN acoustic split
# Piper NPU voices into models/lada and models/medium:
#   encoder.onnx, decoder.onnx, decoder-30.rknn, *.onnx.json
systemctl restart jetson-tts-cm5      # restart when the queue is idle
```

The service writes `/etc/jetson-tts-cm5.env` (mode 600) — never commit it.
Coordinator side: `TTS_CM5_URL=http://<cm5>:8099` + same `TTS_CM5_TOKEN`.

## Verify

- `python src/benchmarks/rk_piper_benchmark.py …` for physical NPU vs CPU parity.
- Coordinator Compute nodes page shows the CM5 online with its capabilities.
- Keep the worker on the trusted LAN; it only accepts the coordinator IP +
  bearer token.

## Gotchas

- FP16 Supertonic RKNN estimator outputs noise — the worker uses the CPU FP32
  estimator with NPU duration/text-encoder/vocoder (see results/quality-ukrainian).
- GrainSpeech builds `native/grain_stream.cpp` against the pinned talktome checkout.
