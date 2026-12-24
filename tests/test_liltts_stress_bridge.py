"""Stress-chain wiring tests for the lilTTS bridge (Task 1).

Covers the UkrainianFrontEnd configuration the bridge uses for liltts engines
(build_liltts_frontend: mark convention U+02C8 after the vowel, neural over dictionary,
author marks on top, dictionary as fallback). Pure logic with fake neural/dictionary
stages — no ONNX models, no model files: CI-safe. End-to-end survival of the marks
through the reference phonemize() is checked in tests/test_liltts_reference_parity.py.
"""
import os
import re
import unittest
from unittest import mock

from src.engines.ukrainian_stress import (ACUTE, ACUTE_ACCENT, MARKS, MODIFIER_PRIME,
                                          UkrainianFrontEnd, build_liltts_frontend,
                                          mark_positions, strip_marks)

A = chr(0x301)
PRIME = chr(0x2C8)
VOWELS = "аеєиіїоуюя"
CYRILLIC_WORD = r"[А-Яа-яІіЇїЄєҐґ]{3,}"
WORD_WITH_MARKS = re.compile(r"[А-Яа-яІіЇїЄєҐґ" + "".join(re.escape(m) for m in MARKS) + r"]+")


def find_word(result, plain):
    """The marked token of `result` whose plain form is `plain` (punctuation excluded)."""
    return next(w for w in WORD_WITH_MARKS.findall(result) if strip_marks(w) == plain)


def marked(word, vowel_index, mark=A):
    """Insert `mark` after the vowel_index-th character of word."""
    return word[:vowel_index + 1] + mark + word[vowel_index + 1:]


class FakeNeural:
    """Stands in for NeuralStress: marks every multisyllabic word on its LAST vowel and
    leaves already-marked words alone (a well-behaved tagger)."""

    def annotate(self, text, mark=ACUTE):
        def mark_word(match):
            word = match.group()
            if any(m in word for m in MARKS):
                return word
            vowels = [i for i, c in enumerate(word) if c in VOWELS]
            if len(vowels) < 2:
                return word
            i = vowels[-1]
            return word[:i + 1] + mark + word[i + 1:]
        return re.sub(CYRILLIC_WORD, mark_word, text)

    def analyze(self, text, mark=ACUTE):
        return {"text": self.annotate(text, mark), "words": []}


def first_reading_dictionary(word):
    """Dictionary first-reading: замок -> за́мок (stress on the FIRST vowel)."""
    return marked(word, 1) if word.casefold() == "замок" else word


class HeteronymTest(unittest.TestCase):
    def test_neural_reading_wins_over_dictionary_first_reading(self):
        front = UkrainianFrontEnd(mark=MODIFIER_PRIME, neural=FakeNeural(),
                                  dictionary=first_reading_dictionary)
        result = front.annotate("Він бачить замок.")
        # neural marks замок on its LAST vowel (замо́к), not the dictionary first reading
        self.assertIn(marked("замок", 3, PRIME), result)
        self.assertNotIn(marked("замок", 1, PRIME), result)
        self.assertNotIn(marked("замок", 1, A), result)
        self.assertGreaterEqual(front.stats["counts"]["neural"], 1)

    def test_mark_sits_after_the_vowel(self):
        # the liltts convention: ˈ (U+02C8) AFTER the stressed vowel, never before it
        front = UkrainianFrontEnd(mark=MODIFIER_PRIME, neural=FakeNeural(),
                                  dictionary=first_reading_dictionary)
        result = front.annotate("замок")
        word = find_word(result, "замок")
        self.assertEqual(mark_positions(word), [4])  # after 'о' (plain offset 3)
        self.assertEqual(word, marked("замок", 3, PRIME))


class AuthorMarksTest(unittest.TestCase):
    def test_author_mark_position_survives_neural_and_dictionary(self):
        for author_mark in (A, ACUTE_ACCENT, PRIME):
            front = UkrainianFrontEnd(mark=MODIFIER_PRIME, neural=FakeNeural(),
                                      dictionary=first_reading_dictionary)
            text = "Він бачить " + marked("замок", 1, author_mark) + "."
            result = front.annotate(text)
            word = find_word(result, "замок")
            # same stress position as the author placed (after 'а'), emitted in the
            # engine convention U+02C8 — phonemize maps all mark chars to ˈ identically
            self.assertEqual(mark_positions(word), [2])
            self.assertIn(PRIME, word)
            self.assertEqual(front.stats["counts"]["override"], 1)

    def test_author_marked_text_byte_identical_in_acute_convention(self):
        front = UkrainianFrontEnd(mark=ACUTE)
        text = "Він бачить " + marked("замок", 1, A) + " і " + marked("замок", 3, A) + "."
        self.assertEqual(front.annotate(text), text)


class OutOfDictionaryTest(unittest.TestCase):
    def test_out_of_dictionary_word_receives_neural_mark(self):
        front = UkrainianFrontEnd(mark=MODIFIER_PRIME, neural=FakeNeural(),
                                  dictionary=lambda word: word)  # knows nothing
        result = front.annotate("Він несе кобур.")
        word = find_word(result, "кобур")
        self.assertIn(PRIME, word)
        self.assertEqual(mark_positions(word), [4])  # after 'у', the last vowel

    def test_dictionary_only_leaves_out_of_dictionary_word_unmarked(self):
        # documents the gap the neural stage fills (analyst: кобур gets no stress at all
        # from the dictionary alone)
        front = UkrainianFrontEnd(mark=MODIFIER_PRIME, neural=None,
                                  dictionary=lambda word: word)
        result = front.annotate("Він несе кобур.")
        word = find_word(result, "кобур")
        self.assertFalse(any(m in word for m in MARKS))


class DictionaryFallbackTest(unittest.TestCase):
    def test_dictionary_marks_when_neural_is_off(self):
        dictionary = lambda word: marked(word, 1) if word.casefold() == "мова" else word
        front = UkrainianFrontEnd(mark=MODIFIER_PRIME, neural=None, dictionary=dictionary)
        self.assertEqual(front.annotate("мова звучить"), marked("мова", 1, PRIME) + " звучить")
        self.assertEqual(front.stats["counts"]["dictionary"], 1)

    def test_dictionary_mark_adapted_to_engine_convention(self):
        dictionary = lambda word: marked(word, 1) if word.casefold() == "мова" else word
        front = UkrainianFrontEnd(mark=MODIFIER_PRIME, neural=None, dictionary=dictionary)
        result = front.annotate("мова")
        self.assertIn(PRIME, result)
        self.assertNotIn(A, result)


class BuildLilttsFrontendTest(unittest.TestCase):
    def test_mark_convention_and_dictionary_wiring(self):
        dictionary = lambda word: marked(word, 1) if word.casefold() == "мова" else word
        with mock.patch.dict(os.environ, {"TTS_VERBALIZER": "off"}, clear=True):
            front = build_liltts_frontend(dictionary=dictionary)
        self.assertEqual(front.mark, MODIFIER_PRIME)
        self.assertIs(front.dictionary, dictionary)
        self.assertIsNone(front.neural)  # TTS_STRESS_NEURAL unset
        self.assertIsNone(front.verbalizer)  # TTS_VERBALIZER=off
        self.assertEqual(front.annotate("мова"), marked("мова", 1, PRIME))

    def test_neural_stage_fail_open(self):
        with mock.patch.dict(os.environ, {"TTS_VERBALIZER": "off", "TTS_STRESS_NEURAL": "1",
                                          "TTS_LILSTRESSOR_DIR": "/nonexistent"}, clear=True):
            front = build_liltts_frontend(dictionary=lambda word: word)  # warns, does not raise
        self.assertIsNone(front.neural)

    def test_neural_stage_wired_when_available(self):
        with mock.patch.dict(os.environ, {"TTS_VERBALIZER": "off"}, clear=True), \
                mock.patch("src.engines.ukrainian_stress.build_neural_from_env",
                           return_value=FakeNeural()):
            front = build_liltts_frontend(dictionary=first_reading_dictionary)
        self.assertIsInstance(front.neural, FakeNeural)
        result = front.annotate("Він бачить замок.")
        self.assertIn(marked("замок", 3, PRIME), result)


if __name__ == "__main__":
    unittest.main()
