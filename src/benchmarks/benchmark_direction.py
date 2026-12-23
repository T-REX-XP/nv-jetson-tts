"""Benchmark book-direction providers (rules / RKLLM / Mistral cloud) on book pages.

Runs every requested provider over the SAME selected pages and reports
speaker/emotion agreement, review rate, distinct speakers and latency, plus a
per-clip side-by-side table for manual review.

Examples (from the repository root):
    # Two pages of a plain-text book, rules vs Mistral cloud:
    python src/benchmarks/benchmark_direction.py \
        --text results/full-book/source.txt --pages 2 --paragraphs-per-page 8 \
        --providers rules,mistral --output results/direction-benchmark/fox

    # A Studio-shaped book JSON, selected chapters, side by side:
    python src/benchmarks/benchmark_direction.py --input book.json \
        --chapters CH1,CH2 --providers rules,mistral --model mistral-5-0-flash \
        --output results/direction-benchmark/book

Mistral needs TTS_MISTRAL_API_KEY in the environment (see .env.mistral, git-ignored).

Fixture mode (gold-scored runs over results/direction-benchmark/fixtures):
    python src/benchmarks/benchmark_direction.py \
        --fixtures results/direction-benchmark/fixtures \
        --providers rules,mistral --output results/direction-benchmark/runs/2026-12-23-baseline
"""

import argparse
import collections
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repository root

from src.books.cloud_direction import (ProviderError, RulesProvider,  # noqa: E402
                                       get_provider, run_direction)

REVIEW = "Dialogue — review"


def load_book(args):
    """Return {chapters:[{id, clips:[{id, text}]}]} from --input or --text."""
    if args.input:
        return json.loads(args.input.read_text(encoding="utf-8"))
    paragraphs = [p.strip() for p in args.text.read_text(encoding="utf-8").splitlines() if p.strip()]
    per_page = args.paragraphs_per_page
    chapters = []
    for page in range(0, len(paragraphs), per_page):
        chunks = paragraphs[page:page + per_page]
        chapters.append({"id": f"page-{page // per_page + 1}", "clips": [
            {"id": f"p{page // per_page + 1}-c{i + 1}", "text": text}
            for i, text in enumerate(chunks)]})
    return {"chapters": chapters}


def select(book, args):
    chapters = book["chapters"]
    if args.chapters:
        wanted = set(args.chapters.split(","))
        chapters = [c for c in chapters if c["id"] in wanted]
    elif args.pages:
        chapters = chapters[: args.pages]
    if not chapters:
        raise SystemExit("No chapters selected")
    return {"chapters": chapters}


def flatten(plan):
    """source_id -> list of pieces (a dialogue clip splits into spoken + tag pieces)."""
    pieces = collections.defaultdict(list)
    for chapter in plan["chapters"]:
        for piece in chapter["clips"]:
            pieces[piece["source_id"]].append(piece)
    return pieces


def primary(pieces):
    """The clip's assigned voice: the spoken piece when the clip has one."""
    for piece in pieces:
        if piece.get("method") != "narration":
            return piece
    return pieces[0]


def metrics(plan, meta, reference=None):
    grouped = flatten(plan)
    pieces = [p for group in grouped.values() for p in group]
    speakers = collections.Counter(p["speaker"] for p in pieces)
    dialogue = [p for p in pieces if p["speaker"] != "Narrator"]
    result = {
        "provider": meta["provider"],
        "model": meta.get("model"),
        "wall_seconds": meta["wall_seconds"],
        "clips": len(grouped),
        "pieces": len(pieces),
        "dialogue_pieces": len(dialogue),
        "dialogue_groups": meta["dialogue_groups"],
        "model_groups": meta["model_groups"],
        "infer_calls": meta.get("infer_calls", 0),
        "infer_errors": meta.get("infer_errors", 0),
        "infer_error": meta.get("infer_error"),
        "distinct_speakers": len([s for s in speakers if s not in ("Narrator", REVIEW)]),
        "review_unknown": speakers.get(REVIEW, 0),
        "speakers": dict(speakers.most_common()),
    }
    if reference:
        ref = flatten(reference)
        detected = {sid: primary(group)["speaker"] for sid, group in ref.items()
                    if primary(group)["speaker"] not in ("Narrator", REVIEW)}
        agree = sum(1 for sid, speaker in detected.items()
                    if sid in grouped and primary(grouped[sid])["speaker"] == speaker)
        result["rules_detected"] = len(detected)
        result["speaker_agree"] = agree
        result["speaker_agreement"] = round(agree / len(detected), 4) if detected else None
    return result


def side_by_side(reference_plan, plan, limit=400):
    ref, other = flatten(reference_plan), flatten(plan)
    rows = []
    for sid, group in ref.items():
        if len(rows) >= limit:
            break
        piece = primary(group)
        mine = primary(other.get(sid, [piece]))
        rows.append({
            "clip": sid,
            "text": piece["text"][:160],
            "rules_speaker": piece["speaker"],
            "rules_emotion": piece.get("emotion"),
            "provider_speaker": mine.get("speaker"),
            "provider_emotion": mine.get("emotion"),
            "agree": piece["speaker"] == mine.get("speaker"),
        })
    return rows


def fixtures_mode(args):
    """Run every provider over each gold fixture and score the plans."""
    from src.benchmarks.score_direction import load_fixture, score_plan
    from src.books.voice_registry import load_catalog

    catalog = load_catalog()["voices"]
    engines = sorted({voice["engine"] for voice in catalog})
    if args.engines:
        engines = [e.strip() for e in args.engines.split(",") if e.strip()]
    names = [n.strip() for n in args.providers.split(",") if n.strip()]
    args.output.mkdir(parents=True, exist_ok=True)
    summary = {"fixtures": {}, "errors": {}}
    for fixture_path in sorted(args.fixtures.glob("*.json")):
        fixture = load_fixture(fixture_path)
        book = dict(fixture["book"])
        book["engines"] = engines
        fixture_summary = {}
        for name in names:
            key = f"{fixture_path.stem}:{name}"
            try:
                provider = get_provider(name, args.rkllm, args.model)
                if name == "rules":
                    provider = RulesProvider()
                started = time.monotonic()
                plan, meta = run_direction(book, provider, args.model)
                meta["wall_seconds"] = round(time.monotonic() - started, 3)
                scores = score_plan(plan, fixture, catalog)
                run = {
                    "fixture": fixture_path.name,
                    "provider": name,
                    "model": meta.get("model"),
                    "wall_seconds": meta["wall_seconds"],
                    "dialogue_groups": meta["dialogue_groups"],
                    "model_groups": meta["model_groups"],
                    "infer_errors": meta.get("infer_errors", 0),
                    "scores": scores,
                }
                (args.output / f"{key}.json").write_text(
                    json.dumps(run, ensure_ascii=False, indent=1), encoding="utf-8")
                fixture_summary[name] = scores
                print(f"{key}: accuracy={scores['speaker_accuracy']} "
                      f"consistency={scores['cast_consistency']} "
                      f"gender={scores['gender_mapping_correctness']} "
                      f"emotion={scores['emotion_accuracy']}", flush=True)
            except ProviderError as error:
                summary["errors"][key] = str(error)
                print(f"{key}: FAILED: {error}", flush=True)
        summary["fixtures"][fixture_path.name] = fixture_summary
    (args.output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")

    lines = ["# Direction fixture benchmark", "",
             "| Fixture | Provider | Speaker acc | Cast consistency | Gender mapping | Emotion acc |",
             "| --- | --- | ---: | ---: | ---: | ---: |"]
    for fixture_name, providers in summary["fixtures"].items():
        for name, scores in providers.items():
            def fmt(value):
                return "—" if value is None else f"{value:.0%}"
            lines.append(f"| {fixture_name} | {name} | {fmt(scores['speaker_accuracy'])} | "
                         f"{fmt(scores['cast_consistency'])} | "
                         f"{fmt(scores['gender_mapping_correctness'])} | "
                         f"{fmt(scores['emotion_accuracy'])} |")
    for key, error in summary["errors"].items():
        lines += ["", f"**{key} failed:** {error}"]
    (args.output / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, help="Studio-shaped book JSON")
    parser.add_argument("--text", type=Path, help="Plain-text book (one paragraph per line)")
    parser.add_argument("--pages", type=int, help="First N chapters/pages")
    parser.add_argument("--chapters", help="Comma-separated chapter ids")
    parser.add_argument("--paragraphs-per-page", type=int, default=8)
    parser.add_argument("--providers", default="rules,mistral")
    parser.add_argument("--model", help="Cloud model id (default: provider preference)")
    parser.add_argument("--rkllm", type=Path, help="RKLLM model directory for the rkllm provider")
    parser.add_argument("--fixtures", type=Path, help="Directory of gold fixture JSONs (scored mode)")
    parser.add_argument("--engines", help="Comma-separated engine ids for fixture mode (default: all catalog engines)")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.fixtures:
        if not args.fixtures.is_dir():
            parser.error(f"fixtures directory not found: {args.fixtures}")
        fixtures_mode(args)
        return
    if not args.input and not args.text:
        parser.error("give --input or --text")

    book = select(load_book(args), args)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "selection.json").write_text(
        json.dumps(book, ensure_ascii=False, indent=1), encoding="utf-8")

    names = [n.strip() for n in args.providers.split(",") if n.strip()]
    runs, plans, errors = {}, {}, {}
    for name in names:
        try:
            provider = get_provider(name, args.rkllm, args.model)
            if name == "rules":
                provider = RulesProvider()
            started = time.monotonic()
            plan, meta = run_direction(book, provider, args.model)
            meta["wall_seconds"] = round(time.monotonic() - started, 3)
            runs[name], plans[name] = meta, plan
            print(f"{name}: {meta['wall_seconds']}s, groups={meta['dialogue_groups']}, "
                  f"model_groups={meta['model_groups']}", flush=True)
        except ProviderError as error:
            errors[name] = str(error)
            print(f"{name}: FAILED: {error}", flush=True)

    reference = plans.get("rules")
    summary = {"selection": {"chapters": [c["id"] for c in book["chapters"]],
                             "clips": sum(len(c["clips"]) for c in book["chapters"])},
               "providers": {}, "errors": errors}
    for name, meta in runs.items():
        summary["providers"][name] = metrics(plans[name], meta, reference if name != "rules" else None)

    if reference and len(plans) > 1:
        for name, plan in plans.items():
            if name == "rules":
                continue
            rows = side_by_side(reference, plan)
            (args.output / f"side-by-side-{name}.json").write_text(
                json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
            summary["providers"][name]["side_by_side"] = f"side-by-side-{name}.json"

    (args.output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")

    lines = ["# Direction provider benchmark", "",
             f"Selection: {summary['selection']['chapters']} — "
             f"{summary['selection']['clips']} clips", "",
             "| Provider | Model | Wall (s) | Clips | Dialogue pieces | Groups | Model groups | "
             "Infer errors | Distinct speakers | Review | Speaker agreement vs rules |",
             "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for name, row in summary["providers"].items():
        lines.append("| {provider} | {model} | {wall_seconds} | {clips} | {dialogue_pieces} | {dialogue_groups} | "
                     "{model_groups} | {infer_errors} | {distinct_speakers} | {review_unknown} | {anchor} |".format(
                         anchor=(f"{row['speaker_agree']}/{row['rules_detected']} "
                                 f"({row['speaker_agreement']:.0%})" if row.get("rules_detected") else "—"),
                         **row))
    for name, error in errors.items():
        lines += ["", f"**{name} failed:** {error}"]
    lines += ["", "Per-clip side-by-side tables: " +
              ", ".join(f"`side-by-side-{n}.json`" for n in plans if n != "rules") or "none", ""]
    (args.output / "README.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps(summary["providers"], ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
