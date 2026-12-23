# Documentation

User-facing documentation for the research tooling and the deployed service.
For AI coding agents, start at [AGENTS.md](../AGENTS.md).

## Getting started

- [Quickstart](quickstart.md) — environment setup, model preparation, first benchmark run, tests
- [Architecture](architecture.md) — repository map and how the service pieces connect

## Reference

- [Engines and measured results](engines.md) — candidate models, device measurements, parity reports
- [Model radar](model-radar.md) — edge-TTS report analysis: adopted/deferred/skipped models with evidence
- [Benchmarking](benchmarking.md) — the measurement protocol and every benchmark entry point
- [Native GPU path](native-gpu.md) — opset-16 graph adaptation, overlap-add, the CUDA probe
- [Model preparation](model-preparation.md) — `src/prepare/` scripts, cache layout, RKNN compilation
- [Deployment](deployment.md) — native systemd service and the Compose cluster
- [Audiobook Studio](audiobook-studio.md) — book library, direction, rendering, M4B export
- [Configuration](configuration.md) — every environment variable
- [Results index](results.md) — what each `results/` directory evidences
- [Model licenses](model-licenses.md) — upstream licenses and voice-consent notes

## Working rules

- [docs/rules/](rules/README.md) — the rules contributors and agents follow:
  [benchmarking evidence](rules/benchmarking.md),
  [security](rules/security.md),
  [documentation](rules/documentation.md),
  [working with AI agents](rules/agents.md)

## Component docs

- [bot/README.md](../bot/README.md) — Telegram bot and admin console (features, install, verification)
- [deploy/README.md](../deploy/README.md) — distributed Compose deployment and node roles
- [DESIGN.md](../DESIGN.md) / [PRODUCT.md](../PRODUCT.md) — design system and product intent of the web console
