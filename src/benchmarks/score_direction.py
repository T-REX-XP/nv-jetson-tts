"""Score a book-direction plan against a gold fixture.

The fixture maps source clip ids to the expected speaker of the clip's
PRIMARY piece (plus optional emotion/gender labels); the plan is the output
of ``src.books.book_direction.plan_book``. Primary-piece semantics replicate
the bot's ``primary_pieces`` (bot/src/studio/production.rs): pieces are
grouped by ``source_id`` in plan order and the primary piece is the first
whose ``method`` is not ``"narration"``, else the first piece.

Metrics (all rounded to 4 decimals):
    speaker_accuracy            fraction of gold entries whose plan primary
                                speaker equals the gold speaker (a gold
                                source_id missing from the plan counts wrong)
    cast_consistency            1 - (gold speakers mapped to more than one
                                distinct plan primary speaker) / (distinct
                                gold speakers)
    gender_mapping_correctness  over gold entries with a "gender" label:
                                fraction whose primary piece prefs
                                (engine, voice) resolve in the catalog to the
                                gold gender (missing plan entry or unknown
                                catalog voice counts wrong); null when unlabeled
    emotion_accuracy            over gold entries with an "emotion" label:
                                fraction whose primary piece emotion equals
                                the gold emotion; null when unlabeled
    disagreements               up to 50 {source_id, gold_speaker,
                                plan_speaker} speaker mismatches
    clips_scored                number of gold entries

CLI (from the repository root):
    python src/benchmarks/score_direction.py --plan PLAN.json --fixture FIXTURE.json [--output OUT.json]
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repository root

from src.books.voice_registry import load_catalog  # noqa: E402

MAX_DISAGREEMENTS = 50


def _load_json(path, what):
    path = Path(path)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise ValueError(f"{path}: invalid {what} JSON: {error}") from error


def load_fixture(path):
    """Load a gold fixture JSON and validate its minimal shape."""
    data = _load_json(path, "fixture")
    if not isinstance(data, dict):
        raise ValueError(f"{path}: fixture must be a JSON object")
    gold = data.get("gold")
    if not isinstance(gold, dict):
        raise ValueError(f"{path}: fixture needs a \"gold\" object keyed by source clip id")
    for source_id, entry in gold.items():
        if not isinstance(entry, dict) or not isinstance(entry.get("speaker"), str):
            raise ValueError(f"{path}: gold[{source_id!r}] must be an object with a string \"speaker\"")
    return data


def load_plan(path):
    """Load a plan JSON (plan_book output) and validate its minimal shape."""
    data = _load_json(path, "plan")
    if not isinstance(data, dict) or not isinstance(data.get("chapters"), list):
        raise ValueError(f"{path}: plan must be an object with a \"chapters\" array")
    for chapter in data["chapters"]:
        if not isinstance(chapter, dict) or not isinstance(chapter.get("clips"), list):
            raise ValueError(f"{path}: every chapter must be an object with a \"clips\" array")
    return data


def primary_pieces(plan):
    """Map source_id -> primary piece dict, replicating the bot's primary_pieces.

    Plan clips are grouped by ``source_id`` preserving plan order; the primary
    piece is the first whose ``method`` != "narration", else the first piece.
    """
    grouped = {}
    chapters = plan.get("chapters") if isinstance(plan, dict) else None
    if not isinstance(chapters, list):
        return {}
    for chapter in chapters:
        clips = chapter.get("clips") if isinstance(chapter, dict) else None
        if not isinstance(clips, list):
            continue
        for piece in clips:
            if not isinstance(piece, dict):
                continue
            source_id = piece.get("source_id")
            if source_id is None:
                continue
            grouped.setdefault(source_id, []).append(piece)
    primary = {}
    for source_id, pieces in grouped.items():
        primary[source_id] = next((p for p in pieces if p.get("method") != "narration"), pieces[0])
    return primary


def primary_speaker_map(plan):
    """Map source_id -> the primary piece's speaker ("" when absent)."""
    return {source_id: (piece.get("speaker") or "")
            for source_id, piece in primary_pieces(plan).items()}


def score_plan(plan, fixture, catalog):
    """Score ``plan`` against ``fixture``; ``catalog`` is a list of voice dicts.

    The catalog is passed in (e.g. ``load_catalog()["voices"]``), never loaded
    here, so callers control which voice metadata the gender metric uses.
    """
    gold = fixture.get("gold") if isinstance(fixture, dict) else None
    if not isinstance(gold, dict):
        raise ValueError("fixture needs a \"gold\" object keyed by source clip id")
    voices = {}
    for voice in catalog or []:
        if isinstance(voice, dict) and voice.get("engine") and voice.get("voice"):
            voices[(voice["engine"], voice["voice"])] = voice.get("gender")

    primary = primary_pieces(plan)
    clips_scored = len(gold)
    correct = 0
    disagreements = []
    cast = {}  # gold speaker -> set of distinct plan primary speakers
    gender_total = gender_correct = 0
    emotion_total = emotion_correct = 0
    for source_id, entry in gold.items():
        if not isinstance(entry, dict):
            raise ValueError(f"gold[{source_id!r}] must be an object")
        gold_speaker = entry.get("speaker")
        piece = primary.get(source_id)
        plan_speaker = (piece.get("speaker") or "") if piece is not None else None
        if plan_speaker is not None and plan_speaker == gold_speaker:
            correct += 1
        elif len(disagreements) < MAX_DISAGREEMENTS:
            disagreements.append({"source_id": source_id, "gold_speaker": gold_speaker,
                                  "plan_speaker": plan_speaker})
        cast.setdefault(gold_speaker, set())
        if plan_speaker is not None:
            cast[gold_speaker].add(plan_speaker)
        gold_gender = entry.get("gender")
        if isinstance(gold_gender, str):
            gender_total += 1
            prefs = piece.get("prefs") if piece is not None else None
            key = (prefs.get("engine"), prefs.get("voice")) if isinstance(prefs, dict) else (None, None)
            if key in voices and voices[key] == gold_gender:
                gender_correct += 1
        gold_emotion = entry.get("emotion")
        if isinstance(gold_emotion, str):
            emotion_total += 1
            if piece is not None and piece.get("emotion") == gold_emotion:
                emotion_correct += 1

    distinct_speakers = len(cast)
    split = sum(1 for speakers in cast.values() if len(speakers) > 1)
    cast_consistency = 1.0 - split / distinct_speakers if distinct_speakers else 1.0
    return {
        "speaker_accuracy": round(correct / clips_scored, 4) if clips_scored else 0.0,
        "cast_consistency": round(cast_consistency, 4),
        "gender_mapping_correctness": round(gender_correct / gender_total, 4) if gender_total else None,
        "emotion_accuracy": round(emotion_correct / emotion_total, 4) if emotion_total else None,
        "disagreements": disagreements,
        "clips_scored": clips_scored,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True, help="plan JSON (plan_book output)")
    parser.add_argument("--fixture", type=Path, required=True, help="gold fixture JSON")
    parser.add_argument("--output", type=Path, help="also write the metrics JSON here")
    args = parser.parse_args(argv)
    try:
        fixture = load_fixture(args.fixture)
        plan = load_plan(args.plan)
        metrics = score_plan(plan, fixture, load_catalog()["voices"])
    except (ValueError, OSError) as error:
        parser.exit(2, f"error: {error}\n")
    text = json.dumps(metrics, ensure_ascii=False, indent=2)
    print(text)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
