"""Voice metadata registry and automatic gender-aware cast mapping.

The curated catalog lives in ``voices.catalog.json`` next to this module and is
the single source of truth for voice metadata (gender, age, timbre, language,
quality tier). It is read here and embedded in the Rust admin console.

Gender inference for a character combines, highest confidence first:
admin override > book cast table (data["cast"]) > patronymic suffix >
name lexicon > past-tense verb agreement in the character's speech tags
(сказав/сказала) > pronoun (він/вона) > name-ending heuristic (low
confidence, soft preference only).

Mapping scores candidate voices with admin-tunable weights and always keeps
one voice per character. Hard constraints: available engine, book language,
and gender when inference confidence is high. Manual pins always win.

Configuration (environment, never committed):
    TTS_CAST_OVERRIDES   JSON string or path to a JSON file:
                         {"narrator": {"engine": ..., "voice": ..., "gender": ...},
                          "characters": {"Ім'я": {"gender": "male",
                                                  "engine": ..., "voice": ...}}}
    TTS_NARRATOR_VOICE   "engine:voice" pin for the narrator
    TTS_BOOK_LANGUAGE    default book language when the input does not say (uk)
    TTS_VOICE_MAP_W_TIER      weight for quality-tier preference (2.0)
    TTS_VOICE_MAP_W_DISTINCT  weight for giving each character a fresh voice (3.0)
    TTS_VOICE_MAP_W_GENDER    soft gender-match weight for low-confidence cases (1.5)

A direction input JSON may also carry a full request-scoped casting config
under "casting": {"weights": {...}, "overrides": {...}, "narrator": {...}}
(all keys optional); plan_book merges the weights over TTS_VOICE_MAP_W_* and
the overrides and narrator pin over TTS_CAST_OVERRIDES (the request wins) via
request_casting/merge_overrides. A request "narrator" of null means "no pin
from the request" and leaves the env narrator pin in place.

A direction input may also carry a book cast table under "cast": a list of
{name, aliases?, gender?, age?, prominence?} dicts (or a dict keyed by name).
It is advisory: normalize_cast drops invalid entries instead of raising, and
a matched entry's gender outranks local inference (confidence 90, still below
an explicit override) while its age biases the voice preference toward
catalog voices of the mapped age (CAST_AGE_TO_CATALOG: the catalog has no
child voices, so child -> young; unknown/absent -> no bias at all).

CLI:
    python src/books/voice_registry.py --validate
    python src/books/voice_registry.py --json
    python src/books/voice_registry.py --explain "Олена" --tag "— Привіт! — сказала Олена."
"""

import argparse
import json
import os
import re
import unicodedata
from pathlib import Path

CATALOG_PATH = Path(__file__).resolve().with_name("voices.catalog.json")
HARD_GENDER_CONFIDENCE = 60
# Cast-table gender: a local-inference replacement, not an override — it wins
# over every name/tag heuristic (90 >= HARD_GENDER_CONFIDENCE, so it
# hard-filters voices) but loses to an explicit admin/request gender pin.
CAST_GENDER_CONFIDENCE = 90
# Score bonus for a candidate voice whose catalog "age" matches the cast age.
# Same order as the soft gender weight (1.5), below the fresh-voice weight
# (3.0): an age match can reorder same-gender candidates but never beats
# giving a character a distinct voice.
CAST_AGE_BONUS = 1.0
# Cast-table age -> catalog "age" value. The catalog only knows
# young/adult/mature (+unknown); there are no child voices, so "child" maps
# to the nearest available age. "unknown"/absent -> no age preference.
CAST_AGE_TO_CATALOG = {"child": "young", "young": "young", "adult": "adult", "mature": "mature"}
DEFAULT_WEIGHTS = {"tier": 2.0, "distinct": 3.0, "gender": 1.5}
REQUIRED_VOICE_KEYS = ("engine", "voice", "gender", "age", "timbre", "language", "tier", "backend", "source")

MALE_NAMES = (
    "Андрій", "Антон", "Аркадій", "Арсен", "Артем", "Артур", "Богдан", "Борис",
    "Броніслав", "Вадим", "Валентин", "Валерій", "Василь", "Веніамін", "Віктор",
    "Віталій", "Влад", "Владислав", "Володимир", "В'ячеслав", "Геннадій", "Георгій",
    "Гліб", "Григорій", "Давид", "Дан", "Данило", "Денис", "Дмитро", "Едуард",
    "Еміль", "Євген", "Єгор", "Єлизар", "Захар", "Іван", "Івась", "Ігор", "Ілля",
    "Йосип", "Кирило", "Клим", "Костянтин", "Лев", "Леонід", "Лука", "Любомир",
    "Максим", "Мирон", "Мирослав", "Микита", "Микола", "Назар", "Олег", "Олександр",
    "Олесь", "Олексій", "Остап", "Павло", "Пилип", "Філіп", "Петро", "Петрик",
    "Платон", "Роман", "Ростислав", "Руслан", "Сашко", "Святослав", "Северин",
    "Сергій", "Станіслав", "Степан", "Тарас", "Тимофій", "Тиміш", "Устим", "Федір",
    "Харитон", "Юхим", "Юрій", "Ярослав", "Ярема", "Анатолій", "Альберт",
)
FEMALE_NAMES = (
    "Аліса", "Алла", "Анастасія", "Анна", "Антоніна", "Ганна", "Валерія",
    "Варвара", "Василина", "Віра", "Вікторія", "Віолета", "Галина", "Галя",
    "Дарина", "Дар'я", "Діана", "Діна", "Елеонора", "Ельвіра", "Емма", "Єва",
    "Євгенія", "Єлизавета", "Єфросинія", "Жанна", "Зінаїда", "Злата", "Зоряна",
    "Іванна", "Ірина", "Кіра", "Клавдія", "Ксенія", "Катя", "Лариса", "Леся",
    "Лідія", "Лілія", "Ліна", "Любов", "Людмила", "Магдалина", "Марія", "Марта",
    "Мар'яна", "Маруся", "Меланія", "Милана", "Мія", "Мотря", "Надія", "Наталія",
    "Наталка", "Ніна", "Нона", "Оксана", "Олена", "Олександра", "Олеся", "Оля",
    "Ольга", "Параска", "Поліна", "Раїса", "Світлана", "Соломія", "Стефанія",
    "Софія", "Таїсія", "Тамара", "Таня", "Тетяна", "Уляна", "Феодосія",
    "Харитина", "Христина", "Христя", "Юлія", "Юліана", "Юля", "Юстина",
    "Ядвіга", "Яна", "Ярослава",
)
LEXICON = {name.casefold(): "male" for name in MALE_NAMES}
LEXICON.update({name.casefold(): "female" for name in FEMALE_NAMES})

PATRONYMIC_MALE = re.compile(r"(?:ович|евич|йович|ёвич)$", re.I)
PATRONYMIC_FEMALE = re.compile(r"(?:івна|ївна|ична)$", re.I)

# Speech and mental verb stems; past-tense suffixes carry the subject's gender.
# Stems match the form before the suffix: відповів = відпові+в, сказала = сказа+ла.
VERB_STEMS = (
    "сказ", "говор", "мов", "відпові", "відказ", "запит", "спит", "пит",
    "крича", "крик", "скрик", "шепот", "подума", "роздум", "велича", "вигук",
    "засмі", "бурмот", "лепет", "гук", "завола", "скарж", "промов",
    "заговори", "допит", "товк", "уговкува", "решети", "мовча", "усміх", "зітх",
)
PAST_SUFFIXES = tuple(sorted(
    (("в", "male"), ("вся", "male"), ("всь", "male"),
     ("ла", "female"), ("лась", "female"), ("лася", "female")),
    key=lambda item: -len(item[0])))
TOKEN = re.compile(r"[а-яіїєґa-z'’\-]+", re.I)

_CATALOG = None


def load_catalog():
    """Load and validate the curated voice catalog (cached)."""
    global _CATALOG
    if _CATALOG is None:
        data = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        problems = validate_catalog(data)
        if problems:
            raise ValueError("Invalid voice catalog: " + "; ".join(problems))
        _CATALOG = data
    return _CATALOG


def validate_catalog(data):
    """Return a list of schema problems; empty means the catalog is valid."""
    problems = []
    voices = data.get("voices")
    if not isinstance(voices, list) or not voices:
        return ["voices must be a non-empty array"]
    genders = set(data.get("genders", ()))
    languages = set(data.get("languages", ()))
    seen = set()
    for index, voice in enumerate(voices):
        missing = [key for key in REQUIRED_VOICE_KEYS if key not in voice]
        if missing:
            problems.append(f"voice #{index} missing keys {missing}")
            continue
        key = (voice["engine"], voice["voice"])
        if key in seen:
            problems.append(f"duplicate voice {key}")
        seen.add(key)
        if voice["gender"] not in genders:
            problems.append(f"{key}: unknown gender {voice['gender']!r}")
        if voice["language"] not in languages:
            problems.append(f"{key}: unknown language {voice['language']!r}")
        if not isinstance(voice["tier"], int) or not 1 <= voice["tier"] <= 3:
            problems.append(f"{key}: tier must be 1..3")
    return problems


def _name_votes(name):
    votes = []
    for word in re.split(r"[ \-]+", name.strip()):
        if not word:
            continue
        if PATRONYMIC_MALE.search(word):
            votes.append(("male", "patronymic", 90))
        elif PATRONYMIC_FEMALE.search(word):
            votes.append(("female", "patronymic", 90))
        elif word.casefold() in LEXICON:
            votes.append((LEXICON[word.casefold()], "lexicon", 80))
    if not votes and name.strip():
        last = re.split(r"[ \-]+", name.strip())[-1].casefold()
        if last.endswith(("а", "я")):
            votes.append(("female", "ending", 30))
        elif last.endswith(("і", "и", "е", "ю")):
            pass
        else:
            votes.append(("male", "ending", 30))
    return votes


def _tag_votes(tag):
    votes = []
    tokens = TOKEN.findall(tag.casefold())
    verb_found = False
    for token in tokens:
        for suffix, gender in PAST_SUFFIXES:
            if token.endswith(suffix) and len(token) > len(suffix):
                base = token[:-len(suffix)]
                if any(stem in base for stem in VERB_STEMS):
                    votes.append((gender, "verb", 70))
                    verb_found = True
                break
    if verb_found:
        for token in tokens:
            if token == "він":
                votes.append(("male", "pronoun", 60))
            elif token == "вона":
                votes.append(("female", "pronoun", 60))
    return votes


def infer_gender(name, tags=(), override=None, cast=None):
    """Infer a character's gender; returns a dict with method and confidence.

    confidence >= HARD_GENDER_CONFIDENCE means the mapper may hard-filter
    voices by gender; lower confidence only nudges the score. Conflicting
    high-confidence signals are flagged for admin review.

    ``cast`` is the gender from a matched book cast-table entry ("male" or
    "female"): it outranks every local signal (name, tags) but loses to an
    explicit ``override``. Reported as method "cast" with confidence
    CAST_GENDER_CONFIDENCE (90) and no conflict flag — the cast table is
    admin-reviewed metadata, not a heuristic vote.
    """
    if override in ("male", "female"):
        return {"gender": override, "method": "override", "confidence": 100, "conflict": False}
    if cast in ("male", "female"):
        return {"gender": cast, "method": "cast", "confidence": CAST_GENDER_CONFIDENCE, "conflict": False}
    votes = _name_votes(name)
    for tag in tags:
        votes.extend(_tag_votes(tag))
    if not votes:
        return {"gender": "unknown", "method": "none", "confidence": 0, "conflict": False}
    best = max(votes, key=lambda vote: vote[2])
    top = [vote for vote in votes if vote[2] == best[2]]
    gender = top[0][0]
    if len({vote[0] for vote in top}) > 1:
        counts = {g: sum(1 for vote in top if vote[0] == g) for g in {vote[0] for vote in top}}
        gender = max(counts, key=counts.get)
    conflict = any(vote[2] >= HARD_GENDER_CONFIDENCE and vote[0] != gender for vote in votes)
    method = best[1] if len({vote[1] for vote in top}) == 1 else "mixed"
    return {"gender": gender, "method": method, "confidence": best[2], "conflict": conflict}


def normalize_cast(cast):
    """Normalize a book cast table into advisory entries; never raises.

    Accepts a list of {name, aliases?, gender?, age?, prominence?} dicts or a
    dict keyed by character name ({"Ім'я": {...}}; an entry without a usable
    "name" falls back to its key). Anything else is ignored: a non-list input
    yields [], non-dict entries are skipped, and wrong-typed fields are
    dropped — cast metadata must never break mapping (plan_book and map_cast
    both call this, so either can be handed raw input).

    Returns a list of {"name": str, "aliases": [str, ...],
    "gender": "male"/"female"/None, "age": catalog age/None,
    "prominence": original value/None}. Gender is kept only for
    "male"/"female" (case-insensitive); anything else, including "unknown",
    becomes None so local inference runs. Age is mapped through
    CAST_AGE_TO_CATALOG (child -> young; unknown/absent -> None). The
    normalized form is idempotent and safe to pass to map_cast directly.
    """
    if isinstance(cast, dict):
        raw = []
        for key, entry in cast.items():
            if not isinstance(entry, dict):
                continue
            row = dict(entry)
            if not isinstance(row.get("name"), str) or not row["name"].strip():
                row["name"] = key if isinstance(key, str) else ""
            raw.append(row)
    elif isinstance(cast, list):
        raw = [entry for entry in cast if isinstance(entry, dict)]
    else:
        return []
    entries = []
    for entry in raw:
        name = entry.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        aliases = entry.get("aliases")
        if not isinstance(aliases, (list, tuple)):
            aliases = ()
        gender = entry.get("gender")
        gender = gender.strip().casefold() if isinstance(gender, str) else ""
        age = entry.get("age")
        age = CAST_AGE_TO_CATALOG.get(age.strip().casefold()) if isinstance(age, str) else None
        prominence = entry.get("prominence")
        entries.append({
            "name": unicodedata.normalize("NFC", name).strip(),
            "aliases": [alias for alias in aliases if isinstance(alias, str) and alias.strip()],
            "gender": gender if gender in ("male", "female") else None,
            "age": age,
            "prominence": prominence if isinstance(prominence, str) else None,
        })
    return entries


def _cast_lookup(entries):
    """Map casefolded character name/alias -> cast entry (first entry wins)."""
    lookup = {}
    for entry in entries:
        for key in [entry["name"], *entry["aliases"]]:
            folded = unicodedata.normalize("NFC", key).strip().casefold()
            if folded and folded not in lookup:
                lookup[folded] = entry
    return lookup


def load_overrides(value=None):
    """Parse TTS_CAST_OVERRIDES: a JSON string or a path to a JSON file."""
    raw = value if value is not None else os.environ.get("TTS_CAST_OVERRIDES", "")
    if not raw or not raw.strip():
        return {}
    if os.path.isfile(raw):
        raw = Path(raw).read_text(encoding="utf-8")
    try:
        data = json.loads(raw)
    except ValueError as error:
        raise ValueError(f"TTS_CAST_OVERRIDES is not valid JSON: {error}") from error
    if not isinstance(data, dict):
        raise ValueError("TTS_CAST_OVERRIDES must be a JSON object")
    characters = data.get("characters", {})
    if not isinstance(characters, dict):
        raise ValueError("TTS_CAST_OVERRIDES.characters must be an object")
    return data


def request_casting(data):
    """Extract the full request-scoped casting config from a direction input dict.

    Shape: ``data["casting"]`` = {"weights": {...}?, "overrides": {...}?,
    "narrator": {...}?} with all keys optional; a missing "casting" key means
    legacy behavior (env-only configuration). "weights" overrides mapping
    weights by name (DEFAULT_WEIGHTS keys only, values numeric >= 0);
    "overrides" is the same document as TTS_CAST_OVERRIDES; "narrator" is a
    narrator pin (engine/voice strings, optional gender) or null for "no pin
    from the request". Invalid shapes raise ValueError.
    """
    if "casting" not in data:
        return {}
    casting = data["casting"]
    if not isinstance(casting, dict):
        raise ValueError("casting must be an object")
    if "weights" in casting:
        weights = casting["weights"]
        if not isinstance(weights, dict):
            raise ValueError("casting.weights must be an object")
        for key, value in weights.items():
            if key not in DEFAULT_WEIGHTS:
                raise ValueError(f"casting.weights.{key} is not a known weight key "
                                 f"(expected one of: {', '.join(sorted(DEFAULT_WEIGHTS))})")
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                raise ValueError(f"casting.weights.{key} must be a number >= 0")
    if "overrides" in casting:
        overrides = casting["overrides"]
        if not isinstance(overrides, dict):
            raise ValueError("casting.overrides must be an object")
        if "characters" in overrides and not isinstance(overrides["characters"], dict):
            raise ValueError("casting.overrides.characters must be an object")
    if "narrator" in casting:
        narrator = casting["narrator"]
        if narrator is not None:
            if not isinstance(narrator, dict):
                raise ValueError("casting.narrator must be null or an object")
            for key in ("engine", "voice"):
                if not isinstance(narrator.get(key), str) or not narrator[key].strip():
                    raise ValueError(f"casting.narrator.{key} must be a non-empty string")
            gender = narrator.get("gender")
            if gender is not None and not isinstance(gender, str):
                raise ValueError("casting.narrator.gender must be a string")
    return casting


def request_overrides(data):
    """Extract request-scoped casting overrides from a direction input dict.

    Same document shape as TTS_CAST_OVERRIDES, carried under
    ``data["casting"]["overrides"]``. A missing "casting" key means legacy
    behavior (no request overrides); the whole casting document is validated
    (see request_casting), invalid shapes raise ValueError.
    """
    return request_casting(data).get("overrides") or {}


def _copy_row(row):
    return dict(row) if isinstance(row, dict) else row


def merge_overrides(base, extra):
    """Merge ``extra`` over ``base``; the request-scoped document wins.

    "narrator" is replaced wholesale; "characters" merge per speaker name
    (the request entry wins for that name). Neither input is mutated.
    """
    base = base or {}
    extra = extra or {}
    merged = {key: _copy_row(value) for key, value in base.items() if key != "characters"}
    characters = {}
    for source in (base, extra):
        for name, row in (source.get("characters") or {}).items():
            characters[name] = _copy_row(row)
    if characters or "characters" in base or "characters" in extra:
        merged["characters"] = characters
    for key, value in extra.items():
        if key != "characters":
            merged[key] = _copy_row(value)
    return merged


def env_float(name, default):
    raw = os.environ.get(name)
    if raw in (None, ""):
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def mapping_weights():
    return {
        "tier": env_float("TTS_VOICE_MAP_W_TIER", DEFAULT_WEIGHTS["tier"]),
        "distinct": env_float("TTS_VOICE_MAP_W_DISTINCT", DEFAULT_WEIGHTS["distinct"]),
        "gender": env_float("TTS_VOICE_MAP_W_GENDER", DEFAULT_WEIGHTS["gender"]),
    }


def default_engines(data):
    """Legacy availability derivation for inputs without an engines list."""
    engines = ["liltts-gpu"]
    if data.get("supertonic"):
        engines.append("supertonic-rknn-v3")
    return engines


def _pin(row, candidates):
    """Resolve an admin pin; returns (engine, voice) or None."""
    if not isinstance(row, dict):
        return None
    engine, voice = row.get("engine"), row.get("voice")
    if engine and voice:
        return engine, voice
    return None


def map_cast(roles, engines, language="uk", overrides=None, weights=None, cast=None):
    """Assign one voice per role. roles: dicts with name, clips, tags, narrator.

    cast: optional book cast table — a list of {name, aliases?, gender?,
    age?, prominence?} dicts or a dict keyed by character name (both accepted
    and normalized via normalize_cast, invalid input ignored). A non-narrator
    role matches an entry by exact name or alias, case-insensitive
    (first matching entry wins). Precedence for gender: explicit override
    from the overrides document (method "override", confidence 100) > cast
    entry (method "cast", confidence CAST_GENDER_CONFIDENCE = 90, hard-filters
    voices like any inference >= HARD_GENDER_CONFIDENCE) > local inference.
    A cast entry's age biases the score toward catalog voices whose "age"
    equals CAST_AGE_TO_CATALOG[entry age] by CAST_AGE_BONUS; unknown/absent
    age keeps the plain ranking. Cast metadata never applies to the narrator
    role (a role label, not a cast character). Cast is advisory: it never
    raises and missing fields reproduce the legacy behavior exactly.

    Returns {name: assignment} where assignment carries the engine/voice plus
    the gender inference evidence for the admin console.
    """
    overrides = overrides if overrides is not None else load_overrides()
    weights = weights if weights is not None else mapping_weights()
    characters_overrides = overrides.get("characters", {})
    cast_lookup = _cast_lookup(normalize_cast(cast))
    registry = load_catalog()["voices"]
    engines = list(engines)
    candidates = [voice for voice in registry
                  if voice["engine"] in engines and voice["language"] == language]
    relaxed_language = False
    if not candidates:
        candidates = [voice for voice in registry if voice["engine"] in engines]
        relaxed_language = True
    if not candidates:
        raise ValueError(f"No catalog voices for engines {engines}")

    def score(voice, rank, used, gender, age=None):
        prominence = 1.0 if rank < 3 else 0.4
        tier = weights["tier"] * (voice["tier"] / 3.0) * prominence
        distinct = weights["distinct"] * (0.0 if (voice["engine"], voice["voice"]) in used else 1.0)
        soft = weights["gender"] * (1.0 if voice["gender"] == gender else 0.0)
        age_pref = CAST_AGE_BONUS if age and voice["age"] == age else 0.0
        return tier + distinct + soft + age_pref

    assignments = {}
    used = set()
    ordered = sorted(roles, key=lambda role: (not role.get("narrator"), -role.get("clips", 0), role["name"]))
    rank = 0
    for role in ordered:
        name = role["name"]
        narrator = bool(role.get("narrator"))
        row_override = overrides.get("narrator") if narrator else characters_overrides.get(name)
        override_gender = row_override.get("gender") if isinstance(row_override, dict) else None
        cast_entry = None if narrator else cast_lookup.get(name.casefold())
        if narrator and override_gender not in ("male", "female"):
            # "Narrator" is a role label, not a person: no name heuristics.
            inference = {"gender": "unknown", "method": "role", "confidence": 0, "conflict": False}
        else:
            inference = infer_gender(name, () if narrator else role.get("tags", ()), override_gender,
                                     cast=cast_entry["gender"] if cast_entry else None)
        pin = _pin(row_override, candidates)
        if narrator and pin is None:
            env_pin = os.environ.get("TTS_NARRATOR_VOICE", "")
            if env_pin and ":" in env_pin:
                engine, _, voice = env_pin.partition(":")
                pin = (engine.strip(), voice.strip())
        if narrator and pin is None:
            # Legacy narrator defaults, but only when the voice survives the
            # language filter (an English book must not get a Ukrainian M1).
            keys = {(voice["engine"], voice["voice"]) for voice in candidates}
            if ("supertonic-rknn-v3", "M1") in keys:
                pin = ("supertonic-rknn-v3", "M1")
            elif ("liltts-gpu", "Siren") in keys:
                pin = ("liltts-gpu", "Siren")
        assignment = {
            "gender": inference["gender"], "gender_method": inference["method"],
            "gender_confidence": inference["confidence"], "gender_conflict": inference["conflict"],
            "relaxed": relaxed_language, "override": False, "score": 0.0,
        }
        if pin is not None:
            engine, voice = pin
            assignment.update(engine=engine, voice=voice, override=True)
        else:
            pool = candidates
            gender = inference["gender"]
            cast_age = cast_entry["age"] if cast_entry else None
            if inference["confidence"] >= HARD_GENDER_CONFIDENCE and gender in ("male", "female"):
                matched = [voice for voice in candidates if voice["gender"] == gender]
                if matched:
                    pool = matched
                else:
                    assignment["relaxed"] = True
            best = max(range(len(pool)),
                       key=lambda i: (score(pool[i], rank, used, gender, cast_age), -i))
            choice = pool[best]
            assignment.update(engine=choice["engine"], voice=choice["voice"],
                              score=round(score(choice, rank, used, gender, cast_age), 3))
            rank += 1
        used.add((assignment["engine"], assignment["voice"]))
        assignments[name] = assignment
    return assignments


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="print the raw catalog")
    parser.add_argument("--validate", action="store_true", help="validate the catalog and print a summary")
    parser.add_argument("--explain", metavar="NAME", help="explain gender inference for a character")
    parser.add_argument("--tag", action="append", default=[], help="speech tag for --explain (repeatable)")
    args = parser.parse_args()
    if args.json:
        print(json.dumps(load_catalog(), ensure_ascii=False, indent=2))
        return
    if args.validate:
        catalog = load_catalog()
        voices = catalog["voices"]
        summary = {}
        for voice in voices:
            key = (voice["engine"], voice["gender"], voice["language"])
            summary[key] = summary.get(key, 0) + 1
        print(json.dumps({"voices": len(voices),
                          "engines": sorted({voice["engine"] for voice in voices}),
                          "summary": [{"engine": k[0], "gender": k[1], "language": k[2], "count": v}
                                      for k, v in sorted(summary.items())]},
                         ensure_ascii=False, indent=2))
        return
    if args.explain:
        print(json.dumps(infer_gender(args.explain, args.tag), ensure_ascii=False, indent=2))
        return
    parser.error("choose --json, --validate or --explain")


if __name__ == "__main__":
    main()
