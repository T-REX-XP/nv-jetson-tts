"""Book-level speaker direction without allowing a language model to rewrite text."""
import argparse
import collections
import json
import os
import re
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repository root

from src.books.voice_registry import (default_engines, load_overrides, map_cast,  # noqa: E402
                                      mapping_weights, merge_overrides, normalize_cast,
                                      request_casting)

STYLES = ("neutral", "excited", "angry", "happy", "annoyed", "sad", "surprised",
          "thoughtful", "curious", "whispers", "shouting", "sarcastic", "laughing")
ATTRIBUTION = re.compile(
    r"\b(?:сказ\w*|говор\w*|мови\w*|відпов\w*|запита\w*|спита\w*|"
    r"крич\w*|крик\w*|скрик\w*|подум\w*|прошеп\w*|шепот\w*|"
    r"велича\w*|уговку\w*|решети\w*|допит\w*|товк\w*|заговор\w*|"
    r"промови\w*|вигук\w*|засмі\w*|бурмот\w*|відказ\w*|пита\w*|"
    r"лепоч\w*|лепет\w*|гук\w*|завол\w*|скарж\w*)\b", re.I)
ROLE_UNKNOWN = "Dialogue — review"
# Attribution confidence model (openspec/changes/attribution-cast-context):
# every spoken clip carries one of these methods plus its confidence so the
# review queue can rank guesses honestly instead of trusting silent fallbacks.
METHODS = ("anchor", "model-cast", "model", "rules-cue", "unknown")
CONFIDENCE = {"anchor": 0.95, "model-cast": 0.9, "model": 0.7, "rules-cue": 0.4, "unknown": 0.0}
# Methods whose speaker is confirmed evidence, usable as resolved prompt history.
CONFIRMED_METHODS = ("anchor", "model-cast", "model")
# One model call per chapter; a chapter whose serialized prompt exceeds this
# many characters splits into several calls at dialogue-group boundaries.
MODEL_PROMPT_CAP = 12000
HISTORY_TURNS = 2
HISTORY_SPEECH_CHARS = 200


def compact(text):
    return " ".join(text.split())


def split_dialogue(text):
    """Keep punctuation and text order. Separate a speech tag from direct speech."""
    text = compact(text)
    if not text.startswith(("—", "–", "- ", "«", "„", "“")):
        return [(text, False)]
    bits = re.split(r" (?=[—–] )", text)
    if len(bits) == 1:
        return [(text, True)]
    pieces = []
    speaking = True
    for i, bit in enumerate(bits):
        if i:
            speaking = not (speaking and ATTRIBUTION.search(bit[:280]))
        if pieces and pieces[-1][1] == speaking:
            pieces[-1] = (pieces[-1][0] + " " + bit, speaking)
        else:
            pieces.append((bit, speaking))
    assert compact(" ".join(t for t, _ in pieces)) == text
    return pieces


def emotion(text, tag=""):
    lower = (text + " " + tag).lower()
    groups = [
        ("whispers", ("прошеп", "пошеп", "тихенько")), ("shouting", ("закрич", "скрик", "кричал")),
        ("angry", ("сердит", "лют", "гнів")), ("sad", ("сумн", "плач", "жаліб")),
        ("laughing", ("засмі", "регота")), ("happy", ("раді", "ласкав", "лагід", "солодко")),
        ("thoughtful", ("подум", "розмірк", "поважно")), ("surprised", ("ой", "господи", "дивина")),
        ("excited", ("величав", "решетив")), ("annoyed", ("уговкув",)),
    ]
    for style, cues in groups:
        if any(cue in lower for cue in cues):
            return style
    return "curious" if "?" in text else "excited" if "!" in text else "neutral"


def clean_role(value):
    if not isinstance(value, str):
        return ROLE_UNKNOWN
    value = compact(unicodedata.normalize("NFC", value)).strip('«»"“”„:.,— ').strip()
    if not value or len(value) > 60 or ATTRIBUTION.fullmatch(value) or value.lower() in ("невідомо", "невідомий", "unknown", "none", "narrator", "оповідач"):
        return ROLE_UNKNOWN
    return value


NAME = re.compile(r"[А-ЯІЇЄҐ][а-яіїєґ’'-]+(?: [А-ЯІЇЄҐ][а-яіїєґ’'-]+)?")
COMMON = {"Він","Вона","Вони","Але","Тоді","Що","Це","Так","Ой","І","Там",
          "Тут","Господи","Боже","Любі","Почувши","От","Як","Зараз","Всі","Усі",
          "Хоч","Бачите","Щастя","Чи","Саме","Ні","Пішли","Власне","Наш","Аж",
          "Йому","Їй","Його","Їх","Скільки","Не","Глип-глип","Нюх-нюх","Ціла",
          "Дійшло","Слухайте","Сьогодні"}


def names(text):
    return [clean_role(m.group()) for m in NAME.finditer(text)
            if m.group().split()[0] not in COMMON]


def explicit_role(tag, preceding):
    """Strong grammatical cues take precedence over a context-model guess."""
    low = tag.casefold()
    if re.search(r"уговкувал\w*.*товариш|товариш\w*.*уговкувал", low):
        return "Товариші"
    if re.search(r"допит\w*.*свояк|свояк\w*.*допит", low):
        return "Свояки"
    if re.search(r"крич\w*.*передні", low):
        candidates = names(preceding)
        if candidates:
            return candidates[-1]
    for attribution in ATTRIBUTION.finditer(tag):
        near = tag[attribution.end():attribution.end()+95].split(".")[0]
        # Speech tags normally name the subject shortly after the verb.
        candidates = names(near)
        if candidates and not re.search(r"\b(?:він|вона|вони)\b", near[:35], re.I):
            return candidates[0]
    if not tag and preceding.rstrip().endswith(":"):
        attributions = list(ATTRIBUTION.finditer(preceding))
        if attributions:
            verb = attributions[-1]
            if not preceding.startswith(("—", "–")) and re.search(r"\b(?:він|вона)\b", preceding[max(0,verb.start()-70):verb.start()], re.I):
                introduction = names(preceding.split(".",1)[0])
                if introduction:
                    return introduction[0]
            candidates = names(preceding[max(0,verb.start()-130):verb.start()])
            if candidates:
                # Exclude an addressee and retain the nearest named subject.
                return candidates[-1]
    if not tag:
        reaction = re.search(r"\b(звірі|люди|діти|товариші|селяни|вояки)\b.*(?:почул|сплеснул|зачуд|зойк|зраділ)", preceding, re.I)
        if not reaction:
            reaction = re.search(r"(?:почувши|зачувши).{0,35}\b(звірі|люди|діти|товариші|селяни|вояки)\b", preceding, re.I)
        if reaction:
            return reaction.group(1).capitalize()
    return None


def recent_role(text):
    candidates = names(text)
    return candidates[-1] if candidates else None


def pronoun_speaker(tag, context):
    if not tag or not ATTRIBUTION.search(tag):
        return None
    if len(tag) > 24 and not re.search(r"\b(?:він|вона)\b", tag, re.I):
        return None
    candidates = collections.Counter(name for name in names(context) if " " in name)
    if candidates:
        name, count = candidates.most_common(1)[0]
        if count > 1:
            return name
    return None


def aliases(names):
    """Only merge unambiguous exact name components, retaining the fuller spelling."""
    unique = list(dict.fromkeys(names))
    mapping = {}
    for name in unique:
        words = set(re.split(r"[ -]+", name.casefold()))
        candidates = [other for other in unique if name != other and name != ROLE_UNKNOWN
                      and words < set(re.split(r"[ -]+", other.casefold()))]
        mapping[name] = candidates[0] if len(candidates) == 1 else name
    return mapping


def scene_cues(text, ambient, cooldown):
    low = text.casefold()
    if re.search(r"торговиц|торговел|ринок|ярмар|вулиц|передміст", low):
        ambient = "market"
    elif re.search(r"подвір|паркан|діж[аіу]|огород", low):
        ambient = "quiet"
    elif re.search(r"ліс[іуов]|лісов|ущелин|нор[аіу]|дерев", low):
        ambient = "forest"
    if re.search(r"вечор|вночі|темряв|заснув", low):
        ambient = "night"
    choices = [
        ("dog", r"дзявка|гавка|гарч|пси.*надбіг|пес.*біж"),
        ("clap", r"долоні сплес|плескали|зааплоду"),
        ("splash", r"хлюп|плюсн|(?:скік|скочив|вскочив|ускочив)\w* у (?:діж|вод|розчин)|занурився"),
        ("footsteps", r"кинувся тіка|побіг|помч|забіг|надбіг|мчав"),
        ("rustle", r"шурх|зарився|порпа|кущ|обтріп|дряпа"),
        ("birds", r"пташки спів|щебет|заспівали пташ"),
    ]
    effect = "none"
    for name, pattern in choices:
        if cooldown.get(name, 0) <= 0 and re.search(pattern, low):
            effect = name
            cooldown[name] = 4
            break
    for name in list(cooldown):
        cooldown[name] -= 1
    return ambient, effect


def parsed_rows(answer):
    for offset, char in enumerate(answer):
        if char != "[":
            continue
        try:
            obj, _ = json.JSONDecoder().raw_decode(answer[offset:])
            if isinstance(obj, list):
                return obj
        except ValueError:
            pass
    return []


def cast_identity_lookup(cast):
    """Casefolded name/alias -> canonical cast entry, mirroring map_cast matching."""
    lookup = {}
    for entry in cast:
        for key in [entry["name"], *entry["aliases"]]:
            folded = unicodedata.normalize("NFC", key).strip().casefold()
            if folded and folded not in lookup:
                lookup[folded] = entry
    return lookup


def cast_lines(cast):
    """Render the cast table as prompt lines: Cast: Name (aliases: ...; gender; prominence)."""
    lines = []
    for entry in cast:
        detail = "; ".join(part for part in (
            "aliases: " + ", ".join(entry["aliases"]) if entry["aliases"] else "",
            entry["gender"] or "",
            str(entry["prominence"]) if entry["prominence"] is not None else "",
        ) if part)
        lines.append("Cast: " + entry["name"] + (" (" + detail + ")" if detail else ""))
    return lines


def history_rows(all_groups, index):
    """The previous speaker turns for a group's prompt entry: resolved speaker
    names of already-answered groups where available, else the raw attribution
    tag for the model to judge."""
    rows = []
    for group in all_groups[max(0, index - HISTORY_TURNS):index]:
        row = {"speech": group["text"][:HISTORY_SPEECH_CHARS]}
        if group["role"] != ROLE_UNKNOWN and group["method"] in CONFIRMED_METHODS:
            row["speaker"] = group["role"]
        else:
            row["tag"] = group["tag"]
        rows.append(row)
    return rows


def model_prompt(cast, batch, all_groups):
    """Serialize one model call: instructions, optional cast list, the batch."""
    context = []
    for group in batch:
        entry = {"id": group["id"], "speech": group["text"], "tag": group["tag"],
                 "history": history_rows(all_groups, group["id"])}
        if group["anchor"]:
            entry["explicit_speaker"] = group["anchor"]
        context.append(entry)
    prompt = ("Analyze each Ukrainian literary dialogue separately. Identify the speaker of the marked speech. "
              "Every entry carries the attribution tag and the previous turns as history; a history turn with a "
              "\"speaker\" is confirmed, one with only a \"tag\" must be judged from that tag text. "
              "If explicit_speaker is given, that attribution is confirmed: use it and do not change it. "
              "Distinguish different speakers in a conversation, including collective animal characters. "
              "Do not assign every line to the protagonist. Use canonical Ukrainian names in the nominative. "
              "When a cast list is present, use its canonical names when the speaker matches; do not invent names. "
              "Answer unknown when uncertain. Select one delivery emotion exactly from: " + ", ".join(STYLES) +
              ". Return ONLY a compact JSON array of {\"id\":number,\"speaker\":name,\"emotion\":style}. "
              "Do not repeat or alter the story text. ")
    if cast:
        prompt += "\n" + "\n".join(cast_lines(cast))
    prompt += "\nDialogue and context: " + json.dumps(context, ensure_ascii=False)
    return prompt


def plan_book(data, infer=None):
    # Request-scoped casting config (data["casting"]) wins over the env
    # documents (TTS_CAST_OVERRIDES / TTS_VOICE_MAP_W_*), which win over
    # built-in defaults. A request "narrator" of null means "no pin from the
    # request" and must not erase the env narrator pin.
    request = request_casting(data)
    overrides = merge_overrides(load_overrides(), request.get("overrides"))
    if request.get("narrator") is not None:
        overrides = merge_overrides(overrides, {"narrator": request["narrator"]})
    weights = {**mapping_weights(), **(request.get("weights") or {})}
    scenes, all_groups, chapter_groups = [], [], []
    for chapter in data["chapters"]:
        pieces, ambient, cooldown, groups = [], "forest", {}, []
        inputs = chapter["clips"]
        for i, item in enumerate(inputs):
            spans = split_dialogue(item["text"])
            tag = " ".join(text for text, spoken in spans if not spoken)
            direct = [j for j, (_, spoken) in enumerate(spans) if spoken]
            group = None
            if direct:
                # Context includes the original speech tag and surrounding prose.
                preceding = " ".join(x["text"] for x in inputs[max(0,i-2):i])
                prior_line = inputs[i-1]["text"] if i else ""
                wider = " ".join(x["text"] for x in inputs[max(0,i-5):i])
                anchor = explicit_role(tag, prior_line) or pronoun_speaker(tag,wider)
                # Confidence model: an explicit speech-tag attribution wins
                # outright; recent_role stays a low-confidence cue; the
                # previous speaker is never inherited just because the
                # dialogue continues (blind `previous` fallback removed).
                cue = None if anchor else recent_role(preceding)
                state = "anchor" if anchor else ("rules-cue" if cue else "unknown")
                group = {"id": len(all_groups), "text": " ".join(spans[j][0] for j in direct),
                         "tag": tag, "anchor": anchor, "role": anchor or cue or ROLE_UNKNOWN,
                         "method": state, "confidence": CONFIDENCE[state],
                         "emotion": emotion(item["text"], tag), "pieces": [],
                         "adjacent": i>0 and bool(split_dialogue(prior_line)[0][1])}
                all_groups.append(group)
                groups.append(group)
            for text, spoken in spans:
                if not spoken:
                    ambient, effect = scene_cues(text, ambient, cooldown)
                else:
                    effect = "none"
                # sentence-aware-clip-splitting 2.1: a non-spoken span of a
                # dialogue clip is a speech tag («— сказав Михайло.»), not
                # narration. It keeps its text and stays in the plan's clip
                # list (the Rust save_plan joins every piece to verify the
                # source text) but carries method "tag", so it is never
                # inserted as a synthesizable segment; the Rust side attaches
                # its text to the adjacent spoken piece as tag_text metadata.
                # A clip with no spoken span is plain prose and stays a
                # Narrator narration piece; a tag-less tail the splitter kept
                # whole inside the spoken span (e.g. «— текст — ми!») never
                # becomes a separate piece, so it is not double-handled.
                piece = {"source_id": item["id"], "text": text, "speaker": "Narrator",
                         "emotion": "neutral",
                         "method": "tag" if direct and not spoken else "narration",
                         "ambient": ambient, "effect": effect, "offset_ms": 180}
                pieces.append(piece)
                if spoken:
                    group["pieces"].append(piece)
        scenes.append({"id": chapter["id"], "clips": pieces})
        chapter_groups.append(groups)
    model_rows = 0
    if infer:
        cast = normalize_cast(data.get("cast"))
        lookup = cast_identity_lookup(cast)
        for groups in chapter_groups:
            if not groups:
                continue
            start = 0
            while start < len(groups):
                batch = []
                for group in groups[start:]:
                    if batch and len(model_prompt(cast, batch + [group], all_groups)) > MODEL_PROMPT_CAP:
                        break
                    batch.append(group)
                try:
                    answers = parsed_rows(infer(model_prompt(cast, batch, all_groups)))
                    by_id = {row["id"]:row for row in answers if isinstance(row,dict) and isinstance(row.get("id"),int)}
                    for group in batch:
                        row = by_id.get(group["id"],{})
                        name = clean_role(row.get("speaker"))
                        # An anchor group's speaker is already confirmed: only
                        # its emotion suggestion is taken from the answer.
                        if not group["anchor"] and name != ROLE_UNKNOWN:
                            entry = lookup.get(name.casefold())
                            if entry is not None:
                                # The model named a cast character: the
                                # canonical cast name replaces its answer.
                                group["role"] = entry["name"]
                                group["method"] = "model-cast"
                            else:
                                group["role"] = name
                                group["method"] = "model"
                            group["confidence"] = CONFIDENCE[group["method"]]
                            model_rows += 1
                        # An unknown/empty answer keeps the rules-cue state.
                        if row.get("emotion") in STYLES and (row["emotion"] != "neutral" or group["emotion"] == "neutral"):
                            group["emotion"] = row["emotion"]
                except Exception:
                    pass  # a failed/invalid answer keeps the rules-cue/unknown state
                start += len(batch)
    # Turn-taking: an untagged line between alternating turns belongs to the
    # other participant — but only when both neighboring speakers are
    # identified and distinct, and only as low-confidence evidence that never
    # overrides an anchor or a model answer.
    for i, group in enumerate(all_groups):
        if group["anchor"] or group["tag"] or not group["adjacent"] or i < 2:
            continue
        if group["method"] not in ("unknown", "rules-cue"):
            continue
        previous, earlier = all_groups[i-1], all_groups[i-2]
        if (previous["role"] != ROLE_UNKNOWN and earlier["role"] != ROLE_UNKNOWN
                and previous["role"] != earlier["role"]
                and (group["method"] == "unknown" or group["role"] == previous["role"])):
            group["role"] = earlier["role"]
            group["method"] = "rules-cue"
            group["confidence"] = CONFIDENCE["rules-cue"]
    # The speech tag is direct delivery evidence for every group, whether or
    # not it reached the model.
    for group in all_groups:
        tag_emotion = emotion("", group["tag"])
        if tag_emotion != "neutral":
            group["emotion"] = tag_emotion
    canonical = aliases([g["role"] for g in all_groups])
    for group in all_groups:
        name = canonical[group["role"]]
        for piece in group["pieces"]:
            piece.update(speaker=name, emotion=group["emotion"], method=group["method"],
                         confidence=group["confidence"])
    counts = collections.Counter(piece["speaker"] for scene in scenes for piece in scene["clips"])
    # Gender-aware casting through the curated voice registry: one voice per
    # character, hard gender/language constraints when inference is confident,
    # admin pins always win. Falls back to the legacy engine derivation when
    # the input carries no engines list.
    role_tags = collections.defaultdict(list)
    for group in all_groups:
        role_tags[canonical[group["role"]]].append(group["tag"])
    engines = data.get("engines") or default_engines(data)
    # Book cast table (data["cast"], injected by the bot or carried by the
    # request) is advisory: normalize_cast drops invalid shapes/entries and
    # never raises; a matched entry's gender/age then beat local inference
    # but not explicit overrides (see map_cast).
    casting = map_cast(
        [{"name": name, "clips": count, "tags": role_tags.get(name, []),
          "narrator": name == "Narrator"} for name, count in counts.most_common()],
        engines, language=data.get("language") or os.environ.get("TTS_BOOK_LANGUAGE") or "uk",
        overrides=overrides, weights=weights, cast=normalize_cast(data.get("cast")))
    assignments = {name: (row["engine"], row["voice"]) for name, row in casting.items()}
    for scene in scenes:
        for piece in scene["clips"]:
            engine, voice = assignments[piece["speaker"]]
            piece["prefs"] = {"engine":engine,"voice":voice,"style":piece["emotion"] if engine.startswith("liltts") else "neutral",
                              "speed":1.0,"format":"wav"}
    # Spoken-clip counts per attribution method, for the review queue and the
    # provider metadata. "tag" pieces are attribution metadata, not evidence:
    # excluded just like the "narration" pieces they were indistinguishable
    # from before sentence-aware-clip-splitting 2.1.
    stats = collections.Counter(piece["method"] for scene in scenes for piece in scene["clips"]
                                if piece["method"] not in ("narration", "tag"))
    return {"chapters":scenes,"cast":[{"name":name,"engine":row["engine"],"voice":row["voice"],"clips":counts[name],
                                        "gender":row["gender"],"gender_method":row["gender_method"],
                                        "gender_confidence":row["gender_confidence"],"gender_conflict":row["gender_conflict"]}
                                        for name,row in casting.items()],
            "attribution_stats":{method: stats.get(method, 0) for method in METHODS},
            "analyzer":("RKLLM + Ukrainian speech rules" if model_rows else "Ukrainian speech rules") + " + registry casting",
            "dialogue_groups":len(all_groups),"model_groups":model_rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rkllm", type=Path)
    args = parser.parse_args()
    data = json.loads(args.input.read_text(encoding="utf-8"))
    sdk = model = None
    if args.rkllm:
        path = args.rkllm.resolve()
        try:
            os.chdir(path)
            sys.path.insert(0,str(path))
            import flask_server as sdk
            model=sdk.RKLLM(str(path/"qwen2.5-1.5b.rkllm"),platform="rk3588")
        except Exception:
            model=None
    def infer(prompt):
        sdk.global_text=[]
        sdk.global_state=-1
        model.run("user",False,prompt)
        return "".join(sdk.global_text)
    try:
        result = plan_book(data, infer if model else None)
        args.output.resolve().write_text(json.dumps(result,ensure_ascii=False),encoding="utf-8")
    finally:
        if model:
            model.release()


if __name__ == "__main__":
    main()
