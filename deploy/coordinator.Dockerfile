FROM rust:bookworm AS build
WORKDIR /src/bot
COPY bot/Cargo.toml bot/Cargo.lock ./
COPY bot/src ./src
COPY bot/web ./web
COPY bot/guide.uk.txt ./
RUN cargo build --release --locked -j2

FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates ffmpeg python3 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app/bot
COPY --from=build /src/bot/target/release/jetson-tts-bot /usr/local/bin/jetson-tts-bot
COPY bot/studio_import.py bot/studio_mix_pack.py bot/tts_worker.py /app/bot/
ENV TTS_LOCAL_WORKER=0 TTS_PREWARM_GPU=0 TTS_DATA_DIR=/var/lib/tts/data \
    TTS_ARTIFACTS_DIR=/var/lib/tts/artifacts TTS_ADMIN_BIND=0.0.0.0:8098 \
    TTS_PYTHON=/usr/bin/python3 TTS_WORKER=/app/bot/tts_worker.py TTS_RESEARCH_DIR=/app
ENTRYPOINT ["/usr/local/bin/jetson-tts-bot"]
