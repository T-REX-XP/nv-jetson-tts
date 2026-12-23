#!/usr/bin/env bash
# Prepare the mova-tts sidecar model volume on the CM5: the pinned mova-tts
# GGUF (public Hugging Face repo) plus the NeuCodec ONNX decoder pre-seeded into
# a Hugging Face cache the sidecar reads with HF_HUB_OFFLINE=1 (the decoder repo
# is gated; a token accepted on neuphonic/neucodec-onnx-decoder downloads it, or
# point MOVA_DECODER at an existing copy, e.g. from the Jetson research cache).
# Usage: scripts/prepare-cm5-mova.sh
set -euo pipefail

home="${TTS_MOVA_HOME:-/opt/jetson-tts-worker/state/mova}"
mova_revision=281164c6b17fff77d5fdcc28db20ea19ee4c812b
mova_sha256=7c5bae961ae1c94b6f0b13cdce30b1310f3d23ae686d9c607d765ed8da5957da
decoder_revision=ac01424f74ea25b245132252168e2191b3d859fa
decoder_sha256=2a43d034d7537a9251c547eba77204c3c77de7f1fb918ed494b6b71ba400ecd1

command -v curl >/dev/null
command -v sha256sum >/dev/null
mkdir -p "$home"

gguf="$home/mova-tts-Q8_0.gguf"
if [ ! -s "$gguf" ]; then
    curl --fail --location --retry 3 --silent --show-error \
        "https://huggingface.co/Mikhailo/mova-tts/resolve/$mova_revision/gguf/mova-tts-Q8_0.gguf" \
        -o "$gguf.partial"
    mv "$gguf.partial" "$gguf"
fi
echo "$mova_sha256  $gguf" | sha256sum -c -

# The gated NeuCodec decoder goes into the HF cache layout that
# huggingface_hub resolves under HF_HUB_OFFLINE=1 (refs/main -> snapshot).
cache="$home/hf-cache/hub/models--neuphonic--neucodec-onnx-decoder"
snapshot="$cache/snapshots/$decoder_revision"
if [ ! -s "$snapshot/model.onnx" ]; then
    mkdir -p "$snapshot" "$cache/refs"
    printf '%s' "$decoder_revision" > "$cache/refs/main"
    if [ -n "${MOVA_DECODER:-}" ]; then
        cp "${MOVA_DECODER}" "$snapshot/model.onnx"
    elif [ -n "${HF_TOKEN:-}" ]; then
        curl --fail --location --retry 3 --silent --show-error \
            --header "Authorization: Bearer ${HF_TOKEN}" \
            "https://huggingface.co/neuphonic/neucodec-onnx-decoder/resolve/$decoder_revision/model.onnx" \
            -o "$snapshot/model.onnx"
    else
        echo "The NeuCodec decoder repo is gated. Either set MOVA_DECODER to an existing" >&2
        echo "neucodec-onnx-decoder model.onnx copy, or accept the terms on" >&2
        echo "https://huggingface.co/neuphonic/neucodec-onnx-decoder and export HF_TOKEN." >&2
        exit 1
    fi
fi
echo "$decoder_sha256  $snapshot/model.onnx" | sha256sum -c -

# huggingface_hub also fetches meta.yaml on load; cache it so offline mode succeeds.
curl --fail --location --retry 3 --silent --show-error \
    --header "${HF_TOKEN:+Authorization: Bearer ${HF_TOKEN}}" \
    "https://huggingface.co/neuphonic/neucodec-onnx-decoder/resolve/$decoder_revision/meta.yaml" \
    -o "$snapshot/meta.yaml"

echo "mova-tts model volume ready at $home"
