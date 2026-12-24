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
