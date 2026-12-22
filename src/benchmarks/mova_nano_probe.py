"""Compatibility experiment using a legacy CUDA llama.cpp and the NeuCodec ONNX decoder.

The CLI sampler differs from Mova's official Python sampler. This is a hardware
and codec probe, and its audio is not a production-quality comparison.
"""
import argparse
import gzip
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

import numpy as np
import onnxruntime as ort
from ipa_uk import ipa

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repository root

from src.benchmarks.benchmark import CACHE, MODELS, write_audio
from liltts import stress_lite, ukrainian


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--decode-only", action="store_true", help="Reuse saved speech codes")
    args = parser.parse_args()
    model = MODELS / "mova"
    out = Path("results/studio-nano")
    out.mkdir(parents=True, exist_ok=True)
    binary = CACHE / "llama-nano"
    env = dict(os.environ, LD_LIBRARY_PATH=f"{binary}:/usr/local/cuda/lib64")
    sample = "Привіт! Як твої справи?"
    voice = np.load(model / "voices/tetiana.npz", allow_pickle=False)
    lexicon = stress_lite.install(gzip.decompress((MODELS / "liltts/stress.bin.gz").read_bytes()))
    stress = stress_lite.DictionaryStress(lexicon, stress_symbol="´")
    phones = ipa(stress(ukrainian.normalize(sample).replace("ˈ", "´")))
    reference = "".join(f"<|speech_{int(code)}|>" for code in voice["codes"].reshape(-1))
    prompt = (f"user: Convert the text to speech:<|TEXT_PROMPT_START|>{str(voice['ipa'])} {phones}"
              f"<|TEXT_PROMPT_END|>\nassistant:<|SPEECH_GENERATION_START|>{reference}")
    path = out / "mova-prompt.txt"
    path.write_text(prompt, encoding="utf-8")
    started = time.monotonic()
    command = [str(binary / "llama-cli"), "-m", str(model / "gguf/mova-tts-Q4_K_M.gguf"),
               "-f", str(path.resolve()), "-c", "2048", "-n", "140", "-ngl", "99", "-t", "4",
               "-no-cnv", "--special", "--no-display-prompt", "--seed", "42",
               "--temp", "1.0", "--top-k", "50", "--top-p", "0.8", "--min-p", "0",
               "--repeat-penalty", "1.1", "--no-warmup"]
    if args.decode_only:
        codes = np.load(out / "mova-codes.npy", allow_pickle=False)
        generation_seconds = None
        end_token_seen = False if codes.size == 140 else None
    else:
        with (out / "mova-cli.log").open("w", encoding="utf-8") as log:
            result = subprocess.run(command, env=env, stdout=subprocess.PIPE, stderr=log, text=True, timeout=480)
        generation_seconds = time.monotonic() - started
        generated = result.stdout.split("<|SPEECH_GENERATION_END|>", 1)[0]
        codes = np.asarray([int(n) for n in re.findall(r"<\|speech_(\d+)\|>", generated)], dtype=np.int64)
        if result.returncode or not 1 <= codes.size <= 140:
            raise RuntimeError(f"llama-cli failed ({result.returncode}), speech codes={codes.size}")
        np.save(out / "mova-codes.npy", codes)
        end_token_seen = "<|SPEECH_GENERATION_END|>" in result.stdout
    options = ort.SessionOptions()
    options.intra_op_num_threads = 4
    options.inter_op_num_threads = 1
    started = time.monotonic()
    session = ort.InferenceSession(str(model / "neucodec-decoder.onnx"), sess_options=options,
                                   providers=["CPUExecutionProvider"])
    load_seconds = time.monotonic() - started
    input_meta = session.get_inputs()[0]
    layout = [1] * (len(input_meta.shape) - 1) + [-1]
    started = time.monotonic()
    dtype = np.int32 if input_meta.type == "tensor(int32)" else np.int64
    audio = session.run(None, {input_meta.name: codes.astype(dtype).reshape(layout)})[0].reshape(-1)
    decoder_seconds = time.monotonic() - started
    if not audio.size or not np.isfinite(audio).all() or np.max(np.abs(audio)) < 1e-5:
        raise RuntimeError("Decoder produced invalid audio")
    write_audio(out / "mova-legacy-cuda-sample.wav", audio, 24000)
    log = (out / "mova-cli.log").read_text(encoding="utf-8")
    timing = re.search(r"^.*context_print:\s+eval time\s+=\s+([\d.,]+) ms\s+/\s+(\d+) runs", log, re.M)
    token_rate = int(timing[2]) / (float(timing[1].replace(",", ".")) / 1000) if timing else None
    report = {"sample": sample, "ipa": phones, "speech_codes": int(codes.size),
              "end_token_seen": end_token_seen, "gpu_tokens_per_second": token_rate,
              "generation_seconds_including_model_load": generation_seconds,
              "decoder_load_seconds": load_seconds, "decoder_seconds": decoder_seconds,
              "audio_seconds": audio.size / 24000, "generator": "llama.cpp b5050 CUDA",
              "decoder": "NeuCodec ONNX CPU", "decoder_input": str(input_meta.shape),
              "sampling": "legacy llama.cpp CLI, not official Mova Python sampler"}
    (out / "mova-legacy-cuda-sample.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
