"""Benchmark automatic cast mapping against the legacy round-robin assignment.

Runs the same fixture book through plan_book with the registry-based casting
and replays the pre-registry round-robin algorithm for comparison, then writes
a JSON report under results/voice-mapping/. Character genders come from the
same inference the mapper uses, so the report shows exactly which assignments
match the inferred gender on each node inventory.

    python src/benchmarks/benchmark_voice_mapping.py
    python src/benchmarks/benchmark_voice_mapping.py --fixture book.json --output report.json
"""

import argparse
import collections
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repository root

from src.books.book_direction import plan_book  # noqa: E402
from src.books.voice_registry import HARD_GENDER_CONFIDENCE, load_catalog  # noqa: E402

SCENARIOS = {
    "cm5": {
        "engines": ["supertonic-rknn-v3", "supertonic-cm5-v3",
                    "grainspeech-cm5-native", "holos-rknn-acoustic"],
        "supertonic": True,
    },
    "jetson": {
        "engines": ["liltts-gpu", "liltts-cpu", "piper-lada", "piper-medium",
                    "piper-english", "holos-int8", "holos-cuda"],
        "supertonic": False,
    },
}


def legacy_assignments(counts, remote):
    """The pre-registry round-robin algorithm, replayed for comparison."""
    voices = [("liltts-gpu", "Boyd"), ("liltts-gpu", "Siren")]
    voices += [("supertonic-rknn-v3", voice) for voice in
               ("F1", "M2", "F2", "M3", "F3", "M4", "F4", "M5", "F5")] if remote else []
    assignments = {"Narrator": ("supertonic-rknn-v3", "M1") if remote else ("liltts-gpu", "Siren")}
    characters = [name for name, _ in counts.most_common() if name != "Narrator"]
    for index, name in enumerate(characters):
        assignments[name] = voices[index % len(voices)]
    return assignments


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path,
                        default=Path("results/voice-mapping/fixtures/sample-book.json"))
    parser.add_argument("--output", type=Path,
                        default=Path("results/voice-mapping/cast-mapping.json"))
    args = parser.parse_args()

    fixture = json.loads(args.fixture.read_text(encoding="utf-8"))
    genders = {(row["engine"], row["voice"]): row["gender"]
               for row in load_catalog()["voices"]}
    report = {"fixture": str(args.fixture), "scenarios": {}}
    for name, scenario in SCENARIOS.items():
        book = {"chapters": fixture["chapters"], **scenario}
        plan = plan_book(book)
        counts = collections.Counter(piece["speaker"] for chapter in plan["chapters"]
                                     for piece in chapter["clips"])
        legacy = legacy_assignments(counts, scenario["supertonic"])
        rows = []
        for entry in plan["cast"]:
            character = entry["name"]
            inferred = entry["gender"]
            hard = inferred in ("male", "female") and entry["gender_confidence"] >= HARD_GENDER_CONFIDENCE
            registry_voice = (entry["engine"], entry["voice"])
            legacy_voice = legacy.get(character)
            rows.append({
                "character": character,
                "clips": entry["clips"],
                "inferred_gender": inferred,
                "gender_method": entry["gender_method"],
                "gender_confidence": entry["gender_confidence"],
                "gender_conflict": entry["gender_conflict"],
                "registry_voice": {"engine": registry_voice[0], "voice": registry_voice[1],
                                   "gender": genders.get(registry_voice),
                                   "match": genders.get(registry_voice) == inferred if hard else None},
                "legacy_voice": {"engine": legacy_voice[0], "voice": legacy_voice[1],
                                 "gender": genders.get(legacy_voice),
                                 "match": genders.get(legacy_voice) == inferred if hard else None}
                if legacy_voice else None,
            })
        hard_rows = [row for row in rows if row["registry_voice"]["match"] is not None]
        summary = {
            "characters": len(rows),
            "hard_gender_rows": len(hard_rows),
            "legacy_gender_mismatches": sum(1 for row in hard_rows if row["legacy_voice"]
                                            and row["legacy_voice"]["match"] is False),
            "registry_gender_mismatches": sum(1 for row in hard_rows
                                              if row["registry_voice"]["match"] is False),
        }
        report["scenarios"][name] = {"engines": scenario["engines"], "cast": rows, "summary": summary}
        print(f"{name}: {summary['legacy_gender_mismatches']} legacy vs "
              f"{summary['registry_gender_mismatches']} registry gender mismatches "
              f"across {summary['hard_gender_rows']} hard-gender characters")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {args.output}")


if __name__ == "__main__":
    main()
