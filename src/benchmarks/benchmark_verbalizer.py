"""Golden-set evidence for the Ukrainian verbalizer stage (lilnormalizer-uk).

Runs a curated set of Ukrainian cases (years, ordinals, floats, dates, times,
currency, digit runs, percent, temperature, ...) through (a) the raw stress
chain (verbalizer off) and (b) the full chain (verbalizer on), records
before/after text plus per-case and total latency, and writes JSON + README
under results/verbalizer/ (script-created; never hand-edit it — see
docs/rules/benchmarking.md). Each case's expected reading lives in a comment on
its line; the check is a soft "output contains the expected words" recorded in
the JSON for review, not a hard failure — the model may phrase differently.

Usage (from the repo root, after: python src/prepare/prepare.py lilnormalizer):
    python src/benchmarks/benchmark_verbalizer.py
    python src/benchmarks/benchmark_verbalizer.py --output results/verbalizer/my-host
"""
import argparse
import json
import platform
import sys
import time
from importlib.metadata import version
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repository root

from src.engines.ukrainian_stress import (ACUTE, UkrainianFrontEnd, Verbalizer,
                                          build_verbalizer_from_env, strip_marks,
                                          verbalizer_model_dir)

# Golden set: Ukrainian front-end cases with the expected reading as a comment.
# "expected" words are matched (casefolded, stress marks stripped) as substrings
# of the full-chain output; an empty expected list only checks digits_removed.
GOLDEN = [
    # "тисяча дев'ятсот вісімдесят п'ять" (year with declension context);
    # expected words are stems — they must also match inflected forms ("п'ятому")
    {"id": "year", "text": "У 1985 році він закінчив школу.", "expected": ["тисяч", "дев'ятсот", "вісімдесят", "п'ят"]},
    # "на двадцять першому поверсі" (ordinal + locative)
    {"id": "ordinal", "text": "Квартира на 21-му поверсі.", "expected": ["двадцять", "перш"]},
    # "дві цілих п'ять десятих" or "два з половиною" (comma decimal)
    {"id": "float-comma", "text": "Зразок важив 2,5 кілограма.", "expected": ["п'ять"]},
    # same number with a dot decimal separator
    {"id": "float-dot", "text": "Значення дорівнює 2.5 метра.", "expected": ["п'ять"]},
    # "дванадцятого березня дві тисячі двадцятого" (dotted date)
    {"id": "date-dotted", "text": "Договір підписано 12.03.2020.", "expected": ["березня", "двадцят"]},
    # "третього жовтня" (date with month name)
    {"id": "date-month", "text": "3 жовтня ми вирушаємо в похід.", "expected": ["жовтня"]},
    # "вісімнадцята тридцять" (24-hour clock time)
    {"id": "time", "text": "О 18:30 ми зустрічаємося біля входу.", "expected": ["вісімнадцят", "тридцят"]},
    # "триста п'ятдесят гривень"
    {"id": "currency-uah", "text": "Квиток коштує 350 ₴.", "expected": ["триста", "п'ятдесят", "грив"]},
    # "сто доларів"
    {"id": "currency-usd", "text": "Це коштує $100.", "expected": ["сто", "долар"]},
    # digit-by-digit run (tracking/party code)
    {"id": "digit-run", "text": "Код партії 45-07-21.", "expected": []},
    # "п'ятдесят відсотків"
    {"id": "percent", "text": "50% мешканців підтримали.", "expected": ["п'ятдесят", "відсотк"]},
    # "мінус десять градусів"
    {"id": "temperature", "text": "Вночі було -10°C.", "expected": ["мінус", "десять", "градус"]},
    # digit-by-digit phone number
    {"id": "phone", "text": "Телефонуйте +380 67 123 45 67.", "expected": []},
    # "в дев'яностих роках" (decade)
    {"id": "decade", "text": "Це було в 1990-х роках.", "expected": ["дев'яност"]},
    # "розділ четвертий" (ordinal reading of a numbered section)
    {"id": "section", "text": "Читай розділ 4.", "expected": ["четверт"]},
    # "номер сорок два"
    {"id": "number-sign", "text": "Замовлення №42 надійшло вранці.", "expected": ["сорок", "два"]},
    # "один мільйон двісті тисяч"
    {"id": "big-number", "text": "Місто налічує 1 200 000 мешканців.", "expected": ["мільйон"]},
    # "дев'ятнадцятому столітті" (roman numeral)
    {"id": "roman", "text": "У XIX столітті почалася індустріалізація.", "expected": ["дев'ятнадцят"]},
    # "пів літра" or "нуль цілих п'ять десятих" (fraction)
    {"id": "fraction", "text": "Він випив 0,5 літра води.", "expected": ["п'ять"]},
    # "вісімнадцяти двадцяти градусах" (range)
    {"id": "range", "text": "Тримайте температуру в межах 18–22 градуси.", "expected": ["вісімнадцят", "двадцят"]},
    # negative control: plain prose must stay byte-identical (clean FPR)
    {"id": "clean-negative", "text": "Це звичайне речення без жодної цифри.", "expected": [], "must_remain": True},
]

APOSTROPHES = str.maketrans({"’": "'", "ʼ": "'", "`": "'", "'": "'"})


def canon(text):
    """Casefolded text without stress marks and with one apostrophe character."""
    return strip_marks(text).casefold().translate(APOSTROPHES)


def environment(threads):
    info = {"host": platform.node(), "python": platform.python_version(),
            "platform": platform.platform(), "machine": platform.machine(), "threads": threads}
    for package in ("onnxruntime", "numpy", "lilstressor-uk", "ukrainian-word-stress"):
        try:
            info[package] = version(package)
        except Exception:
            info[package] = None
    return info


def model_info(verbalizer, model_dir):
    from src.prepare.prepare import LILNORMALIZER_FILES, LILNORMALIZER_REV
    return {"repo": "skypro1111/lilnormalizer-uk", "revision": LILNORMALIZER_REV,
            "dir": str(model_dir), "files": LILNORMALIZER_FILES,
            "params": verbalizer.config.get("params"), "version": verbalizer.config.get("version")}


def run_chains(cases, raw, full):
    """Per-case before/after text and latency for both chains, plus totals."""
    results = []
    warmup = "Прогрів 42."  # not part of the golden set: warms the ONNX path and caches
    raw.annotate(warmup)
    full.annotate(warmup)
    for case in cases:
        entry = {"id": case["id"], "input": case["text"], "expected": case["expected"]}
        started = time.perf_counter()
        entry["raw_chain"] = {"output": raw.annotate(case["text"]),
                              "ms": round((time.perf_counter() - started) * 1000, 2)}
        started = time.perf_counter()
        entry["full_chain"] = {"output": full.annotate(case["text"]),
                               "ms": round((time.perf_counter() - started) * 1000, 2)}
        entry["full_chain"]["verbalizer_ms"] = full.stats.get("verbalizer_ms")
        # Soft expected-words check on the verbalized words (before stress marks
        # could shift spelling, marks are stripped and apostrophes unified).
        output = canon(entry["full_chain"]["output"])
        found = [word for word in case["expected"] if canon(word) in output]
        entry["expected_found"] = found
        entry["expected_missing"] = [word for word in case["expected"] if word not in found]
        entry["expected_match"] = not entry["expected_missing"]
        entry["digits_removed"] = not any(ch.isdigit() for ch in entry["full_chain"]["output"])
        if case.get("must_remain"):
            # the verbalizer must not alter a plain sentence: the full chain has to
            # produce exactly what the raw (verbalizer-off) chain produces
            entry["unchanged"] = entry["full_chain"]["output"] == entry["raw_chain"]["output"]
        results.append(entry)
    totals = {"cases": len(results),
              "expected_matched": sum(1 for entry in results if entry["expected_match"]),
              "digits_removed": sum(1 for entry in results if entry["digits_removed"]),
              "raw_chain_ms": round(sum(entry["raw_chain"]["ms"] for entry in results), 2),
              "full_chain_ms": round(sum(entry["full_chain"]["ms"] for entry in results), 2),
              "verbalizer_ms": round(sum(entry["full_chain"].get("verbalizer_ms") or 0 for entry in results), 2)}
    return results, totals


def write_readme(out, summary):
    env = summary["environment"]
    model = summary["model"]
    lines = [f"# Verbalizer golden set — {env['host']}", "",
             "Generated by `src/benchmarks/benchmark_verbalizer.py` — do not hand-edit.", "",
             f"- Python {env['python']} on {env['platform']} ({env['machine']}), threads={env['threads']}",
             f"- onnxruntime {env['onnxruntime']}, numpy {env['numpy']}, "
             f"lilstressor-uk {env['lilstressor-uk']}, ukrainian-word-stress {env['ukrainian-word-stress']}",
             f"- Model: [{model['repo']}](https://huggingface.co/{model['repo']}) "
             f"`{model['revision']}` ({model.get('version')}), dir `{model['dir']}`", "",
             f"**{summary['totals']['expected_matched']}/{summary['totals']['cases']} cases matched "
             f"their expected words; digits removed in {summary['totals']['digits_removed']}.**", "",
             "| case | input | match | raw ms | full ms | verbalizer ms |", "| --- | --- | --- | ---: | ---: | ---: |"]
    for entry in summary["cases"]:
        mark = "ok" if entry["expected_match"] else "MISS"
        lines.append(f"| {entry['id']} | {entry['input']} | {mark} | {entry['raw_chain']['ms']} | "
                     f"{entry['full_chain']['ms']} | {entry['full_chain'].get('verbalizer_ms')} |")
    lines += ["", "## Case outputs (full chain, stress-marked)", ""]
    for entry in summary["cases"]:
        status = "" if entry["expected_match"] else f" — missing: {', '.join(entry['expected_missing'])}"
        lines.append(f"- **{entry['id']}**{status}")
        lines.append(f"  - raw: `{entry['raw_chain']['output']}`")
        lines.append(f"  - full: `{entry['full_chain']['output']}`")
    (out / "README.md").write_text("\n".join(lines), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("results/verbalizer"),
                        help="Evidence directory (default results/verbalizer)")
    parser.add_argument("--model-dir", type=Path, help="lilnormalizer-uk model directory override")
    parser.add_argument("--threads", type=int, default=1)
    args = parser.parse_args()

    try:
        from ukrainian_word_stress import Stressifier
        dictionary = Stressifier(stress_symbol=ACUTE, on_ambiguity="skip", disambiguation="dictionary")
    except ImportError:
        dictionary = None
        print("ukrainian-word-stress unavailable; stress stage limited to overrides", flush=True)
    raw = UkrainianFrontEnd(dictionary=dictionary)
    verbalizer = build_verbalizer_from_env(threads=args.threads) if not args.model_dir \
        else Verbalizer(args.model_dir, threads=args.threads)
    if verbalizer is None:
        parser.error("verbalizer unavailable; run: python src/prepare/prepare.py lilnormalizer "
                     "(or pass --model-dir)")
    full = UkrainianFrontEnd(dictionary=dictionary, verbalizer=verbalizer)

    cases, totals = run_chains(GOLDEN, raw, full)
    summary = {"environment": environment(args.threads),
               "model": model_info(verbalizer, args.model_dir or verbalizer_model_dir()),
               "totals": totals, "cases": cases}
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                              encoding="utf-8")
    write_readme(args.output, summary)
    print(f"Wrote {args.output / 'summary.json'} and README.md")
    print(f"Expected-word matches: {totals['expected_matched']}/{totals['cases']}; "
          f"raw chain {totals['raw_chain_ms']} ms vs full chain {totals['full_chain_ms']} ms "
          f"(verbalizer {totals['verbalizer_ms']} ms)")


if __name__ == "__main__":
    main()
