#!/usr/bin/env bash
# Install the validated Supertonic 3 and headless GrainSpeech voices on RK3588.
set -euo pipefail

root_dir="${TTS_CM5_DIR:-/opt/jetson-tts-worker}"
source_dir="${TTS_CM5_SOURCE_DIR:-$(cd "$(dirname "$0")/.." && pwd)}"
supertonic="$root_dir/models/supertonic3"
grain="$root_dir/models/grainspeech"
supertonic_revision=3cadd1ee6394adea1bd021217a0e650ede09a323
rknn_revision=cb7c3b6ad3f8f77b560aa066d48998828f4613d9
grain_revision=3176e0194f1b7a58c067439642dbdfa9f3c15b44

# The CM5 Python environment already provides NumPy, ONNX Runtime and RKNNLite.
# Build prerequisites on Debian: g++, libutf8proc-dev, nlohmann-json3-dev, curl, git.
command -v g++ >/dev/null
command -v git >/dev/null
command -v curl >/dev/null
mkdir -p "$supertonic/onnx" "$supertonic/rknn" "$supertonic/voices"

download() {
    local url="$1" destination="$2"
    if [ ! -s "$destination" ]; then
        curl --fail --location --retry 2 --silent --show-error "$url" -o "$destination.partial"
        mv "$destination.partial" "$destination"
    fi
}

upstream="https://huggingface.co/Supertone/supertonic-3/resolve/$supertonic_revision"
converted="https://huggingface.co/Sail2Dream/supertonic-rknn-rk3588/resolve/$rknn_revision"
for file in tts.json unicode_indexer.json duration_predictor.onnx text_encoder.onnx vector_estimator.onnx vocoder.onnx; do
    download "$upstream/onnx/$file" "$supertonic/onnx/$file"
done
for voice in M1 M2 M3 M4 M5 F1 F2 F3 F4 F5; do
    download "$upstream/voice_styles/$voice.json" "$supertonic/voices/$voice.json"
done
for size in 64 128 256; do
    shape="t${size}_l${size}"
    # Published FP16 vector-estimator exports generated corrupted speech on
    # the tested CM5. Use the original ONNX estimator with the other NPU stages.
    for stage in duration_predictor text_encoder vocoder; do
        file="${stage}_${shape}.rknn"
        download "$converted/models/$shape/$file" "$supertonic/rknn/$file"
    done
done
"$root_dir/.venv/bin/python" "$source_dir/src/prepare/prepare_supertonic_stress.py" "$supertonic"

if [ ! -d "$grain/.git" ]; then
    git clone --no-checkout https://github.com/d4rkmen/talktome.git "$grain"
fi
git -C "$grain" checkout --detach "$grain_revision"
g++ -O3 -std=c++17 -fopenmp -I"$grain/src" -I"$grain/third_party/grainspeech" \
    "$source_dir/src/native/grain_stream.cpp" "$grain/src/engine.cpp" "$grain/src/grainspeech_frontend.cpp" \
    "$grain/src/uk_stress.cpp" "$grain/src/stress_model.cpp" "$grain/src/ukrainian_text.cpp" \
    "$grain/src/english_text.cpp" "$grain/src/emoji_text.cpp" "$grain/src/speech_text.cpp" \
    "$grain/src/ui_text.cpp" -lutf8proc -o "$grain/grain_stream"
printf 'Supertonic 3 and GrainSpeech installed. Restart jetson-tts-cm5 when idle.\n'
