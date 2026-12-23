"""Book cast extraction: sample chapters, ask a provider for the cast, fall back locally.

Task group 1 of openspec/changes/cast-extraction-mistral. The Rust bot calls the
CLI; the Studio API reuses `extract_cast` directly. Privacy: book text leaves
the LAN only when the caller explicitly chooses the cloud provider ("mistral");
"rules" (the default) never touches the network.

Sampling (`sample_chapters`):
    the first chapter always, plus up to 2 more chapters ranked by their
    dialogue-line ratio (lines starting with an em/en dash or containing
    quoted dialogue); the total sampled text is capped at 24000 characters,
    truncating the lowest-priority content first.

Sample hash (staleness marker stored as `meta["sample_hash"]`):
    `hashlib.sha256(sample_text.encode("utf-8")).hexdigest()` — SHA-256 over the
    UTF-8 bytes of the exact `sample_text` returned by `sample_chapters` (clip
    texts joined with "\\n" inside a chapter, chapters joined with "\\n", after
    character truncation, no Unicode normalization applied).

Provider output (`parse_extraction`) normalization:
    - accepts a JSON array of character objects, or one wrapped object
      {"characters": [...]}; a leading markdown fence is tolerated;
    - gender: lowercased "male"/"female"/"unknown", anything else -> "unknown";
    - age: "child"/"young"/"adult"/"mature"/"unknown", anything else -> "unknown";
    - prominence: "main"/"secondary"/"minor", anything else -> "minor";
    - name/aliases/description/sample_quote: stripped; empty names drop the row,
      non-string fields are dropped, aliases are deduped case-insensitively
      (first spelling wins) and an alias equal to the name is removed;
    - case-insensitive duplicate names merge into the first entry (first wins),
      keeping the first spelling and merging aliases;
    - completely unparseable output raises ValueError.

Fallback rows (`fallback_rows`) are deterministic local heuristics (no network,
no heavy imports beyond `voice_registry`): candidate names come from explicit
speech tags ("— ... — сказав Іван", "Іван сказав: ..."); gender uses
`voice_registry.infer_gender` only when its confidence >= 70 (lexicon,
patronymic or tag-verb agreement), else "unknown"; age is always "unknown",
prominence always "minor", confidence 0.2, source "local-fallback".

Configuration (environment, never committed):
    TTS_MISTRAL_API_KEY   Mistral API key (required for the mistral provider)
    TTS_MISTRAL_BASE_URL  default https://api.mistral.ai
    TTS_MISTRAL_MODEL     default model when the caller does not choose one

CLI (exit 0 also on provider fallback — `meta.degraded` records it; exit 2 only
on an invalid input file):
    py -3 src/books/cast_extraction.py --input book.json --provider mistral \
        [--model m] --output out.json
    book.json: {"chapters": [{"clips": [{"text": ...}]}]}  (direction-input shape)
    out.json:  {"rows": [...], "meta": {...}, "sample_hash": ...}
    without --output the same document is printed as one JSON line on stdout.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repository root

from src.books.cloud_direction import MistralProvider  # noqa: E402
from src.books.voice_registry import infer_gender  # noqa: E402

SAMPLE_MAX_CHARS = 24000
MAX_SAMPLE_CHAPTERS = 3  # first chapter + up to 2 dialogue-dense ones
GENDERS = ("male", "female", "unknown")
AGES = ("child", "young", "adult", "mature", "unknown")
PROMINENCES = ("main", "secondary", "minor")
NARRATOR_NAME = "Оповідач"
PROVIDER_CONFIDENCE = 1.0
FALLBACK_CONFIDENCE = 0.2
PROVIDER_SOURCE = "mistral"
FALLBACK_SOURCE = "local-fallback"
GENDER_CONFIDENCE_FLOOR = 70  # only confident local inference (lexicon/patronymic/verb) fills gender

ROW_KEYS = ("name", "aliases", "gender", "age", "prominence", "description", "sample_quote")

PROMPT_HEADER = """You are building the cast of characters for a Ukrainian audiobook. \
Below is a sample of the book text. Identify the recurring characters.

Return STRICT JSON only: a single JSON array, no markdown fences, no commentary, \
no text before or after the array. Each element is an object with exactly these keys:
  "name": canonical character name in Ukrainian (nominative case, as written in the text)
  "aliases": array of other names, nicknames or spellings for the same character
  "gender": "male" | "female" | "unknown"
  "age": "child" | "young" | "adult" | "mature" | "unknown"
  "prominence": "main" | "secondary" | "minor"
  "description": one short sentence describing the character
  "sample_quote": a short verbatim quote from the sample that shows this character

Rules:
- Include the narrator as a character named "Оповідач" ONLY when the text is \
first-person or clearly narrator-voiced; otherwise omit the narrator entirely.
- Merge obvious aliases into one character and keep the fullest name as "name".
- Never repeat or alter the story text outside "sample_quote".
- If the sample names no characters, return [].

Book sample:
"""

PROMPT_FOOTER = "\nReturn the JSON array now."

DIALOGUE_DASHES = ("—", "–", "- ")  # Ukrainian dialogue dash; "- " keeps hyphenated words out
ATTRIBUTION_VERBS = (r"сказ\w*|говор\w*|мови\w*|відпов\w*|відказ\w*|запита\w*|спита\w*|пита\w*"
                     r"|крич\w*|крик\w*|скрик\w*|шепот\w*|прошеп\w*|промов\w*|бурмот\w*|вигук\w*")
TAG_THEN_NAME = re.compile(r"(?:" + ATTRIBUTION_VERBS + r")\s+([А-ЯІЇЄҐ][а-яіїєґ’'\-]+)")
NAME_THEN_VERB = re.compile(r"([А-ЯІЇЄҐ][а-яіїєґ’'\-]+)\s+(?:" + ATTRIBUTION_VERBS + r")")
# Sentence-initial capitalized non-names (same idea as book_direction.COMMON, kept local).
FALLBACK_STOPWORDS = frozenset((
    "він", "вона", "вони", "воно", "але", "тоді", "що", "це", "так", "ой", "і", "й", "там",
    "тут", "господи", "боже", "ні", "як", "коли", "отже", "проте", "однак", "може", "все",
    "усе", "всі", "усі", "хтось", "щось", "ніхто", "ви", "ми", "я", "ти", "він", "хай",
))


def sample_hash(text):
    """SHA-256 hex digest of the UTF-8 bytes of the exact sampled text.

    The hashing input is the exact `sample_text` string produced by
    `sample_chapters` (or passed to `extract_cast`): clip texts joined with
    "\\n" inside a chapter, chapters joined with "\\n", after truncation, with
    no Unicode normalization. Staleness checks compare this digest only.
    """
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _chapter_text(chapter):
    if not isinstance(chapter, dict):
        return ""
    texts = []
    for clip in chapter.get("clips") or []:
        if isinstance(clip, dict):
            texts.append(str(clip.get("text", "")))
        elif isinstance(clip, str):
            texts.append(clip)
    return "\n".join(texts)


def _is_dialogue_line(line):
    stripped = line.strip()
    if stripped.startswith(DIALOGUE_DASHES):
        return True
    return ("«" in stripped and "»" in stripped) or stripped.count('"') >= 2


def _dialogue_ratio(text):
    lines = [line for line in text.split("\n") if line.strip()]
    if not lines:
        return 0.0
    return sum(1 for line in lines if _is_dialogue_line(line)) / len(lines)


def sample_chapters(chapters, max_chars=SAMPLE_MAX_CHARS):
    """Pick extraction sample text; returns (sample_text, sample_hash).

    Always the first chapter, then up to 2 more ranked by dialogue-line ratio
    (highest first, ties by chapter order). The total stays <= `max_chars`;
    when it must shrink, the lowest-priority chapter is truncated (or dropped)
    first, higher-priority chapters keep their full text.
    """
    if not isinstance(chapters, list):
        raise ValueError("chapters must be a list")
    entries = [(index, _chapter_text(chapter)) for index, chapter in enumerate(chapters)]
    prioritized = entries[:1] + sorted(entries[1:], key=lambda item: (-_dialogue_ratio(item[1]), item[0]))
    prioritized = prioritized[:MAX_SAMPLE_CHAPTERS]
    pieces, total = [], 0
    for _, text in prioritized:
        separator = 1 if pieces else 0
        budget = max_chars - total - separator
        if budget <= 0:
            break
        piece = text if len(text) <= budget else text[:budget]
        pieces.append(piece)
        total += separator + len(piece)
    sample_text = "\n".join(pieces)
    return sample_text, sample_hash(sample_text)


def build_prompt(sample_text):
    """The extraction prompt: strict-JSON instructions + the sampled book text."""
    return PROMPT_HEADER + sample_text + PROMPT_FOOTER


def _strip_fence(text):
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```[^\n]*\n?", "", stripped)
        stripped = re.sub(r"\n?```\s*$", "", stripped)
    return stripped.strip()


def _load_json_payload(text):
    try:
        return json.loads(text)
    except ValueError:
        pass
    decoder = json.JSONDecoder()
    for opener in ("[", "{"):
        index = text.find(opener)
        while index != -1:
            try:
                value, _ = decoder.raw_decode(text[index:])
                return value
            except ValueError:
                index = text.find(opener, index + 1)
    raise ValueError("no JSON found in extraction output")


def _clean_text(value):
    if not isinstance(value, str):
        return ""
    return unicodedata.normalize("NFC", value).strip()


def _clean_enum(value, choices, default):
    return value.strip().casefold() if isinstance(value, str) and value.strip().casefold() in choices else default


def _normalize_aliases(raw, name):
    aliases, seen = [], {name.casefold()}
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    for alias in raw:
        alias = _clean_text(alias)
        key = alias.casefold()
        if not alias or key in seen:
            continue
        seen.add(key)
        aliases.append(alias)
    return aliases


def _normalize_entry(entry):
    """One provider row -> normalized dict, or None when the row has no name."""
    if not isinstance(entry, dict):
        return None
    name = _clean_text(entry.get("name"))
    if not name:
        return None
    return {
        "name": name,
        "aliases": _normalize_aliases(entry.get("aliases"), name),
        "gender": _clean_enum(entry.get("gender"), GENDERS, "unknown"),
        "age": _clean_enum(entry.get("age"), AGES, "unknown"),
        "prominence": _clean_enum(entry.get("prominence"), PROMINENCES, "minor"),
        "description": _clean_text(entry.get("description")),
        "sample_quote": _clean_text(entry.get("sample_quote")),
    }


def _merge_aliases(row, extra):
    merged = list(row["aliases"])
    seen = {row["name"].casefold()}
    seen.update(alias.casefold() for alias in merged)
    for alias in extra:
        key = alias.casefold()
        if key not in seen:
            seen.add(key)
            merged.append(alias)
    row["aliases"] = merged


def parse_extraction(text):
    """Strict parser/normalizer for provider output; ValueError when unparseable."""
    if not isinstance(text, str):
        raise ValueError("extraction output must be a string")
    value = _load_json_payload(_strip_fence(text))
    if isinstance(value, dict):
        value = value.get("characters")
        if not isinstance(value, list):
            raise ValueError("wrapped extraction output must carry a 'characters' array")
    if not isinstance(value, list):
        raise ValueError("extraction output must be a JSON array of character objects")
    rows, by_key = [], {}
    for entry in value:
        row = _normalize_entry(entry)
        if row is None:  # non-object or nameless entries are dropped, not fatal
            continue
        key = row["name"].casefold()
        if key in by_key:  # case-insensitive duplicate: first wins, aliases merge
            _merge_aliases(by_key[key], row["aliases"])
        else:
            by_key[key] = row
            rows.append(row)
    return rows


def _fallback_candidates(line):
    """Case-preserving name candidates from one line's speech tags, in order."""
    candidates = []
    for pattern in (TAG_THEN_NAME, NAME_THEN_VERB):
        for match in pattern.finditer(line):
            name = _clean_text(match.group(1))
            if not name or len(name) > 60 or name.split()[0].casefold() in FALLBACK_STOPWORDS:
                continue
            candidates.append(name)
    return candidates


def fallback_rows(text):
    """Deterministic local cast rows when the provider fails or is not chosen.

    Names come from explicit speech tags; gender only when local inference is
    confident (>= 70: lexicon, patronymic or verb agreement in the tag), else
    "unknown". Rows are ordered by first mention and deduplicated
    case-insensitively; each carries confidence 0.2 and source "local-fallback".
    """
    rows, by_key = [], {}
    if not isinstance(text, str):
        return rows
    for line in text.split("\n"):
        for name in _fallback_candidates(line):
            key = name.casefold()
            if key in by_key:
                continue
            inference = infer_gender(name, tags=[line])
            gender = inference["gender"] if inference["confidence"] >= GENDER_CONFIDENCE_FLOOR else "unknown"
            row = {
                "name": name, "aliases": [], "gender": gender, "age": "unknown",
                "prominence": "minor", "description": "",
                "sample_quote": " ".join(line.split())[:160],
                "confidence": FALLBACK_CONFIDENCE, "source": FALLBACK_SOURCE,
            }
            by_key[key] = row
            rows.append(row)
    return rows


def extract_cast(sample_text, provider, model=None, infer_fn=None):
    """Extract the cast; returns (rows, meta). Never raises on provider failure.

    provider "mistral" calls the Mistral API (key from TTS_MISTRAL_API_KEY, the
    same client pattern as cloud_direction.py); `infer_fn` (tests/offline use)
    replaces the network call entirely. Any other provider value — "rules",
    None, unknown — runs the deterministic local fallback without network.
    Provider errors or unparseable output fall back to local rows and mark
    `meta["degraded"] = True`; a provider value other than "mistral" is a
    deliberate local run and reports degraded=False. Rows carry "confidence"
    (1.0 provider-parsed, 0.2 fallback) and "source" ("mistral" or
    "local-fallback"). meta["model"] records the requested/env model, not the
    API-resolved default (resolving that would need a network call).
    """
    prompt = build_prompt(sample_text)
    if provider == "mistral":
        if infer_fn is None:
            infer_fn = MistralProvider(model=model).infer
        try:
            rows = parse_extraction(infer_fn(prompt))
        except Exception:  # any provider/parsing failure degrades to local rows
            rows = fallback_rows(sample_text)
            degraded = True
        else:
            rows = [{**row, "confidence": PROVIDER_CONFIDENCE, "source": PROVIDER_SOURCE}
                    for row in rows]
            degraded = False
        meta_model = model or os.environ.get("TTS_MISTRAL_MODEL") or None
        meta_provider = "mistral"
    else:
        rows = fallback_rows(sample_text)
        degraded = False
        meta_model = None
        meta_provider = "rules"
    meta = {"provider": meta_provider, "model": meta_model,
            "sample_hash": sample_hash(sample_text), "degraded": degraded}
    return rows, meta


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--provider", default="mistral",
                        help="mistral (cloud) or rules (local fallback)")
    parser.add_argument("--model")
    parser.add_argument("--hash-only", action="store_true",
                        help="print {\"sample_hash\": ...} for the sampled "
                             "text and exit without extracting (staleness "
                             "check; the hash matches the one stored in meta)")
    args = parser.parse_args(argv)
    try:
        data = json.loads(args.input.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("chapters"), list):
            raise ValueError("input must be an object with a 'chapters' array")
    except (OSError, ValueError) as error:
        print(f"invalid input: {error}", file=sys.stderr)
        return 2
    sample_text, digest = sample_chapters(data["chapters"])
    if args.hash_only:
        document = {"sample_hash": digest}
        if args.output:
            args.output.resolve().write_text(json.dumps(document), encoding="utf-8")
        else:
            print(json.dumps(document))
        return 0
    rows, meta = extract_cast(sample_text, args.provider, args.model)
    meta["sample_hash"] = digest  # same digest sample_chapters computed
    result = {"rows": rows, "meta": meta, "sample_hash": digest}
    if args.output:
        args.output.resolve().write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    else:
        print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
