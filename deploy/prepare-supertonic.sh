#!/usr/bin/env bash
# Install only the pinned Ukrainian Supertonic models validated on RK3588.
set -euo pipefail
models="${1:?Supply the model directory}"
root="$models/supertonic3"
here="$(cd "$(dirname "$0")" && pwd)"
upstream="https://huggingface.co/Supertone/supertonic-3/resolve/3cadd1ee6394adea1bd021217a0e650ede09a323"
converted="https://huggingface.co/Sail2Dream/supertonic-rknn-rk3588/resolve/cb7c3b6ad3f8f77b560aa066d48998828f4613d9"
mkdir -p "$root"/{onnx,rknn,voices}
download() {
    local url="$1" destination="$2"
    if [ ! -s "$destination" ]; then
        curl --fail --location --retry 3 --silent --show-error "$url" -o "$destination.partial"
        mv "$destination.partial" "$destination"
    fi
}
for file in tts.json unicode_indexer.json duration_predictor.onnx text_encoder.onnx vector_estimator.onnx vocoder.onnx; do
    download "$upstream/onnx/$file" "$root/onnx/$file"
done
for voice in M1 M2 M3 M4 M5 F1 F2 F3 F4 F5; do
    download "$upstream/voice_styles/$voice.json" "$root/voices/$voice.json"
done
for size in 64 128 256; do
    shape="t${size}_l${size}"
    for stage in duration_predictor text_encoder vocoder; do
        file="${stage}_${shape}.rknn"
        download "$converted/models/$shape/$file" "$root/rknn/$file"
    done
done
python "$here/../src/prepare/prepare_supertonic_stress.py" "$root"
printf 'Supertonic models and Ukrainian stress dictionary ready.\n'
