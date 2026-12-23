# Architecture

## Repository map

```
src/
├── benchmarks/    benchmark.py (CPU harness) + streaming/NPU/upstream benchmarks
├── engines/       importable synthesis backends (audiobooker_adapter, rk_piper,
│                  holos_accelerated, supertonic_backend, supertonic_stress,
│                  grainspeech_backend)
├── prepare/       prepare.py (pinned model downloads), graph converters/compilers,
│                  legacy_liltts.py (opset-16 + overlap-add adapter)
├── cluster/       cluster_agent.py (enrollment agent), cm5_worker.py (RK3588 service)
├── books/         book_direction.py (speaker/emotion direction), book_production.py
└── native/        native_probe.cpp (ORT CUDA/CPU probe), native_inputs.py,
                   holos_cuda.cpp, grain_stream.cpp
tests/             unit tests (PYTHONPATH=. python -m unittest discover -s tests)
scripts/           install-cm5-service.sh, prepare-cm5-*.sh, check_doc_links.py
bot/               Rust Telegram bot + Axum web console + web/ frontend
deploy/            Dockerfiles, compose wiring, Prometheus, env examples
docs/              this documentation; docs/rules/ = working rules
results/           measured evidence (JSON + audio), committed deliberately
.vibe/             project skills (.vibe/skills/) and subagent profiles (.vibe/agents/)
```

## Import and path conventions

- `src/` is a namespace package: modules import each other as
  `src.<topic>.<module>` (e.g. `from src.engines.rk_piper import StreamingPiper`)
  with the repository root inserted on `sys.path` by each runnable script.
- Runnable scripts anchor the repository root with
  `Path(__file__).resolve().parents[2]`; the model cache is always
  `<repo>/.cache`, independent of the current working directory.
- Tests import the same way and run with `PYTHONPATH=.` (also configured for
  pytest via `pyproject.toml`).

## Service architecture (bot/)

```
Telegram ──long polling──▶ Rust bot (bot/src/main.rs)
                             │  Axum HTTP API + web console (bot/web/)
                             │  SQLite queue, users, jobs (rusqlite, bundled)
                             ▼
                   Python bridge: bot/tts_worker.py
                             │  resident inference processes
                             ├─▶ .cache/native_probe --serve (liltts CUDA, ORT 1.11 GPU)
                             ├─▶ ONNX Runtime CPU (ORT 1.20) for Piper/Holos/liltts-CPU
                             └─▶ optional remote worker: Orange Pi CM5 :8099 (bearer auth)
                             ▼
                   FFmpeg encoding (mp3 / opus / wav / m4b) ─▶ Telegram delivery
```

- One local rendering job at a time to fit the Nano's 4 GB RAM; the CM5 worker
  runs one independent NPU job concurrently.
- liltts uses the Jetson-specific opset-16, overlap-add graph on CUDA; each GPU
  engine keeps a resident process for consecutive jobs.
- Live PCM streaming endpoint: `POST /api/speech/stream` (see
  [bot/README.md](../bot/README.md#live-cuda-speech-api)).

## Cluster architecture (deploy/, src/cluster/)

```
                 ┌──────────────────────── coordinator (Jetson or Compose master)
                 │  queue, Telegram, web Studio, node registry, artifacts
                 │  ◀── UDP 8100 discovery + HMAC-challenge enrollment
   RK3588 node ──┤  src/cluster/cluster_agent.py ──▶ coordinator HTTP :8098
   (worker)     │     └─▶ src/cluster/cm5_worker.py (RKNN/NEON engines)
                 │  roles: tts · transcode · storage · exporter
                 └────────────────────────────────────────
```

Enrollment uses one-time invitation tickets (`["*"]` by default, meaning "the
node self-detects"). The agent probes model bundles, FFmpeg encoders and shared
storage at startup, registers with the roles it can actually honour, and the
coordinator stores them. Tickets created with an explicit role list keep the
legacy exact-match validation during the transition. Jobs retain their engine,
so an offline worker leaves its compatible queued jobs pending while other
nodes continue. See [deploy/README.md](../deploy/README.md).

### Why engines differ between nodes

The engine list is per node and probe-based, never configured by hand: at
startup (and on every health report) each agent advertises only the engines it
can actually run — a TTS engine appears when its model bundle exists under the
node's models directory, transcode formats come from probing the installed
FFmpeg encoders, and storage is reported when the shared directory is mounted.
The coordinator merges what every node advertises with its own configured
engines into one union for the Studio, so a model that exists only on one node
is offered there and nowhere else. Routing still only dispatches to engines
whose definition is registered in `bot/src/model.rs`; a node advertising an
unknown engine id is listed in the UI but never selected for new jobs. Engines
hidden through the Studio ignore list disappear from the dropdowns and the
casting catalog on every node, while existing jobs keep theirs.

## Book production (src/books/)

`book_direction.py` assigns speakers/emotions/voices with a deterministic
Ukrainian dialogue parser (optionally an RKLLM model on the CM5, with the exact
original text verified by the coordinator). `book_production.py` drives the
Audiobooker soundtrack pipeline on the CM5 via `audiobooker_adapter.py`.
