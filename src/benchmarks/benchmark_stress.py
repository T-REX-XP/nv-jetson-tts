"""Benchmark the Ukrainian stress front-end providers on real book text.

Measures latency, coverage, heteronym accuracy against a gold-labeled fixture
and cross-provider agreement for the dictionary / neural / chain / naholos
modes of src/engines/ukrainian_stress.py. Writes JSON + Markdown evidence
under results/ (see docs/rules/benchmarking.md); never hand-edit the output.

Usage (from the repo root):
    python src/benchmarks/benchmark_stress.py --out results/stress-benchmark/my-host
    python src/benchmarks/benchmark_stress.py --out /tmp/bench --modes neural,chain \
        --neural-dir .cache/models/lilstressor-uk --stress-dir models/supertonic3/stress
"""
import argparse
import json
import platform
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repository root

from src.engines.ukrainian_stress import (ACUTE, WORD, NeuralStress, UkrainianFrontEnd,
                                          mark_positions, normalize_marks, strip_marks)

SENTENCE = re.compile(r"(?<=[.!?…])\s+|\n+")
ROOT = Path(__file__).resolve().parents[2]


def marked_forms(text):
    """[(plain, marked)] per word; marks normalized to the combining acute."""
    forms = []
    for match in WORD.finditer(text):
        word = match.group()
        forms.append((strip_marks(word), normalize_marks(word)))
    return forms


def accuracy(gold_text, output_text):
    """Fraction of gold-marked words marked on the same vowel; plus over-marking."""
    gold, out = marked_forms(gold_text), marked_forms(output_text)
    if [g[0] for g in gold] != [o[0] for o in out]:
        return {"error": "word alignment mismatch"}
    gold_marked = [(g, o) for g, o in zip(gold, out) if ACUTE in g[1]]
    correct = sum(1 for g, o in gold_marked if g[1] == o[1])
    over = sum(1 for g, o in zip(gold, out) if ACUTE not in g[1] and ACUTE in o[1])
    return {"gold_marked": len(gold_marked), "correct": correct,
            "accuracy": round(correct / len(gold_marked), 4) if gold_marked else None,
            "over_marked": over}


def coverage(text):
    forms = marked_forms(text)
    marked = sum(1 for _, form in forms if ACUTE in form)
    return {"words": len(forms), "marked": marked,
            "coverage": round(marked / len(forms), 4) if forms else None}


def stress_positions(text):
    """{word occurrence: vowel offset of the mark} for agreement comparison."""
    positions = []
    for match in WORD.finditer(text):
        word = match.group()
        found = mark_positions(normalize_marks(word))
        positions.append(found[0] if found else None)
    return positions


def timed_annotate(frontend, text, runs):
    frontend.annotate(text)  # warmup
    best = None
    for _ in range(runs):
        started = time.perf_counter()
        output = frontend.annotate(text)
        elapsed = (time.perf_counter() - started) * 1000
        best = elapsed if best is None else min(best, elapsed)
    sentences = len([s for s in SENTENCE.split(text) if s.strip()])
    return output, {"ms_best": round(best, 2), "sentences": sentences,
                    "ms_per_sentence": round(best / max(sentences, 1), 2)}


def build_modes(args):
    modes, notes = {}, []
    if args.stress_dir:
        sys.path.insert(0, str(args.stress_dir))
    dictionary = None
    try:
        from ukrainian_word_stress import Stressifier
        dictionary = Stressifier(stress_symbol=ACUTE, on_ambiguity="skip", disambiguation="dictionary")
    except ImportError:
        notes.append("ukrainian-word-stress not importable; dictionary/chain modes limited")
    wanted = set(args.modes.split(","))
    neural = None
    if wanted & {"neural", "chain"}:
        try:
            neural = NeuralStress(args.neural_dir, threads=args.threads)
        except Exception as error:
            notes.append(f"neural unavailable: {error}")
    if "dictionary" in wanted and dictionary is not None:
        modes["dictionary"] = UkrainianFrontEnd(dictionary=dictionary,
                                                overrides_path=args.overrides)
    if "neural" in wanted and neural is not None:
        modes["neural"] = UkrainianFrontEnd(neural=neural)
    if "chain" in wanted and neural is not None:
        modes["chain"] = UkrainianFrontEnd(neural=neural, dictionary=dictionary,
                                           overrides_path=args.overrides)
    if "naholos" in wanted:
        try:
            modes["naholos"] = UkrainianFrontEnd(naholos_mode="hybrid")
        except Exception as error:
            notes.append(f"naholos unavailable: {error}")
    return modes, neural, notes


def environment(threads):
    info = {"host": platform.node(), "python": platform.python_version(),
            "platform": platform.platform(), "machine": platform.machine(), "threads": threads}
    for package in ("onnxruntime", "lilstressor-uk", "ukrainian-word-stress", "naholos"):
        try:
            from importlib.metadata import version
            info[package] = version(package)
        except Exception:
            info[package] = None
    return info


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="Output directory for evidence")
    parser.add_argument("--fixtures", type=Path,
                        default=ROOT / "results" / "stress-benchmark" / "fixtures")
    parser.add_argument("--modes", default="dictionary,neural,chain,naholos")
    parser.add_argument("--neural-dir", type=Path, help="lilstressor-uk model directory")
    parser.add_argument("--stress-dir", type=Path, help="vendored ukrainian_word_stress directory")
    parser.add_argument("--overrides", type=Path, help="JSON {word: marked-form} overrides")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args()

    heteronyms = json.loads((args.fixtures / "heteronyms.json").read_text(encoding="utf-8"))
    plain = {path.stem: path.read_text(encoding="utf-8")
             for path in sorted(args.fixtures.glob("*.txt"))}
    modes, neural, notes = build_modes(args)
    if not modes:
        parser.error("no modes available: " + "; ".join(notes))

    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "samples").mkdir(exist_ok=True)
    summary = {"environment": environment(args.threads), "notes": notes, "fixtures": {}, "modes": {}}

    for name, frontend in modes.items():
        entry = {"heteronyms": [], "plain": {}}
        for case in heteronyms:
            output, timing = timed_annotate(frontend, case["text"], args.runs)
            entry["heteronyms"].append({"text": case["text"], "output": output,
                                        "accuracy": accuracy(case["gold"], output), "timing": timing})
            (args.out / "samples" / f"{name}__heteronym-{heteronyms.index(case)}.txt").write_text(
                output, encoding="utf-8")
        for stem, text in plain.items():
            output, timing = timed_annotate(frontend, text, args.runs)
            entry["plain"][stem] = {"timing": timing, "coverage": coverage(output),
                                    "stats": frontend.stats}
            (args.out / "samples" / f"{name}__{stem}.txt").write_text(output, encoding="utf-8")
        summary["modes"][name] = entry

    # Heteronym accuracy rolled up per mode.
    for name, entry in summary["modes"].items():
        results = [case["accuracy"] for case in entry["heteronyms"] if "accuracy" in case["accuracy"]]
        if results:
            total = sum(r["gold_marked"] for r in results)
            correct = sum(r["correct"] for r in results)
            entry["heteronym_accuracy"] = round(correct / total, 4) if total else None
            entry["heteronym_over_marked"] = sum(r["over_marked"] for r in results)

    # Cross-provider agreement on the largest plain fixture.
    if plain:
        stem = max(plain, key=lambda name: len(plain[name]))
        outputs = {name: (args.out / "samples" / f"{name}__{stem}.txt").read_text(encoding="utf-8")
                   for name in modes}
        positions = {name: stress_positions(text) for name, text in outputs.items()}
        agreement = {}
        names = sorted(positions)
        for i, left in enumerate(names):
            for right in names[i + 1:]:
                pairs = [(a, b) for a, b in zip(positions[left], positions[right]) if a is not None or b is not None]
                same = sum(1 for a, b in pairs if a == b)
                agreement[f"{left} vs {right}"] = round(same / len(pairs), 4) if pairs else None
        summary["agreement"] = {"fixture": stem, "pairs": agreement}

    # Low-confidence neural words for human review.
    if neural is not None and plain:
        stem = max(plain, key=lambda name: len(plain[name]))
        analysis = neural.analyze(plain[stem])
        low = [w for w in analysis["words"] if w["stress_idx"] is not None and w["confidence"] < 0.6]
        summary["low_confidence"] = {"fixture": stem, "threshold": 0.6, "count": len(low),
                                     "words": low[:25]}

    (args.out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    write_readme(args.out, summary, heteronyms)
    print(f"Wrote {args.out}/summary.json and README.md")


def write_readme(out, summary, heteronyms):
    env = summary["environment"]
    lines = [f"# Stress front-end benchmark — {env['host']}", "",
             "Generated by `src/benchmarks/benchmark_stress.py` — do not hand-edit.", "",
             f"- Python {env['python']} on {env['platform']} ({env['machine']}), threads={env['threads']}",
             f"- onnxruntime {env['onnxruntime']}, lilstressor-uk {env['lilstressor-uk']}, "
             f"ukrainian-word-stress {env['ukrainian-word-stress']}, naholos {env['naholos']}", ""]
    if summary["notes"]:
        lines += ["## Notes", ""] + [f"- {note}" for note in summary["notes"]] + [""]
    lines += ["## Heteronym accuracy (gold-labeled fixture)", "",
              "| mode | accuracy | over-marked |", "| --- | --- | --- |"]
    for name, entry in summary["modes"].items():
        lines.append(f"| {name} | {entry.get('heteronym_accuracy')} | {entry.get('heteronym_over_marked')} |")
    lines += ["", "## Latency and coverage (plain fixtures)", "",
              "| mode | fixture | ms/sentence | coverage |", "| --- | --- | --- | --- |"]
    for name, entry in summary["modes"].items():
        for stem, result in entry["plain"].items():
            lines.append(f"| {name} | {stem} | {result['timing']['ms_per_sentence']} | "
                         f"{result['coverage']['coverage']} |")
    if "agreement" in summary:
        lines += ["", f"## Provider agreement ({summary['agreement']['fixture']})", "",
                  "| pair | agreement |", "| --- | --- |"]
        for pair, value in summary["agreement"]["pairs"].items():
            lines.append(f"| {pair} | {value} |")
    if "low_confidence" in summary:
        low = summary["low_confidence"]
        lines += ["", f"## Low-confidence neural words ({low['fixture']}, < {low['threshold']})", "",
                  f"{low['count']} words; first {len(low['words'])}:", ""]
        lines += [f"- {w['surface']} (confidence {w['confidence']})" for w in low["words"]]
    lines += ["", "## Gold fixture", "", f"{len(heteronyms)} sentences in `fixtures/heteronyms.json`.", ""]
    (out / "README.md").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
