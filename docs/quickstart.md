# Quickstart

Run the research benchmarks on your own machine (x86 workstation or the
Jetson Nano itself), then the test suite.

## 1. Python environment

Python 3.11+ is required. On the original Jetson Nano the system interpreter
is 3.6.9, so use a standalone musl `uv` binary from the
[official releases](https://github.com/astral-sh/uv/releases) or a newer
user-space Python. A separate virtualenv avoids touching system Python and
NVIDIA libraries.

```bash
python3.11 -m venv .venv
.venv/bin/pip install -r requirements/dev.txt     # benchmark deps + ruff/pytest/pre-commit
# or with uv:
uv venv --python 3.11
uv pip install --python .venv/bin/python -r requirements/dev.txt
```

On Windows use `.venv/Scripts/python.exe` for the same commands.

## 2. Fetch the pinned models

`src/prepare/prepare.py` downloads exact Git/Hugging Face revisions and
records them. Models and transient build outputs live under `.cache/`
(git-ignored).

```bash
.venv/bin/python src/prepare/prepare.py liltts piper holos-int8
```

See [model-preparation.md](model-preparation.md) for all targets
(`holos-fp32`, Piper voice splits, RKNN compilation, CM5 voice bundles).

## 3. Run a CPU benchmark

```bash
.venv/bin/python src/benchmarks/benchmark.py liltts --threads 4 --repeats 3 --output results/local
.venv/bin/python src/benchmarks/benchmark.py piper-lada --threads 4 --output results/local
.venv/bin/python src/benchmarks/benchmark.py piper-medium --threads 4 --output results/local
.venv/bin/python src/benchmarks/benchmark.py holos-int8 --threads 4 --output results/local
.venv/bin/python src/benchmarks/benchmark.py holos-int8-stream --threads 4 --output results/local
```

Record hardware alongside a run on the Nano:

```bash
tegrastats --interval 500 > results/local/cpu-tegrastats.log &
MON=$!
.venv/bin/python src/benchmarks/benchmark.py liltts --threads 4 --output results/local
kill "$MON"
```

The protocol (warm medians of three, first-audio latency, RTF, peak RSS,
audio validation) is documented in [benchmarking.md](benchmarking.md).

## 4. Native GPU probe (Jetson Nano only)

Build the C++ probe against the JetPack 4 GPU runtime and the adapted
opset-16 model — see [native-gpu.md](native-gpu.md):

```bash
mkdir -p .cache/ort111gpu
curl -fL https://github.com/csukuangfj/onnxruntime-libs/releases/download/v1.11.0/onnxruntime-linux-aarch64-gpu-1.11.0.tar.bz2 -o .cache/ort111gpu/ort.tar.bz2
tar -xjf .cache/ort111gpu/ort.tar.bz2 -C .cache/ort111gpu
ORT=.cache/ort111gpu/onnxruntime-linux-aarch64-gpu-1.11.0
g++ -std=c++14 -O2 -I"$ORT/include" src/native/native_probe.cpp -L"$ORT/lib" -lonnxruntime -o .cache/native_probe
export LD_LIBRARY_PATH="$PWD/$ORT/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
.venv/bin/python src/prepare/legacy_liltts.py .cache/models/liltts/model.onnx .cache/models/liltts/model-opset16-overlap.onnx --overlap-add
.venv/bin/python src/native/native_inputs.py .cache/inputs.txt
.cache/native_probe .cache/models/liltts/model-opset16-overlap.onnx .cache/inputs.txt cuda 4 2 results/local
```

## 5. Tests and checks

```bash
python -m compileall -q src tests bot scripts
PYTHONPATH=. python -m unittest discover -s tests -v
ruff check .
bash -n scripts/*.sh deploy/*.sh bot/install-service.sh
python scripts/check_doc_links.py
cd bot && cargo fmt --check && cargo clippy --all-targets --locked -- -D warnings && cargo test --locked
```

CI runs the same set on every pull request (`.github/workflows/ci.yml`).

## 6. Deploy the service

- Telegram bot + admin console on the Jetson: [bot/README.md](../bot/README.md)
- Additional RK3588 workers via Docker Compose: [deploy/README.md](../deploy/README.md)
- Audiobook production workflow: [audiobook-studio.md](audiobook-studio.md)
