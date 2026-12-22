# nv-jetson-tts

Offline Ukrainian text-to-speech research, on-device benchmarking and an
audiobook studio for the original **Jetson Nano** and **RK3588** boards
(Orange Pi CM5), plus a self-hosted **Telegram bot and admin console** that
turns the research into a persistent multi-user speech service.

[![CI](https://github.com/T-REX-XP/nv-jetson-tts/actions/workflows/ci.yml/badge.svg)](https://github.com/T-REX-XP/nv-jetson-tts/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

## What is inside

| Component | Path | Description |
| --- | --- | --- |
| Research sources | [`src/`](src/) | Benchmarks, engine backends, model preparation, cluster agents, book production, native C++ probes |
| Telegram bot + admin console | [`bot/`](bot/README.md) | Rust service with SQLite queue, web UI, Audiobook Studio, live PCM streaming |
| Distributed deployment | [`deploy/`](deploy/README.md) | Docker Compose coordinator/worker, enrollment, Prometheus monitoring |
| Documentation | [`docs/`](docs/README.md) | Quickstart, architecture, engines, deployment, configuration, rules |
| Measured evidence | [`results/`](docs/results.md) | Benchmark JSON reports and audio samples from the real devices |
| AI-agent guidance | [`AGENTS.md`](AGENTS.md), [`.vibe/`](.vibe/) | Repo rules, task skills and subagent profiles for coding agents |

## Headline results (measured on the 4 GB Jetson Nano)

The adapted Ukrainian **liltts** model runs on the board's Maxwell GPU at
**9.39× real time** for narration — 3.61× faster than the same graph on CPU —
with CPU/GPU waveform correlation above 0.9999999. **Piper Lada** remains
the fastest CPU-only path for Home Assistant announcements (5.18×). On the
Orange Pi CM5, the RK3588 NPU renders Piper Lada narration at **12.46×**.

| Engine | Device / backend | Narration speed | Evidence |
| --- | --- | ---: | --- |
| liltts (adapted opset-16 graph) | Jetson Nano, CUDA FP32 | **9.39×** | [native summary](results/native-summary.json) |
| liltts | Jetson Nano, CPU 4 threads | 2.58× | [results/nano](results/nano/) |
| Piper Lada x-low | Jetson Nano, CPU 4 threads | 5.18× | [results/nano](results/nano/) |
| Piper Lada (fixed-window decoder) | Orange Pi CM5, RK3588 NPU | **12.46×** | [results/cm5](results/cm5/README.md) |
| GrainSpeech | Orange Pi CM5, native NEON CPU | 13.6–14.5× | [results/quality-ukrainian](results/quality-ukrainian/README.md) |

Full tables, latency, memory and parity data: [docs/engines.md](docs/engines.md)
and [docs/benchmarking.md](docs/benchmarking.md).

## Quickstart

Benchmark the CPU engines on your own machine (Python 3.11+):

```bash
python3.11 -m venv .venv
.venv/bin/pip install -r requirements/dev.txt
.venv/bin/python src/prepare/prepare.py liltts piper holos-int8
.venv/bin/python src/benchmarks/benchmark.py liltts --threads 4 --repeats 3 --output results/local
```

Run the test suite and checks:

```bash
python -m compileall -q src tests bot scripts
PYTHONPATH=. python -m unittest discover -s tests -v
ruff check .
python scripts/check_doc_links.py
```

Deploy the bot on a Jetson, enroll an RK3588 worker, or produce an audiobook:
see [docs/quickstart.md](docs/quickstart.md), [bot/README.md](bot/README.md)
and [deploy/README.md](deploy/README.md).

## Repository map

```
src/
├── benchmarks/   CPU/GPU/NPU benchmark harnesses (benchmark.py, streaming, upstream tools)
├── engines/      importable backends: liltts, Piper RKNN, Holos, Supertonic, GrainSpeech
├── prepare/      model download/conversion + liltts graph adapter (legacy_liltts.py)
├── cluster/      enrollment agent and RK3588 worker service
├── books/        book direction and Audiobooker production pipeline
└── native/       C++ probes against the Jetson GPU runtime (native_probe.cpp, …)
tests/            Python unit tests            scripts/   install/prepare shell scripts + link checker
bot/              Rust bot + web console       deploy/    Compose cluster deployment
docs/             user docs + docs/rules/      results/   measured evidence (JSON + audio)
.vibe/            project skills + agents for AI coding assistants
```

See [docs/architecture.md](docs/architecture.md) for how the pieces connect
and [AGENTS.md](AGENTS.md) for agent-specific rules.

## Community

- [CONTRIBUTING.md](CONTRIBUTING.md) — how to set up, test and open a PR
- [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) — Contributor Covenant 2.1
- [SECURITY.md](SECURITY.md) — reporting vulnerabilities, secrets handling,
  network-exposure boundaries
- [SUPPORT.md](SUPPORT.md) — where to ask questions
- [LICENSE](LICENSE) — MIT for the code in this repository

## A note on model licenses

The code here is MIT-licensed, but the **models, voices and dictionaries**
downloaded by `src/prepare/` keep their own upstream licenses (e.g.
Supertonic 3 is OpenRAIL-M; some HolosTTS preset voices were published without
their owners' consent). Review [docs/model-licenses.md](docs/model-licenses.md)
before distributing synthesized audio.
