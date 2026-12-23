"""Fetch the exact public checkpoints and upstream inference code used by the benchmark."""

import argparse
import hashlib
import os
import subprocess
import urllib.request
from pathlib import Path


CACHE = Path(__file__).resolve().parents[2] / ".cache"  # repository root
LILTTS_REV = "d8733ce1f804728e520334f62e468b21a3ba8883"
HOLOS_REV = "86c5b32cbb217ca030a15f8331f36ea9b85ff7d5"
MODELS = {
    "liltts": (
        "skypro1111/liltts", "b90c3b40bf8aa8c42d68a0ba4537e8d06c985d84", "web",
        ["model.onnx", "config.json", "stress.bin.gz"],
    ),
    "holos-int8": (
        "patriotyk/HolosTTS", "5d40fbaa99e55ebd3359a161bc86728ffdbd5c5f", "onnx-int8",
        ["holos_onnx.json", "voices.npz", "encoder.onnx", "prosody.onnx",
         "decoder.onnx", "source.onnx", "decoder_window.onnx"],
    ),
    "holos-fp32": (
        "patriotyk/HolosTTS", "5d40fbaa99e55ebd3359a161bc86728ffdbd5c5f", "onnx",
        ["holos_onnx.json", "voices.npz", "encoder.onnx", "prosody.onnx",
         "decoder.onnx", "source.onnx", "decoder_window.onnx"],
    ),
}
PIPER_REV = "97f2183611472245675bc257b5849a85ad0e853e"
HOLOS_VOICE_PACK_REV = "0cb7c4ede75a251b2983d5848ed6b51f128c78a1"
LILSTRESSOR_REV = "9c73870bb46ca8ffc541f27892873f920bb24303"
LILSTRESSOR_SHA256 = "7dc60839f67c7eb583308b5f3f0ae0d00f730a4925e2b3541a1cd78021944ce5"
LILNORMALIZER_REV = "fa5345a614b4890d93d2b7f4baccee70e0c00fa0"  # skypro1111/lilnormalizer-uk v10
LILNORMALIZER_FILES = ["config.json", "encoder.onnx", "spans.onnx", "decoder_step.onnx"]
LILNORMALIZER_SHA256 = {
    "config.json": "8bca21bebd766f279b5edb1691bc248bb3a0ef31bf1b3f1ad99cd8155efa7f37",
    "encoder.onnx": "ce64438b278cc0bb745a3e7294ddb5daf6236dbc891527edfc6a0e325e173225",
    "spans.onnx": "447a027a4ffcc0cc4ba1e1eb218550be28d2ebab964037d6a6fba1082d6f31d3",
    "decoder_step.onnx": "5c4f856b6ab6d6bb4f9ee4df46366349b077bbdbc254fb11fd18a910dd7658ea",
}
PIPER_VOICES = ["uk/uk_UA/lada/x_low/uk_UA-lada-x_low", "uk/uk_UA/ukrainian_tts/medium/uk_UA-ukrainian_tts-medium",
                "en/en_US/lessac/medium/en_US-lessac-medium"]


def checkout(name, url, revision):
    path = CACHE / name
    if not path.exists():
        subprocess.run(["git", "clone", "--no-checkout", url, str(path)], check=True)
    subprocess.run(["git", "-C", str(path), "checkout", "--detach", revision], check=True)


def download(repository, revision, remote, destination):
    if destination.exists():
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".part")
    url = f"https://huggingface.co/{repository}/resolve/{revision}/{remote}"
    print(f"Downloading {destination.name}", flush=True)
    urllib.request.urlretrieve(url, temporary)
    temporary.replace(destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", nargs="*", metavar="MODEL",
                        help="liltts, piper, holos-int8, holos-fp32, lilstressor or lilnormalizer (default: first three)")
    args = parser.parse_args()
    chosen = args.models or ["liltts", "piper", "holos-int8"]
    invalid = set(chosen) - {*MODELS, "piper", "lilstressor", "lilnormalizer"}
    if invalid:
        parser.error(f"Unknown models: {', '.join(sorted(invalid))}")
    CACHE.mkdir(exist_ok=True)
    # The lightweight Ukrainian normalizer is shared across the benchmark.
    checkout("liltts", "https://github.com/skypro1111/liltts.git", LILTTS_REV)
    wanted = set(chosen) | {"liltts"}
    if wanted.intersection({"holos-int8", "holos-fp32"}):
        checkout("holos", "https://github.com/patriotyk/HolosTTS.git", HOLOS_REV)
    for model in sorted(wanted):
        if model == "piper":
            for voice in PIPER_VOICES:
                for suffix in (".onnx", ".onnx.json"):
                    download("rhasspy/piper-voices", PIPER_REV, f"{voice}{suffix}",
                             CACHE / "models" / "piper" / (Path(voice).name + suffix))
            continue
        if model == "lilstressor":
            target = CACHE / "models" / "lilstressor-uk"
            download("skypro1111/lilstressor-uk", LILSTRESSOR_REV, "config.json", target / "config.json")
            download("skypro1111/lilstressor-uk", LILSTRESSOR_REV, "model.onnx", target / "model.onnx")
            digest = hashlib.sha256((target / "model.onnx").read_bytes()).hexdigest()
            if digest != LILSTRESSOR_SHA256:
                raise ValueError(f"lilstressor model.onnx sha256 mismatch: {digest}")
            continue
        if model == "lilnormalizer":
            configured = os.environ.get("TTS_LILNORMALIZER_DIR", "").strip()
            target = Path(configured) if configured else CACHE / "models" / "lilnormalizer-uk"
            for name in LILNORMALIZER_FILES:  # the card's onnx/ subfolder, flattened
                download("skypro1111/lilnormalizer-uk", LILNORMALIZER_REV, f"onnx/{name}", target / name)
            for name, expected in LILNORMALIZER_SHA256.items():
                digest = hashlib.sha256((target / name).read_bytes()).hexdigest()
                if digest != expected:
                    raise ValueError(f"lilnormalizer {name} sha256 mismatch: {digest}")
            continue
        repository, revision, folder, files = MODELS[model]
        for file in files:
            download(repository, revision, f"{folder}/{file}", CACHE / "models" / model / file)
        if model == "holos-int8":
            import json
            import numpy as np
            folder_path = CACHE / "models" / model
            pack = folder_path / "studio-voices.npz"
            names_file = folder_path / "studio-names.json"
            download("datasets/Morkon/holos-voices-uk-cc0", HOLOS_VOICE_PACK_REV, "onnx-int8/voices.npz", pack)
            download("datasets/Morkon/holos-voices-uk-cc0", HOLOS_VOICE_PACK_REV, "names.json", names_file)
            names = {voice["name"]: voice["id"] for voice in json.loads(names_file.read_text(encoding="utf-8"))["voices"]}
            with np.load(pack, allow_pickle=False) as data:
                ids = [names[name] for name in data["names"].tolist()]
                np.savez(folder_path / "studio-voices-ids.npz", names=np.array(ids), values=data["values"])


if __name__ == "__main__":
    main()
