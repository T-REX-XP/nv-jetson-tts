"""Reference utterance layer for the lilTTS bridge, ported verbatim from the pinned source.

The pinned lilTTS front-end (rev d8733ce, `.cache/liltts/src`, pinned in
src/prepare/prepare.py) is byte-identical to the reference sandbox tts.skravchenko.dev.
Its text-to-utterance layer lives in `liltts/speak.py`, but that module imports torch and
`liltts.network` at module level (speak.py:5-9) and the bridge runs on ONNX Runtime only,
so the layer is ported here verbatim (line citations per block) instead of imported:

- PEAK / BROWSER_MARGIN and the sentence-splitting constants: speak.py:11-23
- add_final_mark: speak.py:123-134
- _is_laughter: speak.py:136-140
- split_sentences: speak.py:142-165 (abbreviation/initial-aware via _OPEN_END; written
  laughter is joined to neighbouring sentences instead of being spoken alone)
- cut_piece: speak.py:173-183 (over-long pieces cut at commas/semicolons/dashes first,
  then halved between words)
- limit_peak: speak.py:185-191

The bridge additions below mirror the reference driver semantics: plan_utterances ports
speak()'s cutting loop (speak.py:229 cap = symbol_limit - BROWSER_MARGIN; :245-272 say()
skips unreadable pieces, keeps pieces within the cap and re-cuts over-long ones, also on
TooManyFrames :263-272; :274-276 add_final_mark then split_sentences); assemble_clip ports
:speak.py:284 `limit_peak(np.concatenate(waves))` — one peak limit over the whole clip and
no inserted silence; part_pause_ms keeps any pause configurable with default 0 for liltts;
TooManyFrames mirrors liltts/network.py:31-32 (config.py defaults: symbol_limit 512,
frame_limit 3000, frame_shift_samples 256).

tests/test_liltts_reference_parity.py checks this port against the pinned source whenever
that source is importable (it needs torch), so port and reference cannot drift silently.
"""

import re

import numpy as np

PEAK = 0.99
BROWSER_MARGIN = 12     # the browser client keeps this many symbols below the limit; both must cut alike

_SPACE = r"[\s﻿]"
_CAPITAL = "A-ZА-ЯІЇЄҐ"
_CLOSERS = ".!?…"
_BOUNDARY = re.compile(rf"""(?:(?<=[{_CLOSERS}])|(?<=[{_CLOSERS}]["')\]]))[ ](?=["'(\[]?[{_CAPITAL}0-9])""")
_ABBREVIATIONS = ("проф", "акад", "доц", "вул", "просп", "ім", "напр", "див", "св", "мр", "dr", "mr", "mrs", "prof",
                  "e.g", "a.m", "p.m")
# A full stop after an abbreviation or an initial does not end a sentence.
_OPEN_END = re.compile(rf"(?<![\w'])(?:{'|'.join(map(re.escape, _ABBREVIATIONS))}|[{_CAPITAL}])\.$", re.IGNORECASE)
_LAUGH = re.compile(r"х[ае]?(?:-х[ае]?)*", re.IGNORECASE)
_NOT_LETTERS = re.compile(r"^[\W\d_]+|[\W\d_]+$")

def add_final_mark(text):
    """Close a text that just stops, so its last sentence is read with a falling end."""
    core = re.sub(rf"{_SPACE}+$", "", text)
    if not core:
        return text
    tail = re.split(rf"{_SPACE}+", core)[-1]
    if any(c.isalnum() for c in tail):
        closed = tail.rstrip("\"'”’)]»")[-1:] in tuple(".!?…,;:")
    else:
        closed = any(c in tail for c in _CLOSERS) or tail in (",", ";", ":")
    return text if closed else core + "."


def _is_laughter(sentence):
    words = [_NOT_LETTERS.sub("", word) for word in sentence.split(" ")]
    words = [word for word in words if word]
    return bool(words) and all(_LAUGH.fullmatch(word) for word in words)


def split_sentences(text):
    text = re.sub(rf"{_SPACE}+", " ", text).strip(" ")
    sentences, pending = [], ""
    for piece in _BOUNDARY.split(text):
        pending = f"{pending} {piece}" if pending else piece
        if not _OPEN_END.search(pending):
            sentences.append(pending)
            pending = ""
    if pending:
        sentences.append(pending)
    sentences = [s for s in sentences if any(c.isalnum() for c in s)]

    # Written laughter is never spoken alone: it leans on the sentence before it and pulls
    # the next one in; at the very start it leans on the first real sentence.
    results, prefix, join_next = [], "", False
    for sentence in sentences:
        if _is_laughter(sentence):
            if results:
                results[-1] += " " + sentence
                join_next = True
            else:
                prefix = f"{prefix} {sentence}" if prefix else sentence
        elif join_next:
            results[-1] += " " + sentence
            join_next = False
        else:
            results.append(f"{prefix} {sentence}" if prefix else sentence)
            prefix = ""
    return results or ([prefix] if prefix else [])


def cut_piece(piece):
    """Smaller parts of a piece that is too long for one utterance."""
    parts = re.split(r"(?<=[,;:—])\s+", piece)
    if len(parts) > 1:
        return parts
    words = piece.split()
    if len(words) < 2:
        raise ValueError(f"a single word is too long to be spoken: {piece[:40]!r}")
    middle = (len(words) + 1) // 2
    return [" ".join(words[:middle]), " ".join(words[middle:])]


def limit_peak(samples, peak=PEAK):
    """Scale the audio down when it exceeds ``peak``; never up."""
    if peak is None or not len(samples):
        return samples
    # Compared as float32, the type of the samples: a peak of exactly 0.99 is left alone.
    loudest, peak = np.abs(samples).max(), np.float32(peak)
    return samples * (peak / loudest) if loudest > peak else samples


# --- bridge additions (reference driver semantics, citations above) ---

class TooManyFrames(ValueError):
    """An utterance would be longer than the frame limit; the caller may split the text.

    Mirrors liltts.network.TooManyFrames (network.py:31-32). The bridge raises it when a
    part exceeds the symbol limit, when the model reports more frames than frame_limit
    (the sum of the `durations` output — the network.py:629 condition) or when the ONNX
    run fails with the measured over-long-input shape mismatch, so the render loop re-cuts
    the part smaller (speak.py:263-272) instead of failing or silently clamping.
    """


def plan_utterances(text, measure, cap):
    """Cut text of any length into utterance-sized parts — the speak() cutting driver.

    Port of liltts.speak.speak()'s splitting loop (speak.py:245-276) without speed tags,
    focus marks or synthesis: add_final_mark() closes an unpunctuated tail, split_sentences()
    splits abbreviation/initial-aware, and each sentence is kept whole when
    measure(sentence) <= cap, otherwise re-cut by cut_piece() (commas/semicolons/dashes
    first, then halved between words). `measure` returns the phonemized symbol count with
    BOS/EOS included — speak.py compares len(phonemes) against the cap the same way — and
    0 for unreadable pieces, which are skipped like say()'s `except UnreadableText: return`
    (speak.py:248-249). A single word over the cap raises ValueError from cut_piece, as in
    the reference.
    """
    parts = []

    def say(piece):
        count = measure(piece)
        if count <= 0:
            return
        if count <= cap:
            parts.append(piece)
            return
        for part in cut_piece(piece):
            say(part)

    for sentence in split_sentences(add_final_mark(text)):
        say(sentence)
    return parts


def assemble_clip(parts, rate, pause_ms=0.0, peak=PEAK):
    """Concatenate per-part float waves and limit the peak once over the whole clip.

    Reference semantics: speak.py:284 `limit_peak(np.concatenate(waves), peak)` — one global
    scale-down (never up), so loudness stays consistent across parts instead of jumping per
    part. `pause_ms` inserts a pause between parts; the reference inserts none (web/worker.js
    plays each chunk on the very sample the previous one ends), so the default is 0.
    """
    pieces = []
    pause = np.zeros(int(rate * pause_ms / 1000.0), dtype=np.float32) if pause_ms > 0 else None
    for index, part in enumerate(parts):
        if index and pause is not None and len(pause):
            pieces.append(pause)
        pieces.append(np.asarray(part, dtype=np.float32).reshape(-1))
    if not pieces:
        return np.empty(0, dtype=np.float32)
    return limit_peak(np.concatenate(pieces), peak)


def part_pause_ms(engine, configured=None):
    """Inter-part pause in milliseconds for `engine`; TTS_PART_PAUSE_MS overrides the default.

    Default 0 for liltts engines (the reference inserts no silence between utterances,
    speak.py:284 / web/worker.js), 120 for the other bridge engines (historical behavior,
    unchanged unless configured). `configured` is the raw env value; empty means default.
    """
    if configured is not None and str(configured).strip():
        return float(str(configured).strip())
    return 0.0 if str(engine).startswith("liltts-") else 120.0


# --- Inline prosody tags: [speed=X]…[/speed] -------------------------------------------------
# Reference semantics extracted from the sandbox bundle (sandbox-ref/gaps.md "Prosody
# controls"): the only tag type is speed; syntax/nesting/range per speak.py:24 (:194-211
# read_speed_tags) and worker.js:268-288; per-symbol speed tensor per speak.py:256-261 /
# worker.js:352-355; MARK = text.py:30. read_speed_tags is a verbatim port; the word-anchor
# helpers are bridge additions (see word_anchors docstring).

MARK = "\ue000"  # liltts/text.py:30 — private-use, not spoken; phonemize turns it into Phonemes.marks
SPEED_RANGE = (0.25, 4.0)  # speak.py:213-214 / network.py:27 — the model validates every value
_SPEED_TAG = re.compile(r"\[(?:speed=([0-9]*\.?[0-9]+)|(/speed))\]", re.IGNORECASE)
_WORD = re.compile(r"\S*[\w]\S*")  # tokens with at least one word char (punctuation-only spans are not words)


def read_speed_tags(text):
    """Verbatim port of liltts.speak.read_speed_tags (speak.py:194-211).

    Text with ``[speed=0.8]`` ... ``[/speed]`` tags -> (the text without them, the changes
    of speed). A change is (number of non-space characters before it, factor in force from
    there on). Tags may be nested: a closing tag returns to the factor that was in force
    before its opening tag. A stray closing tag or a factor outside SPEED_RANGE is an error.
    """
    plain, changes, stack, seen, last = [], [], [1.0], 0, 0
    for tag in _SPEED_TAG.finditer(text):
        between = text[last:tag.start()]
        plain.append(between)
        seen += len("".join(between.split()))
        last = tag.end()
        if tag.group(2):
            if len(stack) == 1:
                raise ValueError("a closing [/speed] without an opening [speed=...]")
            stack.pop()
        else:
            factor = float(tag.group(1))
            if not SPEED_RANGE[0] <= factor <= SPEED_RANGE[1]:
                raise ValueError(f"speed {factor} is outside {SPEED_RANGE}")
            stack.append(factor)
        changes.append((seen, stack[-1]))
    plain.append(text[last:])
    return "".join(plain), changes


def word_anchors(plain, changes):
    """Map speed changes to word anchors: [(word index the factor takes effect from, factor)].

    The reference inserts MARK at the exact non-space char position and phonemize remembers
    it as the first symbol of the FOLLOWING word (text.py:30: inside a word a mark counts as
    standing after that word). Anchoring by word index lets the bridge insert the marks
    AFTER the stress front-end ran — the front-end rewrites text (verbalizer rewrites,
    stress-mark insertions), which would invalidate raw char offsets — with the same
    effective semantics: a tag before a word affects that word, a tag inside a word affects
    the next one. Changes that would land past the last word affect nothing and are
    dropped; changes at position 0 are returned separately by the caller (they fold into
    the initial factor, as speak.py:marked does for a piece's first change).
    """
    words = list(_WORD.finditer(plain))
    # Non-space start index of each word, counting ALL non-space chars (punctuation
    # tokens included) so positions align with read_speed_tags' `seen` counting.
    starts, seen, pos = [], 0, 0
    for word in words:
        seen += len("".join(plain[pos:word.start()].split()))
        starts.append(seen)
        seen += len(word.group())
        pos = word.end()
    anchors = []
    for at, factor in changes:
        if at <= 0:
            continue  # folds into the initial factor (speak.py:marked start factor)
        index = None
        for i, start in enumerate(starts):
            if at <= start:
                index = i  # at or before this word's first char -> this word
                break
            if start < at < start + len(words[i].group()):
                index = i + 1  # inside the word -> stands after it (text.py:30)
                break
        if index is not None and index < len(words):
            anchors.append((index, factor))
    return anchors


def initial_factor(changes):
    """Factor in force at text start: the last position-0 change's factor, else 1.0."""
    factor = 1.0
    for at, value in changes:
        if at <= 0:
            factor = value
    return factor


def insert_word_marks(text, anchors):
    """Insert MARK before the word at each anchor index (whitespace-preserving).

    `anchors` are word indices into THIS text (the caller guarantees the word framing is
    unchanged since anchoring — true for the stress front-end's ˈ insertions; a verbalizer
    that splits number-words would shift indices, see module notes). Several anchors may
    share one word (nested tags at one position): one MARK per anchor, in order.
    """
    if not anchors:
        return text
    per_word = {}
    for index, _factor in anchors:
        per_word[index] = per_word.get(index, 0) + 1
    out, last = [], 0
    for i, word in enumerate(_WORD.finditer(text)):
        if i in per_word:
            out.append(text[last:word.start()])
            out.append(MARK * per_word[i])
            last = word.start()
    out.append(text[last:])
    return "".join(out)


def symbol_speed(speed, start_factor, later, marks, count):
    """Per-symbol speed values — speak.py:256-261 / worker.js:352-355.

    steps = [0] + marks + [count]; each segment gets clamp(speed * factor, 0.25, 4).
    Returns a list of `count` floats, or one float when every segment shares a single
    value (the ONNX speed input accepts length 1 or N — export.py:306-308).
    `later` must hold exactly one factor per mark (the caller's queue guarantees it).
    """
    marks = sorted(marks)
    if len(later) != len(marks):
        raise ValueError(f"speed plan has {len(later)} factors for {len(marks)} marks")
    steps = [0] + marks + [count]
    factors = [start_factor] + list(later)
    values = []
    for factor, start, stop in zip(factors, steps, steps[1:]):
        clamped = min(max(speed * factor, SPEED_RANGE[0]), SPEED_RANGE[1])
        values.extend([clamped] * max(0, stop - start))
    if not values:
        return float(speed)
    if len(set(values)) == 1:
        return values[0]
    return values


def emotion_feed(styles, emotion, style_id):
    """Map an emotion request to (style id, strength, style_weights) for the ONNX feed.

    Pure helper (no Runtime needed). Reference worker.js:348-376 / ui-script:330-356:
    the mix vector is 1-indexed over the config styles ([0] = no emotion, left at 0), raw
    weights in [-1, 1] with no normalization (negatives subtract; the model caps the mix
    norm itself, network.py:79-93). Any non-zero weight overrides the discrete style id
    (export.py:199-216), so a non-empty mix forces style 0; an all-zero mix falls back to
    the discrete style id. `styles` is the config styles list (index 0 = "neutral").
    Returns (style_id, strength, weights) where weights is a [1, len(styles)+1] float32
    array, or None when the mix is empty/all-zero (caller feeds zeros).
    """
    mix = (emotion or {}).get("mix") or {}
    strength = float((emotion or {}).get("strength") or 1.0)
    if not any(abs(float(w)) > 1e-6 for w in mix.values()):
        return style_id, strength, None
    weights = np.zeros((1, len(styles) + 1), dtype=np.float32)
    for tag, weight in mix.items():
        if tag not in styles or tag == styles[0]:
            raise ValueError(f"unknown emotion style: {tag}")
        weights[0, styles.index(tag) + 1] = float(weight)
    return 0, strength, weights
