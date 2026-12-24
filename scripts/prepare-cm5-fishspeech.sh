#!/usr/bin/env bash
# Prepare the fish-speech-uk batch-lane sidecar on the CM5 host: the ~/fish-venv
# virtualenv (torch CPU wheels + the fish-speech v1.5.0 inference dependencies),
# the upstream fishaudio/fish-speech v1.5.0 checkout that provides the inference
# modules, the sha256-pinned skypro1111/fish-speech-1.5-ukrainian checkpoint
# (model.pth + VQGAN generator — FULL merged weights, no base download or LoRA
# merge), and the reference voice prompt (wav + transcript) the sidecar
# conditions on — a real reference utterance is REQUIRED, random timbre stops
# after ~6 tokens (recorded in the spike, results/fishspeech/README.md).
#
# The sidecar runs on the HOST as the fish-speech-sidecar systemd unit
# (~/fish-venv/bin/python <repo>/src/cluster/fishspeech_sidecar.py), not in a
# container: the spike measured the inference on host Python. Hard-won spike
# constraints baked in below: fp32 only, 4 big-core threads, 256-token VQGAN
# decode chunks, 44100 Hz output.
#
# Usage: scripts/prepare-cm5-fishspeech.sh
# Env overrides: FISH_VENV, FISH_REPO, FISH_CHECKPOINT, FISH_REFERENCE_WAV,
# FISH_REFERENCE_TEXT (the reference sources default to the repo's committed
# mova-tts spike evidence: the tetiana-preset render of the war-prologue
# fixture, which is exactly the prompt the spike measured with).
set -euo pipefail

venv="${FISH_VENV:-$HOME/fish-venv}"
fish_repo="${FISH_REPO:-$HOME/fish-speech}"
checkpoint="${FISH_CHECKPOINT:-$HOME/fish-models/ukrainian}"
fish_tag=v1.5.0
model_revision=84ebaf1dfb3309a59d69def2eb51f88a8cf2e45e
# sha256 of the spike-measured weights (results/fishspeech/rtf-cm5.json).
model_sha256=2e3ee057595d0e6f9600bb8e3a2f78c1f031b80ad3c2d097585793f70fb056f9
vqgan_sha256=01b81dbf753224a156c3fe139b88bf0b9a0f54b11bee864f95e66511c3ccd754
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
reference_wav_source="${FISH_REFERENCE_WAV:-$repo_root/results/mova-tts/war-prologue-repeat.wav}"
reference_text_source="${FISH_REFERENCE_TEXT:-$repo_root/results/direction-benchmark/fixtures/war-prologue.txt}"
reference_wav_sha256=042192fd60ee2a99a66457e7d78169a9ac641add97b5890e5f2ccb2e79d86984

command -v curl >/dev/null
command -v sha256sum >/dev/null
command -v git >/dev/null
command -v python3 >/dev/null

# 1. venv + torch CPU wheels. The PyPI aarch64 wheel is CUDA-enabled and drags
#    gigabytes of NVIDIA libs this host never uses; the CPU index wheel is what
#    the spike measured (torch 2.16.0+cpu, fp32, 4 threads).
if [ ! -x "$venv/bin/python" ]; then
    python3 -m venv "$venv"
fi
"$venv/bin/pip" install --upgrade pip
"$venv/bin/pip" install torch==2.16.0 torchaudio==2.11.1 \
    --index-url https://download.pytorch.org/whl/cpu

# 2. fish-speech inference dependencies, minus the GPU/training/UI/ASR bits
#    (gradio, wandb, tensorboard, grpcio, kui, uvicorn, pyaudio, faster_whisper,
#    funasr, modelscope, opencc, silero-vad, datasets). Versions the spike
#    recorded are pinned to exactly those; the rest follow the upstream
#    v1.5.0 pyproject pins where it pins them.
"$venv/bin/pip" install \
    numpy==2.5.5 transformers==5.27.1 tiktoken==0.14.0 soundfile==0.14.0 \
    hydra-core==1.3.8 lightning==2.6.6 \
    loguru tqdm click einops librosa resampy natsort rich pyrootutils \
    loralib vector-quantize-pytorch==1.14.24 "einx[torch]==0.2.2" \
    pydantic==2.9.2 cachetools ormsgpack zstandard pydub

# 3. upstream inference code (shallow clone at the tagged release).
if [ ! -d "$fish_repo/.git" ]; then
    git clone --depth 1 --branch "$fish_tag" \
        https://github.com/fishaudio/fish-speech "$fish_repo"
fi

# 4. checkpoint: full merged weights, sha256-pinned, pinned HF revision.
mkdir -p "$checkpoint"
for file in config.json special_tokens.json tokenizer.tiktoken \
            model.pth firefly-gan-vq-fsq-8x1024-21hz-generator.pth; do
    if [ ! -s "$checkpoint/$file" ]; then
        curl --fail --location --retry 3 --silent --show-error \
            "https://huggingface.co/skypro1111/fish-speech-1.5-ukrainian/resolve/$model_revision/$file" \
            -o "$checkpoint/$file.partial"
        mv "$checkpoint/$file.partial" "$checkpoint/$file"
    fi
done
echo "$model_sha256  $checkpoint/model.pth" | sha256sum -c -
echo "$vqgan_sha256  $checkpoint/firefly-gan-vq-fsq-8x1024-21hz-generator.pth" | sha256sum -c -

# 5. reference voice prompt (wav + transcript) staged next to the weights.
cp "$reference_wav_source" "$checkpoint/reference.wav"
cp "$reference_text_source" "$checkpoint/reference.txt"
echo "$reference_wav_sha256  $checkpoint/reference.wav" | sha256sum -c -

# 6. verify inside the venv: the inference modules import and both weights
#    load (sequentially, so this check fits the 8 GB board; the sidecar itself
#    loads the VQGAN first and then the LLaMA, both resident).
FISH_REPO="$fish_repo" FISH_CHECKPOINT="$checkpoint" "$venv/bin/python" - <<'PY'
import gc
import os
import sys

sys.path.insert(0, os.environ["FISH_REPO"])
import torch

torch.set_num_threads(4)
checkpoint = os.environ["FISH_CHECKPOINT"]

from tools.llama.generate import load_model as load_llama
from tools.vqgan.inference import load_model as load_vqgan

vqgan = load_vqgan("firefly_gan_vq", os.path.join(
    checkpoint, "firefly-gan-vq-fsq-8x1024-21hz-generator.pth"), device="cpu")
print("vqgan ok, sample rate", int(vqgan.spec_transform.sample_rate))
del vqgan
gc.collect()

model, _ = load_llama(checkpoint, "cpu", torch.float32)
with torch.device("cpu"):
    model.setup_caches(max_batch_size=1, max_seq_len=model.config.max_seq_len,
                       dtype=next(model.parameters()).dtype)
print("llama ok, max_seq_len", model.config.max_seq_len)
print("fish-speech venv verification passed")
PY

echo "fish-speech sidecar host ready: venv $venv, repo $fish_repo, checkpoint $checkpoint"
echo "Install the fish-speech-sidecar systemd unit (ExecStart=$venv/bin/python"
echo "\$repo/src/cluster/fishspeech_sidecar.py, Environment FISH_TTS_TOKEN>=32 chars)"
echo "and the fishspeech_control.py helper unit (FISH_CONTROL_TOKEN, port 8311)."
