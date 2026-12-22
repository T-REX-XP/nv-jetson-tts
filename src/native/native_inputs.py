"""Prepare real liltts input tensors for the JetPack 4 native runtime probe."""

import argparse
import gzip
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repository root

from src.benchmarks.benchmark import CACHE, MODELS, PROMPTS
from liltts import stress_lite
from liltts.text import phonemize

stress_lite.install(gzip.decompress((MODELS / "liltts" / "stress.bin.gz").read_bytes()))
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("output", nargs="?", type=Path, default=CACHE / "inputs.txt")
parser.add_argument("--first-sentences", action="store_true", help="Test the first phrase of split announcements")
args = parser.parse_args()
output = args.output
prompts = {"alert-first": ["Увага!"], "status-first": ["Доброго ранку!"]} if args.first_sentences else PROMPTS
with output.open("w", encoding="ascii") as handle:
    for label, texts in prompts.items():
        for index, text in enumerate(texts):
            name = label if len(texts) == 1 else f"{label}-{index + 1}"
            phones = phonemize(text)
            handle.write(f"{name} {len(phones.ids)}\n")
            handle.write(" ".join(map(str, phones.ids)) + "\n")
            handle.write(" ".join(map(str, phones.stress)) + "\n")
print(f"Wrote {output}")
