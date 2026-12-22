#!/usr/bin/env bash
# Build the verified Holos acoustic + CPU vocoder split on RK3588.
set -euo pipefail

root_dir="${TTS_CM5_DIR:-/opt/jetson-tts-worker}"
source_dir="${TTS_CM5_SOURCE_DIR:-$(cd "$(dirname "$0")/.." && pwd)}"
work="$root_dir/quality-lab/holos"
compiler="$work/compile312"
worker="$root_dir/.venv/bin/python"
destination="$root_dir/models/holos-rknn"
revision=5d40fbaa99e55ebd3359a161bc86728ffdbd5c5f

mkdir -p "$work" "$destination"
"$worker" "$source_dir/src/prepare/prepare.py" holos-int8
if [ ! -x "$compiler/bin/python" ]; then
    "$worker" -m venv "$compiler"
fi
"$compiler/bin/pip" install 'numpy==1.26.4' 'ml_dtypes==0.5.4' \
    'rknn-toolkit2==2.5.0' 'onnxsim==0.9.0'
if ! "$worker" -c 'from ipa_uk import ipa'; then
    site_packages=$("$worker" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')
    "$compiler/bin/pip" install --no-deps --target "$site_packages" \
        'git+https://github.com/patriotyk/ipa-uk.git@3faf05ec50fd4880965b6c76f8e479a4f82117f5'
fi
if [ ! -s "$work/decoder_window.onnx" ]; then
    curl --fail --location --retry 2 \
        "https://huggingface.co/patriotyk/HolosTTS/resolve/$revision/onnx/decoder_window.onnx" \
        -o "$work/decoder_window.onnx.partial"
    mv "$work/decoder_window.onnx.partial" "$work/decoder_window.onnx"
fi
"$compiler/bin/python" "$source_dir/src/prepare/prepare_holos_accelerator.py" \
    "$work/decoder_window.onnx" "$work/decoder_npu80.onnx" --frames 80
"$compiler/bin/python" "$source_dir/src/prepare/split_holos_rknn.py" "$work/decoder_npu80.onnx"
"$compiler/bin/python" "$source_dir/src/prepare/compile_holos_rknn.py" "$work/decoder_npu80.acoustic.onnx"
install -m 644 "$work/decoder_npu80.acoustic.rknn" "$destination/acoustic.rknn"
install -m 644 "$work/decoder_npu80.vocoder.onnx" "$destination/vocoder.onnx"
printf 'Holos RK3588 acoustic network installed. Restart jetson-tts-cm5 when idle.\n'
