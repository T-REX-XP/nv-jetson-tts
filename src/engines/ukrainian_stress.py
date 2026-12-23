"""Shared Ukrainian stress front-end for the TTS engines.

Priority chain (highest first): explicit/author overrides, context-aware neural
tagging (lilstressor-uk ONNX), dictionary fill (ukrainian-word-stress or a
liltts lexicon), optional naholos hybrid tagger. Every word gets at most one
stress mark; engines adapt the mark character (U+0301 for Supertonic, U+00B4
for the Holos/liltts IPA pipeline).

Environment (all optional):
  TTS_STRESS_NEURAL=1     enable the neural tagger (needs the ONNX model, see
                          src/prepare/prepare.py lilstressor)
  TTS_LILSTRESSOR_DIR=…   model directory override (default <repo>/.cache/models/lilstressor-uk)
  TTS_STRESS_OVERRIDES=…  per-book JSON {word: marked-form} overrides
  TTS_STRESS_NAHOLOS=…    naholos mode (hybrid/model/dictionary); needs the
                          optional heavy `naholos` package (torch) — offline use
"""
import json
import os
import re
import time
import unicodedata
from pathlib import Path

ACUTE = "́"  # combining acute, emitted after the stressed vowel
ACUTE_ACCENT = "´"  # U+00B4, used by the liltts/Holos pipeline
MODIFIER_PRIME = "ˈ"  # U+02C8
MARKS = ACUTE + ACUTE_ACCENT + MODIFIER_PRIME
WORD = re.compile(r"[А-Яа-яІіЇїЄєҐґ́´ˈ]+(?:['’ʼ`-][А-Яа-яІіЇїЄєҐґ́´ˈ]+)*")


def repo_root():
    return Path(__file__).resolve().parents[2]


def strip_marks(word):
    for mark in MARKS:
        word = word.replace(mark, "")
    return word


def mark_positions(marked):
    """Plain-character offsets after which a mark follows in `marked`."""
    positions, plain = [], 0
    for character in marked:
        if character in MARKS:
            positions.append(plain)
        else:
            plain += 1
    return positions


def apply_marks(word, positions, mark=ACUTE):
    for position in sorted(set(positions), reverse=True):
        word = word[:position] + mark + word[position:]
    return word


def normalize_marks(marked):
    return marked.replace(ACUTE_ACCENT, ACUTE).replace(MODIFIER_PRIME, ACUTE)


def load_overrides(path):
    """{word: marked-form} JSON; accepts any mark character, validates spelling."""
    path = Path(path)
    if not path.is_file():
        return {}
    overrides = {}
    for word, marked in json.loads(path.read_text(encoding="utf-8")).items():
        marked = normalize_marks(marked)
        if strip_marks(marked).casefold() != strip_marks(word).casefold() or ACUTE not in marked:
            raise ValueError(f"Invalid stress override for {word}")
        overrides[strip_marks(word).casefold()] = marked
    return overrides


def implicit_overrides(text):
    """Author-placed marks in the source text become top-priority overrides."""
    found = {}
    for match in WORD.finditer(text):
        word = match.group()
        if any(mark in word for mark in MARKS):
            marked = normalize_marks(word)
            plain = strip_marks(marked)
            if ACUTE in marked and plain.casefold() not in found:
                found[plain.casefold()] = marked
    return found


def neural_model_dir():
    configured = os.environ.get("TTS_LILSTRESSOR_DIR", "").strip()
    if configured:
        return Path(configured)
    cache = repo_root() / ".cache" / "models" / "lilstressor-uk"
    return cache if (cache / "model.onnx").is_file() else None


def neural_enabled():
    return os.environ.get("TTS_STRESS_NEURAL", "").strip().lower() not in ("", "0", "off", "false", "no")


class NeuralStress:
    """Context-aware sentence-level stress via lilstressor-uk (ONNX Runtime, CPU)."""

    def __init__(self, model_dir=None, threads=1):
        from lilstressor import OnnxStressor  # pip: lilstressor-uk (MIT code)
        model_dir = Path(model_dir) if model_dir else neural_model_dir()
        if model_dir is None or not (model_dir / "model.onnx").is_file():
            raise FileNotFoundError(
                "lilstressor-uk model.onnx missing; run: python src/prepare/prepare.py lilstressor")
        self.stressor = OnnxStressor.from_pretrained(str(model_dir), threads=threads)

    def annotate(self, text, mark=ACUTE):
        return self.stressor.stress_text(text, mark=mark)

    def analyze(self, text, mark=ACUTE):
        return self.stressor.analyze(text, mark=mark)


def build_neural_from_env(threads=1):
    """NeuralStress when TTS_STRESS_NEURAL is on and the model loads, else None."""
    if not neural_enabled():
        return None
    try:
        return NeuralStress(threads=threads)
    except Exception as error:
        print(f"Neural stress unavailable: {error}", flush=True)
        return None


class UkrainianFrontEnd:
    """Override > neural > dictionary > naholos chain with per-word attribution."""

    def __init__(self, mark=ACUTE, overrides=None, overrides_path=None, neural=None,
                 dictionary=None, naholos_mode=None, threads=1):
        self.mark = mark
        self.overrides = dict(overrides or {})
        if overrides_path:
            self.overrides.update(load_overrides(overrides_path))
        self.neural = neural
        self.dictionary = dictionary  # callable(word) -> ACUTE-marked or unchanged word
        self.naholos = None
        if naholos_mode:
            from naholos import Naholos  # optional heavy dependency (torch), offline use
            self.naholos = Naholos(mode=naholos_mode)
        self.stats = {}

    @classmethod
    def from_env(cls, mark=ACUTE, dictionary=None, threads=1):
        overrides_path = os.environ.get("TTS_STRESS_OVERRIDES", "").strip() or None
        naholos_mode = os.environ.get("TTS_STRESS_NAHOLOS", "").strip().lower() or None
        return cls(mark=mark, overrides_path=overrides_path,
                   neural=build_neural_from_env(threads=threads),
                   dictionary=dictionary, naholos_mode=naholos_mode)

    def __call__(self, text):
        """Drop-in alias so the front-end replaces callable stress providers."""
        return self.annotate(text)

    def annotate(self, text):
        started = time.perf_counter()
        text = unicodedata.normalize("NFC", text)
        # Author-placed marks are occurrence-level overrides (heteronyms like
        # за́мок/замо́к may need different stress per occurrence), so target them
        # by (word form, occurrence index) instead of applying them globally.
        targets, seen = {}, {}
        for match in WORD.finditer(text):
            word = match.group()
            key = strip_marks(word).casefold()
            seen[key] = seen.get(key, 0) + 1
            if any(mark in word for mark in MARKS):
                targets[(key, seen[key])] = normalize_marks(word)
        counts = {"override": 0, "neural": 0, "dictionary": 0, "naholos": 0, "unmarked": 0}
        unmarked = []
        neural_ms = 0.0
        if self.neural is not None:
            tick = time.perf_counter()
            text = self.neural.annotate(text, mark=self.mark)
            neural_ms = (time.perf_counter() - tick) * 1000
        seen = {}

        def fill(match):
            word = match.group()
            plain = strip_marks(word)
            key = plain.casefold()
            seen[key] = seen.get(key, 0) + 1
            marked = targets.get((key, seen[key])) or self.overrides.get(key)
            if marked is not None:
                counts["override"] += 1
                return apply_marks(plain, mark_positions(marked), self.mark)
            if any(mark in word for mark in MARKS):
                counts["neural"] += 1
                return word
            if self.dictionary is not None:
                filled = normalize_marks(self.dictionary(plain))
                if ACUTE in filled:
                    counts["dictionary"] += 1
                    return filled if self.mark == ACUTE else filled.replace(ACUTE, self.mark)
            if self.naholos is not None:
                filled = self.naholos(plain)
                if ACUTE in filled:
                    counts["naholos"] += 1
                    return filled if self.mark == ACUTE else filled.replace(ACUTE, self.mark)
            counts["unmarked"] += 1
            if len(unmarked) < 25:
                unmarked.append(plain)
            return word

        result = WORD.sub(fill, text)
        total_ms = (time.perf_counter() - started) * 1000
        self.stats = {"words": sum(counts.values()), "counts": counts, "neural_ms": round(neural_ms, 2),
                      "total_ms": round(total_ms, 2), "unmarked_sample": unmarked}
        return result
