FROM python:3.12-slim-trixie AS agent
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates curl bash \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir 'psutil==7.0.0'
WORKDIR /app
COPY src/cluster/ /app/src/cluster/
ENV PYTHONUNBUFFERED=1 PYTHONPATH=/app
WORKDIR /var/lib/tts-node
ENTRYPOINT ["python", "/app/src/cluster/cluster_agent.py"]

FROM agent AS rk3588
ARG RKNN_SDK_REVISION=2c723177a94fac65cbc036d722907ddbc91980cf
COPY requirements/worker.txt /tmp/requirements-worker.txt
RUN test "$(uname -m)" = aarch64 \
    && apt-get update && apt-get install -y --no-install-recommends libgomp1 libsndfile1 libutf8proc3 \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r /tmp/requirements-worker.txt \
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
