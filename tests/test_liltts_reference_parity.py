"""Parity of the ported utterance layer and the wired stress chain against the pinned
lilTTS source (`.cache/liltts/src`, rev d8733ce — byte-identical to the reference sandbox
tts.skravchenko.dev).

These tests need the pinned source on disk and its dependencies (torch for
`liltts.speak`); they SKIP when unavailable (CI checks out no `.cache`), while
tests/test_liltts_utterance.py and tests/test_liltts_stress_bridge.py cover the same
logic CI-safely. Texts avoid digits: num2words is not installed in every env and the
reference normalize() imports it at call time for numbers.
"""
import gzip
import inspect
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
CACHE_SRC = ROOT / ".cache" / "liltts" / "src"
LEXICON_FILE = ROOT / ".cache" / "models" / "liltts" / "stress.bin.gz"

try:
    if CACHE_SRC.is_dir() and str(CACHE_SRC) not in sys.path:
        sys.path.insert(0, str(CACHE_SRC))
    from liltts import speak as reference_speak
    from liltts import stress_lite
    from liltts.text import UnreadableText, phonemize
    HAVE_REFERENCE = True
except Exception:
    HAVE_REFERENCE = False

from src.engines import liltts_utterance as ported
from src.engines.ukrainian_stress import (ACUTE, ACUTE_ACCENT, MODIFIER_PRIME, UkrainianFrontEnd,
                                          build_liltts_frontend)

A = chr(0x301)
PRIME = chr(0x2C8)

PROSE_3_SENTENCES = ("Вони йшли повз зруйновані будинки. "
                     "Тонку чорну тканину евакуаційного риштовання вітер піднімав угору. "
                     "Ніхто не говорив.")
ABBREVIATION_TEXT = "Див. проф. Іванова у вул. Хрещатик. Він прийшов."

SPLIT_TEXTS = [
    "Див. проф. Іванова у вул. Хрещатик, 5. Він прийшов о 5 год.",
    "Він сміявся. Ха-ха! Вона теж.",
    "Ха-ха! Він прийшов.",
    "Він прийшов",
    "Три речення. Друге речення тут. І третє.",
    "Він прийшов о 5 год. І. Петренко сказав. Доц. Сидоренко відповів.",
    "   ",
    "Він сказав: привіт",
    "Раз, два, три. Чотири; п'ять— шість. Сім…",
]
CUT_PIECES = ["раз, два, три", "раз; два— три", "слово слово слово слово", "однослово",
              "ааа, ббб; ввв— ггг, ддд"]


class LastVowelNeural:
    """Stands in for the neural tagger: marks замок/кобур on their last vowel."""

    def annotate(self, text, mark=ACUTE):
        return text.replace("замок", "замо" + mark + "к").replace("кобур", "кобу" + mark + "р")

    def analyze(self, text, mark=ACUTE):
        return {"text": self.annotate(text, mark), "words": []}


@unittest.skipUnless(HAVE_REFERENCE, "pinned liltts source (with torch) not importable")
class UtteranceParityTest(unittest.TestCase):
    def test_split_sentences_matches_reference(self):
        for text in SPLIT_TEXTS:
            self.assertEqual(ported.split_sentences(text), reference_speak.split_sentences(text), text)

    def test_add_final_mark_matches_reference(self):
        for text in SPLIT_TEXTS:
            self.assertEqual(ported.add_final_mark(text), reference_speak.add_final_mark(text), text)

    def test_cut_piece_matches_reference(self):
        for piece in CUT_PIECES:
            try:
                expected = reference_speak.cut_piece(piece)
            except ValueError as error:
                expected = f"ValueError: {error}"
            try:
                actual = ported.cut_piece(piece)
            except ValueError as error:
                actual = f"ValueError: {error}"
            self.assertEqual(actual, expected, piece)

    def test_limit_peak_matches_reference(self):
        import numpy as np
        for samples in (np.array([0.5, -1.5], dtype=np.float32), np.array([0.99], dtype=np.float32),
                        np.array([0.1], dtype=np.float32), np.array([], dtype=np.float32)):
            self.assertTrue(np.array_equal(ported.limit_peak(samples.copy()),
                                           reference_speak.limit_peak(samples.copy())))

    def test_ported_source_is_verbatim(self):
        for name in ("add_final_mark", "_is_laughter", "split_sentences", "cut_piece", "limit_peak"):
            self.assertEqual(inspect.getsource(getattr(ported, name)),
                             inspect.getsource(getattr(reference_speak, name)), name)


@unittest.skipUnless(HAVE_REFERENCE and LEXICON_FILE.is_file(),
                     "pinned liltts source or stress.bin.gz not available")
class StressChainParityTest(unittest.TestCase):
    """The wired chain (front-end -> reference phonemize) against the real lexicon."""

    @classmethod
    def setUpClass(cls):
        cls.lexicon = stress_lite.install(gzip.decompress(LEXICON_FILE.read_bytes()))
        cls.dictionary = stress_lite.DictionaryStress(cls.lexicon, stress_symbol=ACUTE)

    def front(self, neural=None):
        return UkrainianFrontEnd(mark=MODIFIER_PRIME, neural=neural, dictionary=self.dictionary)

    def test_author_marks_survive_phonemize_and_override_dictionary(self):
        # замок is a heteronym: the dictionary first-reading stresses the FIRST vowel,
        # the author mark sits on the SECOND — the model must see the author's reading.
        dictionary_reading = phonemize("Він бачить замок.")
        expected = phonemize("Він бачить замо" + PRIME + "к.")
        self.assertNotEqual(dictionary_reading.stress, expected.stress)
        for author_mark in (A, ACUTE_ACCENT, PRIME):
            text = "Він бачить замо" + author_mark + "к."
            phones = phonemize(self.front()(text))
            self.assertEqual(phones.ids, expected.ids, hex(ord(author_mark)))
            self.assertEqual(phones.stress, expected.stress, hex(ord(author_mark)))

    def test_heteronym_gets_neural_reading_not_dictionary_first(self):
        neural_reading = phonemize(self.front(LastVowelNeural())("Він бачить замок."))
        expected = phonemize("Він бачить замо" + PRIME + "к.")
        dictionary_reading = phonemize("Він бачить замок.")
        self.assertEqual(neural_reading.stress, expected.stress)
        self.assertNotEqual(neural_reading.stress, dictionary_reading.stress)

    def test_out_of_dictionary_word_receives_mark_via_neural(self):
        text = "Він несе кобур."
        self.assertEqual(self.dictionary("кобур"), "кобур")  # really out of the dictionary
        dictionary_only = self.front()(text)
        self.assertNotIn(PRIME, dictionary_only.split()[-1])
        with_neural = self.front(LastVowelNeural())(text)
        self.assertIn("кобу" + PRIME + "р", with_neural)
        self.assertNotEqual(phonemize(with_neural).stress, phonemize(dictionary_only).stress)

    def test_marks_do_not_change_symbol_count(self):
        # measure() in the bridge counts phonemized symbols; marks are prosody-only, so
        # annotating must not change the count (verbalizer aside, it is off here)
        text = "Він бачить замок і читає книгу."
        self.assertEqual(len(phonemize(self.front(LastVowelNeural())(text)).ids),
                         len(phonemize(text).ids))

    def test_build_liltts_frontend_end_to_end(self):
        with mock.patch.dict(os.environ, {"TTS_VERBALIZER": "off"}, clear=True):
            front = build_liltts_frontend(dictionary=self.dictionary)
        annotated = front("Мова звучить красиво.")
        self.assertIn(PRIME, annotated)
        phones = phonemize(annotated)
        self.assertTrue(any(level > 0 for level in phones.stress))

    def test_chunking_with_real_measure_matches_reference_semantics(self):
        def measure(value):
            try:
                return len(phonemize(value).ids)
            except UnreadableText:
                return 0
        cap = 512 - ported.BROWSER_MARGIN  # max_tokens - 12, speak.py:229
        parts = ported.plan_utterances(self.front()(PROSE_3_SENTENCES), measure, cap)
        self.assertEqual(len(parts), 3)  # analyst: the old 150-symbol cutter gave 4
        parts = ported.plan_utterances(self.front()(ABBREVIATION_TEXT), measure, cap)
        self.assertEqual(len(parts), 2)  # analyst: the old regex split gave 5


if __name__ == "__main__":
    unittest.main()
