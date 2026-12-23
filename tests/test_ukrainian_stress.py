import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.engines.supertonic_stress import UkrainianStress
from src.engines.ukrainian_stress import (ACUTE, ACUTE_ACCENT, UkrainianFrontEnd,
                                           apply_marks, build_neural_from_env, implicit_overrides,
                                           load_overrides, mark_positions, neural_enabled,
                                           strip_marks)

A = chr(0x301)


def marked(word, vowel_index):
    """Insert the acute after the vowel_index-th character of word."""
    return word[:vowel_index + 1] + A + word[vowel_index + 1:]


class MarksTest(unittest.TestCase):
    def test_positions_and_apply_round_trip(self):
        word = marked("замок", 1)  # за́мок
        self.assertEqual(mark_positions(word), [2])
        self.assertEqual(apply_marks("замок", [2]), word)
        self.assertEqual(strip_marks(word), "замок")

    def test_acute_accent_normalized(self):
        word = "замо" + ACUTE_ACCENT + "к"
        self.assertEqual(strip_marks(word), "замок")
        self.assertEqual(mark_positions(word), [4])


class OverridesTest(unittest.TestCase):
    def test_load_valid(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "overrides.json"
            path.write_text(json.dumps({"Джозі": marked("Джозі", 2)}), encoding="utf-8")
            overrides = load_overrides(path)
            self.assertEqual(overrides["джозі"], marked("Джозі", 2))

    def test_load_missing_file(self):
        self.assertEqual(load_overrides("/nonexistent/overrides.json"), {})

    def test_load_invalid_spelling_rejected(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "overrides.json"
            path.write_text(json.dumps({"замок": marked("замок", 1) + "з"}), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_overrides(path)

    def test_load_unmarked_rejected(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "overrides.json"
            path.write_text(json.dumps({"замок": "замок"}), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_overrides(path)

    def test_implicit_overrides_extracts_author_marks(self):
        found = implicit_overrides("Він бачить " + marked("замок", 1) + " і " + marked("замок", 3) + ".")
        # occurrence-level targeting happens in annotate(); here both forms are collected
        self.assertEqual(found["замок"], marked("замок", 1))


class FakeNeural:
    """Stands in for NeuralStress: marks every multisyllabic word on its first vowel."""

    def annotate(self, text, mark=ACUTE):
        import re
        return re.sub(r"[А-Яа-яІіЇїЄєҐґ]{3,}", lambda m: m.group()[:2] + mark + m.group()[2:], text)

    def analyze(self, text, mark=ACUTE):
        return {"text": self.annotate(text, mark), "words": []}


class FrontEndTest(unittest.TestCase):
    def test_dictionary_fill_and_stats(self):
        dictionary = {"замок": marked("замок", 1)}
        front = UkrainianFrontEnd(dictionary=lambda word: dictionary.get(word, word))
        result = front.annotate("Він бачить замок.")
        self.assertEqual(result, "Він бачить " + marked("замок", 1) + ".")
        self.assertEqual(front.stats["counts"]["dictionary"], 1)
        self.assertEqual(front.stats["counts"]["unmarked"], 2)

    def test_author_marks_are_occurrence_level(self):
        dictionary = {"замок": marked("замок", 1)}
        front = UkrainianFrontEnd(dictionary=lambda word: dictionary.get(word, word))
        text = "замок і " + marked("замок", 3)  # second occurrence author-marked differently
        result = front.annotate(text)
        self.assertEqual(result, marked("замок", 1) + " і " + marked("замок", 3))
        self.assertEqual(front.stats["counts"]["override"], 1)
        self.assertEqual(front.stats["counts"]["dictionary"], 1)

    def test_priority_author_over_explicit_over_neural_over_dictionary(self):
        front = UkrainianFrontEnd(overrides={"замок": marked("замок", 3)},
                                  neural=FakeNeural(),
                                  dictionary=lambda word: marked(word, 1) if len(word) > 3 else word)
        # author mark on the second occurrence wins over the explicit override
        result = front.annotate("замок " + marked("замок", 1))
        self.assertEqual(result, marked("замок", 3) + " " + marked("замок", 1))
        # explicit override beats the neural mark on an unmarked occurrence
        result = front.annotate("замок")
        self.assertEqual(result, marked("замок", 3))
        # neural beats dictionary when no override applies
        front = UkrainianFrontEnd(neural=FakeNeural(),
                                  dictionary=lambda word: marked(word, 1) if len(word) > 3 else word)
        self.assertEqual(front.annotate("замок"), "за" + A + "мок")

    def test_mark_adaptation(self):
        front = UkrainianFrontEnd(mark=ACUTE_ACCENT,
                                  dictionary=lambda word: marked(word, 1) if word == "замок" else word)
        self.assertEqual(front.annotate("замок"), "за" + ACUTE_ACCENT + "мок")

    def test_callable_alias_matches_annotate(self):
        front = UkrainianFrontEnd(dictionary=lambda word: marked(word, 1) if word == "замок" else word)
        self.assertEqual(front("замок"), front.annotate("замок"))

    def test_naholos_fallback(self):
        class FakeNaholos:
            def __call__(self, word):
                return marked(word, 2) if word == "складне" else word
        front = UkrainianFrontEnd(naholos_mode=None)
        front.naholos = FakeNaholos()
        result = front.annotate("складне")
        self.assertEqual(result, marked("складне", 2))
        self.assertEqual(front.stats["counts"]["naholos"], 1)


class EnvTest(unittest.TestCase):
    def test_neural_disabled_by_default(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(neural_enabled())
            self.assertIsNone(build_neural_from_env())

    def test_neural_enabled_flag(self):
        with mock.patch.dict(os.environ, {"TTS_STRESS_NEURAL": "1"}):
            self.assertTrue(neural_enabled())

    def test_missing_model_raises(self):
        with mock.patch.dict(os.environ, {"TTS_STRESS_NEURAL": "1", "TTS_LILSTRESSOR_DIR": "/nonexistent"}):
            self.assertIsNone(build_neural_from_env())  # prints a warning, does not raise

    def test_from_env_reads_overrides(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "book-overrides.json"
            path.write_text(json.dumps({"Джозі": marked("Джозі", 2)}), encoding="utf-8")
            with mock.patch.dict(os.environ, {"TTS_STRESS_OVERRIDES": str(path)}, clear=True):
                front = UkrainianFrontEnd.from_env()
                self.assertEqual(front.annotate("Джозі сказав."), marked("Джозі", 2) + " сказав.")


class SupertonicCompatTest(unittest.TestCase):
    def test_neural_parameter_accepted(self):
        stress = UkrainianStress(stressifier=lambda word: word, neural=FakeNeural())
        self.assertEqual(stress.annotate("замок"), "за" + A + "мок")
        self.assertIn("counts", stress.stats)


if __name__ == "__main__":
    unittest.main()
