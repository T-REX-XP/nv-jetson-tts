# Worker image. Builds require BuildKit (default in Docker 23+) for the
# cache mounts. Size/build-time tricks used here:
#   - pip --no-compile: skips .pyc generation (~83 MB of __pycache__ in
#     site-packages on the rk3588 stage; CPython regenerates them at runtime)
#   - BuildKit cache mounts for apt archives/lists and the pip wheel cache:
#     rebuilds re-download nothing, while the mounts keep layers clean
#   - apt lists removed in the same layer; selective COPY of src/ only
#   - multi-stage: the generic agent stage stays minimal for non-RKNN nodes
#   - static LGPL ffmpeg (BtbN build, sha256-pinned) instead of the apt
#     package: apt ffmpeg drags a ~430 MB shared-library chain, the static
#     binary is ~80 MB and self-contained (transcode role only needs the
#     binary; ffprobe is bot-side only and not shipped)
FROM python:3.12-slim-trixie AS agent
ARG FFMPEG_URL=https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/autobuild-2026-12-24-14-01/ffmpeg-n8.1.4-45-gf8dfad3613-linuxarm64-lgpl-8.1.tar.xz
ARG FFMPEG_SHA256=3b709ee9368f8791a07052809d0c2fdd8d816d88be6032a6f69457cedd82b4a2
# Build version baked into the agent's health payload (docker-publish.yml
# computes it; the agent falls back to the VERSION file when empty).
ARG TTS_BUILD_VERSION
RUN --mount=type=cache,target=/var/cache/apt --mount=type=cache,target=/var/lib/apt \
    --mount=type=cache,target=/root/.cache/pip \
    apt-get update && apt-get install -y --no-install-recommends ca-certificates curl bash xz-utils \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-compile 'psutil==7.0.0' \
    && curl --fail --location --retry 3 "$FFMPEG_URL" -o /tmp/ffmpeg.tar.xz \
    && echo "$FFMPEG_SHA256  /tmp/ffmpeg.tar.xz" | sha256sum -c - \
    && tar -xJf /tmp/ffmpeg.tar.xz -C /tmp ffmpeg-n8.1.4-45-gf8dfad3613-linuxarm64-lgpl-8.1/bin/ffmpeg \
    && install -m 0755 /tmp/ffmpeg-n8.1.4-45-gf8dfad3613-linuxarm64-lgpl-8.1/bin/ffmpeg /usr/local/bin/ffmpeg \
    && rm -rf /tmp/ffmpeg.tar.xz /tmp/ffmpeg-n8.1.4-45-gf8dfad3613-linuxarm64-lgpl-8.1
WORKDIR /app
COPY src/cluster/ /app/src/cluster/
ENV PYTHONUNBUFFERED=1 PYTHONPATH=/app TTS_BUILD_VERSION=${TTS_BUILD_VERSION}
WORKDIR /var/lib/tts-node
ENTRYPOINT ["python", "/app/src/cluster/cluster_agent.py"]

FROM agent AS rk3588
ARG RKNN_SDK_REVISION=2c723177a94fac65cbc036d722907ddbc91980cf
# Stage ARGs do not inherit: redeclare the build version for this runtime.
ARG TTS_BUILD_VERSION
COPY requirements/worker.txt /tmp/requirements-worker.txt
RUN --mount=type=cache,target=/var/cache/apt --mount=type=cache,target=/var/lib/apt \
    --mount=type=cache,target=/root/.cache/pip \
    test "$(uname -m)" = aarch64 \
    && apt-get update && apt-get install -y --no-install-recommends libgomp1 libsndfile1 libutf8proc3 libatomic1 \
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
ENV LD_LIBRARY_PATH=/var/lib/tts-node/lib:/usr/local/lib TTS_BUILD_VERSION=${TTS_BUILD_VERSION}
ENTRYPOINT ["bash", "/app/deploy/rk-entrypoint.sh"]
