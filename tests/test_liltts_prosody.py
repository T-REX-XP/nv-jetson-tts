"""Inline [speed=] prosody tags: parser port, word anchors, mark insertion, speed plans.

Reference semantics: sandbox-ref/gaps.md "Prosody controls" (extracted from
tts.skravchenko.dev, byte-identical to the pinned .cache/liltts source). The verbatim
port target is liltts/speak.py:194-211 (read_speed_tags); parity is checked against the
pinned source when importable (it needs torch — skips in CI, like
tests/test_liltts_reference_parity.py).
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.engines import liltts_utterance as u

CACHE_SRC = ROOT / ".cache" / "liltts" / "src"
try:
    if CACHE_SRC.is_dir() and str(CACHE_SRC) not in sys.path:
        sys.path.insert(0, str(CACHE_SRC))
    from liltts import speak as reference_speak
    HAVE_REFERENCE = True
except Exception:
    HAVE_REFERENCE = False

MARK = u.MARK


class ReadSpeedTagsTest(unittest.TestCase):
    def test_plain_text_passes_through(self):
        plain, changes = u.read_speed_tags("Простий текст без тегів.")
        self.assertEqual(plain, "Простий текст без тегів.")
        self.assertEqual(changes, [])

    def test_tag_stripped_and_changes_recorded(self):
        plain, changes = u.read_speed_tags("Повільно [speed=0.5]цей текст[/speed] швидко.")
        self.assertEqual(plain, "Повільно цей текст швидко.")
        self.assertEqual(changes, [(8, 0.5), (16, 1.0)])

    def test_nested_tags_restore_the_outer_factor(self):
        plain, changes = u.read_speed_tags("[speed=0.5]а [speed=2.0]б[/speed]в[/speed]г")
        self.assertEqual(plain, "а бвг")
        self.assertEqual(changes, [(0, 0.5), (1, 2.0), (2, 0.5), (3, 1.0)])

    def test_stray_closing_tag_is_an_error(self):
        with self.assertRaises(ValueError):
            u.read_speed_tags("а[/speed]б")

    def test_factor_outside_range_is_an_error(self):
        for bad in ("[speed=5]а", "[speed=0.1]а", "[speed=0]а"):
            with self.assertRaises(ValueError):
                u.read_speed_tags(bad)

    def test_tags_are_case_insensitive(self):
        plain, changes = u.read_speed_tags("[SPEED=0.5]а[/Speed]б")
        self.assertEqual(plain, "аб")
        self.assertEqual(changes, [(0, 0.5), (1, 1.0)])

    @unittest.skipUnless(HAVE_REFERENCE, "pinned liltts source not importable")
    def test_port_matches_the_pinned_source(self):
        for text in ("Повільно [speed=0.5]цей текст[/speed] швидко.",
                     "[speed=0.5]а [speed=2.0]б[/speed]в[/speed]г",
                     "без тегів зовсім", "[speed=1.7]швидко[/speed]"):
            self.assertEqual(u.read_speed_tags(text), reference_speak.read_speed_tags(text))


class WordAnchorsTest(unittest.TestCase):
    def test_tag_between_words_affects_the_next_word(self):
        _plain, changes = u.read_speed_tags("аб [speed=0.5]вг")
        self.assertEqual(u.word_anchors("аб вг", changes), [(1, 0.5)])

    def test_tag_inside_a_word_affects_the_next_word(self):
        _plain, changes = u.read_speed_tags("а[speed=0.5]б вг")
        self.assertEqual(u.word_anchors("аб вг", changes), [(1, 0.5)])

    def test_position_zero_folds_into_the_initial_factor(self):
        _plain, changes = u.read_speed_tags("[speed=0.5]аб вг")
        self.assertEqual(u.word_anchors("аб вг", changes), [])
        self.assertEqual(u.initial_factor(changes), 0.5)

    def test_change_past_the_last_word_is_dropped(self):
        _plain, changes = u.read_speed_tags("аб[speed=0.5]")
        self.assertEqual(u.word_anchors("аб", changes), [])

    def test_punctuation_only_spans_are_not_words(self):
        # "!!!" is not a word: the tag after it anchors to the next real word, and the
        # non-space counting still includes the punctuation chars.
        _plain, changes = u.read_speed_tags("аб !!! [speed=0.5]вг")
        self.assertEqual(u.word_anchors("аб !!! вг", changes), [(1, 0.5)])

    def test_initial_factor_defaults_to_one(self):
        self.assertEqual(u.initial_factor([(3, 0.5)]), 1.0)


class InsertWordMarksTest(unittest.TestCase):
    def test_mark_before_the_anchored_word(self):
        self.assertEqual(u.insert_word_marks("аб вг", [(1, 0.5)]), f"аб {MARK}вг")

    def test_several_anchors_on_one_word_insert_several_marks(self):
        self.assertEqual(u.insert_word_marks("аб вг", [(1, 0.5), (1, 0.7)]),
                         f"аб {MARK}{MARK}вг")

    def test_whitespace_and_punctuation_preserved(self):
        self.assertEqual(u.insert_word_marks("аб,  вг.", [(1, 0.5)]), f"аб,  {MARK}вг.")

    def test_no_anchors_returns_text_unchanged(self):
        self.assertEqual(u.insert_word_marks("аб вг", []), "аб вг")


class SymbolSpeedTest(unittest.TestCase):
    def test_uniform_plan_collapses_to_a_scalar(self):
        self.assertEqual(u.symbol_speed(1.0, 1.0, [], [], 5), 1.0)
        self.assertEqual(u.symbol_speed(1.0, 0.5, [], [], 5), 0.5)

    def test_per_symbol_segments(self):
        self.assertEqual(u.symbol_speed(1.0, 1.0, [0.5], [2], 5), [1.0, 1.0, 0.5, 0.5, 0.5])

    def test_values_are_clamped_to_the_model_range(self):
        self.assertEqual(u.symbol_speed(2.0, 4.0, [], [], 3), 4.0)
        self.assertEqual(u.symbol_speed(1.0, 0.1, [], [], 3), 0.25)

    def test_global_speed_multiplies_the_factor(self):
        self.assertEqual(u.symbol_speed(0.8, 0.5, [], [], 4), 0.4)

    def test_factor_count_must_match_mark_count(self):
        with self.assertRaises(ValueError):
            u.symbol_speed(1.0, 1.0, [0.5, 0.7], [2], 5)


class PlanFlowTest(unittest.TestCase):
    """The render-time flow: tags -> anchors -> marks -> per-part factor consumption."""

    def test_flow_produces_aligned_marks_and_factors(self):
        text = "Повільно [speed=0.5]цей текст[/speed] швидко."
        plain, changes = u.read_speed_tags(text)
        anchors = u.word_anchors(plain, changes)
        marked = u.insert_word_marks(plain, anchors)
        self.assertEqual(marked.count(MARK), len(anchors))
        factors = [factor for _index, factor in anchors]
        # Two marks: opening (0.5) before "цей", closing (1.0) before "швидко".
        self.assertEqual(factors, [0.5, 1.0])
        self.assertEqual(u.initial_factor(changes), 1.0)
        # Part 1 carries the opening mark only: start 1.0, later [0.5].
        part1 = marked.split(" ")[0] + " " + marked.split(" ")[1]
        self.assertEqual(part1.count(MARK), 1)
        plan = {"current": u.initial_factor(changes), "factors": factors, "index": 0}
        take = plan["factors"][plan["index"]:plan["index"] + part1.count(MARK)]
        plan["index"] += part1.count(MARK)
        self.assertEqual(take, [0.5])
        plan["current"] = take[-1]
        # Part 2 carries the closing mark: start 0.5, later [1.0].
        rest = marked[len(part1):]
        take2 = plan["factors"][plan["index"]:plan["index"] + rest.count(MARK)]
        self.assertEqual(take2, [1.0])
        self.assertEqual(plan["current"], 0.5)


if __name__ == "__main__":
    unittest.main()


class EmotionFeedTest(unittest.TestCase):
    STYLES = ["neutral", "excited", "angry", "happy", "sad"]

    def test_no_mix_keeps_discrete_style_and_default_strength(self):
        style_id, strength, weights = u.emotion_feed(self.STYLES, {"mix": {}, "strength": None}, 3)
        self.assertEqual((style_id, strength, weights), (3, 1.0, None))

    def test_all_zero_mix_falls_back_to_discrete_style(self):
        style_id, strength, weights = u.emotion_feed(self.STYLES, {"mix": {"happy": 0.0}}, 2)
        self.assertEqual((style_id, weights), (2, None))

    def test_mix_forces_style_zero_and_builds_1_indexed_weights(self):
        style_id, strength, weights = u.emotion_feed(
            self.STYLES, {"mix": {"happy": 0.9, "excited": -0.5}, "strength": 1.2}, 4)
        self.assertEqual(style_id, 0)
        self.assertEqual(strength, 1.2)
        self.assertEqual(weights.shape, (1, 6))
        self.assertEqual(float(weights[0, 0]), 0.0)          # [0] = no emotion, untouched
        self.assertAlmostEqual(float(weights[0, 4]), 0.9)     # happy = index 3 + 1
        self.assertAlmostEqual(float(weights[0, 2]), -0.5)   # excited = index 1 + 1 (negative subtracts)

    def test_strength_only_request(self):
        style_id, strength, weights = u.emotion_feed(self.STYLES, {"mix": {}, "strength": 2.0}, 1)
        self.assertEqual((style_id, strength, weights), (1, 2.0, None))

    def test_unknown_emotion_style_is_a_loud_error(self):
        with self.assertRaises(ValueError):
            u.emotion_feed(self.STYLES, {"mix": {"neutral": 1.0}}, 0)
        with self.assertRaises(ValueError):
            u.emotion_feed(self.STYLES, {"mix": {"bogus": 1.0}}, 0)
