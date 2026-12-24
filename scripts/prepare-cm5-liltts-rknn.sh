#!/usr/bin/env bash
# Stage the lilTTS ONNX model + RKNN compiler venv on the CM5 (RK3588).
# Mirrors scripts/prepare-cm5-holos.sh: model files and the pinned inference
# code under quality-lab/liltts/, compiler venv at quality-lab/liltts/compile312
# (rknn-toolkit2 2.5.0 + onnxsim + numpy 1.26.4, same pins as the Holos one).
# Run on the CM5: bash scripts/prepare-cm5-liltts-rknn.sh
set -euo pipefail

root_dir="${TTS_CM5_DIR:-/opt/jetson-tts-worker}"
work="$root_dir/quality-lab/liltts"
compiler="$work/compile312"
worker="$root_dir/.venv/bin/python"
revision=b90c3b40bf8aa8c42d68a0ba4537e8d06c985d84    # HF skypro1111/liltts, web subfolder
liltts_rev=d8733ce1f804728e520334f62e468b21a3ba8883  # GitHub skypro1111/liltts inference code

mkdir -p "$work"

# Model files: prepare.py's liltts target (HF skypro1111/liltts, web subfolder,
# pinned revision). sha256 pinned from the verified local .cache copies.
fetch() {
    local file="$1" expected="$2" target="$work/$1"
    local cached="$root_dir/source/.cache/models/liltts/$file"
    if [ -s "$target" ] && echo "$expected  $target" | sha256sum -c - >/dev/null 2>&1; then
        return 0
    fi
    if [ -s "$cached" ] && echo "$expected  $cached" | sha256sum -c - >/dev/null 2>&1; then
        cp "$cached" "$target"
        return 0
    fi
    curl --fail --location --retry 3 --silent --show-error \
        "https://huggingface.co/skypro1111/liltts/resolve/$revision/web/$file" \
        -o "$target.partial"
    mv "$target.partial" "$target"
    echo "$expected  $target" | sha256sum -c -
}
fetch model.onnx 8f78004735d0f3f1d068b3f2dfcdc881b2191f4e38458f06c66c176fee5ea05d
fetch config.json d8e462cefd39566ed92d1805d5f7b6e365f4f9d7c73ca25bdc2c71ead62c65a3
fetch stress.bin.gz 49c4f452e063183c12859caf546d447ddd9268a83146a974c0f2205858cd3e39

# Inference code (phonemize / stress_lite) at the pinned GitHub revision.
if [ ! -d "$work/liltts-src/.git" ]; then
    cached_src="$root_dir/source/.cache/liltts"
    if [ -d "$cached_src/.git" ] && [ "$(git -C "$cached_src" rev-parse HEAD)" = "$liltts_rev" ]; then
        cp -a "$cached_src" "$work/liltts-src"
    else
        git clone --no-checkout https://github.com/skypro1111/liltts.git "$work/liltts-src"
        git -C "$work/liltts-src" checkout --detach "$liltts_rev"
    fi
fi
[ "$(git -C "$work/liltts-src" rev-parse HEAD)" = "$liltts_rev" ]

# Compiler venv (same pins as prepare-cm5-holos.sh).
if [ ! -x "$compiler/bin/python" ]; then
    "$worker" -m venv "$compiler"
fi
"$compiler/bin/pip" install 'numpy==1.26.4' 'ml_dtypes==0.5.4' \
    'rknn-toolkit2==2.5.0' 'onnxsim==0.9.0'

printf 'lilTTS RKNN staging ready at %s (model.onnx + config.json + stress.bin.gz + liltts-src + compile312).\n' "$work"
