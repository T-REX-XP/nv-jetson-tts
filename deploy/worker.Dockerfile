# Worker image. Builds require BuildKit (default in Docker 23+) for the
# cache mounts. Size/build-time tricks used here:
#   - pip --no-compile: skips .pyc generation (~83 MB of __pycache__ in
#     site-packages on the rk3588 stage; CPython regenerates them at runtime)
#   - BuildKit cache mounts for apt archives/lists and the pip wheel cache:
#     rebuilds re-download nothing, while the mounts keep layers clean
#   - apt lists removed in the same layer; selective COPY of src/ only
#   - multi-stage: the generic agent stage stays minimal for non-RKNN nodes
FROM python:3.12-slim-trixie AS agent
RUN --mount=type=cache,target=/var/cache/apt --mount=type=cache,target=/var/lib/apt \
    --mount=type=cache,target=/root/.cache/pip \
    apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates curl bash \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-compile 'psutil==7.0.0'
WORKDIR /app
COPY src/cluster/ /app/src/cluster/
ENV PYTHONUNBUFFERED=1 PYTHONPATH=/app
WORKDIR /var/lib/tts-node
ENTRYPOINT ["python", "/app/src/cluster/cluster_agent.py"]

FROM agent AS rk3588
ARG RKNN_SDK_REVISION=2c723177a94fac65cbc036d722907ddbc91980cf
COPY requirements/worker.txt /tmp/requirements-worker.txt
RUN --mount=type=cache,target=/var/cache/apt --mount=type=cache,target=/var/lib/apt \
    --mount=type=cache,target=/root/.cache/pip \
    test "$(uname -m)" = aarch64 \
    && apt-get update && apt-get install -y --no-install-recommends libgomp1 libsndfile1 libutf8proc3 \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-compile -r /tmp/requirements-worker.txt \
    && curl --fail --location --retry 3 "https://raw.githubusercontent.com/airockchip/rknn-toolkit2/${RKNN_SDK_REVISION}/rknpu2/runtime/Linux/librknn_api/aarch64/librknnrt.so" -o /usr/local/lib/librknnrt.so \
    && echo '4b6cc575bedf8952b13db4b1190fa3b3d2ac213f00be774ff6ccd19d651970c0  /usr/local/lib/librknnrt.so' | sha256sum -c - \
    && ln -s /usr/local/lib/librknnrt.so /usr/lib/librknnrt.so \
    && ldconfig
COPY src/engines/ /app/src/engines/
COPY src/books/ /app/src/books/
COPY src/prepare/prepare_supertonic_stress.py /app/src/prepare/
COPY deploy/prepare-supertonic.sh deploy/rk-entrypoint.sh /app/deploy/
ENV LD_LIBRARY_PATH=/var/lib/tts-node/lib:/usr/local/lib
ENTRYPOINT ["bash", "/app/deploy/rk-entrypoint.sh"]
