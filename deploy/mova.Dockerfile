# mova-tts sidecar image (RK3588 CPU batch lane, llama.cpp).
# Wraps the prescribed mova-tts package: llama.cpp computes the logits (built
# from source — no aarch64 wheels), the package samples and decodes through the
# NeuCodec ONNX decoder. Torch comes from the CPU-only index: the PyPI aarch64
# wheel is CUDA-enabled and drags gigabytes of NVIDIA libs this image never uses.
# Models stay OUT of the image (the gated decoder cannot be fetched without a
# Hugging Face token): the pinned GGUF and the decoder HF cache live on the
# /var/lib/mova volume, prepared by scripts/prepare-cm5-mova.sh. The container
# runs with HF_HUB_OFFLINE=1 so every load resolves from that volume.
FROM python:3.13-slim-trixie

ARG MOVA_TTS_VERSION=0.2.4
ARG TORCH_CPU_INDEX=https://download.pytorch.org/whl/cpu

RUN --mount=type=cache,target=/var/cache/apt --mount=type=cache,target=/var/lib/apt \
    apt-get update && apt-get install -y --no-install-recommends build-essential libgomp1 \
    && rm -rf /var/lib/apt/lists/*

# llama-cpp-python compiles from source: pip wheels for cmake/ninja, no system cmake needed.
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --no-compile torch --index-url "$TORCH_CPU_INDEX" \
    && pip install --no-compile "mova-tts==${MOVA_TTS_VERSION}" cmake ninja

WORKDIR /app
COPY src/cluster/mova_sidecar.py /app/src/cluster/mova_sidecar.py

ENV PYTHONUNBUFFERED=1 \
    MOVA_BIND=127.0.0.1:8300 \
    MOVA_GGUF=/var/lib/mova/mova-tts-Q8_0.gguf \
    HF_HOME=/var/lib/mova/hf-cache \
    HF_HUB_OFFLINE=1
WORKDIR /var/lib/mova
ENTRYPOINT ["python", "/app/src/cluster/mova_sidecar.py"]
