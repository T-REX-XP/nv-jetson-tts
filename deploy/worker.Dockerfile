FROM python:3.12-slim-bookworm AS agent
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates curl bash \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir 'psutil==7.0.0'
WORKDIR /app
COPY cluster_agent.py /app/
ENV PYTHONUNBUFFERED=1 PYTHONPATH=/app
WORKDIR /var/lib/tts-node
ENTRYPOINT ["python", "/app/cluster_agent.py"]

FROM agent AS rk3588
ARG RKNN_SDK_REVISION=2c723177a94fac65cbc036d722907ddbc91980cf
RUN test "$(uname -m)" = aarch64 \
    && apt-get update && apt-get install -y --no-install-recommends libgomp1 libsndfile1 \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir 'numpy==1.26.4' 'onnxruntime==1.22.1' 'piper-tts==1.9.2' \
        'rknn-toolkit-lite2==2.5.0' 'soundfile==0.13.1' \
    && curl --fail --location --retry 3 "https://raw.githubusercontent.com/airockchip/rknn-toolkit2/${RKNN_SDK_REVISION}/rknpu2/runtime/Linux/librknn_api/aarch64/librknnrt.so" -o /usr/local/lib/librknnrt.so \
    && echo '4b6cc575bedf8952b13db4b1190fa3b3d2ac213f00be774ff6ccd19d651970c0  /usr/local/lib/librknnrt.so' | sha256sum -c - \
    && ln -s /usr/local/lib/librknnrt.so /usr/lib/librknnrt.so \
    && ldconfig
COPY cm5_worker.py rk_piper.py book_production.py book_direction.py supertonic_backend.py supertonic_stress.py prepare_supertonic_stress.py grainspeech_backend.py holos_accelerated.py /app/
COPY deploy/prepare-supertonic.sh deploy/rk-entrypoint.sh /app/deploy/
ENV LD_LIBRARY_PATH=/var/lib/tts-node/lib:/usr/local/lib
ENTRYPOINT ["bash", "/app/deploy/rk-entrypoint.sh"]
