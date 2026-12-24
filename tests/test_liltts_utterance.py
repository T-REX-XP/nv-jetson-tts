"""Reference utterance layer tests (src/engines/liltts_utterance.py).

Pure text/array logic — no model files, no ONNX Runtime, no torch: CI-safe. The port's
faithfulness to the pinned liltts source is checked separately in
tests/test_liltts_reference_parity.py whenever that source is importable.
"""
import unittest

import numpy as np

from src.engines.liltts_utterance import (BROWSER_MARGIN, PEAK, TooManyFrames, add_final_mark,
                                          assemble_clip, cut_piece, limit_peak, part_pause_ms,
                                          plan_utterances, split_sentences)

ABBREVIATION_TEXT = "Див. проф. Іванова у вул. Хрещатик, 5. Він прийшов о 5 год."
PROSE_3_SENTENCES = ("Вони йшли повз зруйновані будинки. "
                     "Тонку чорну тканину евакуаційного риштовання вітер піднімав угору. "
                     "Ніхто не говорив.")


class SplitSentencesTest(unittest.TestCase):
    def test_abbreviations_do_not_end_sentences(self):
        # Analyst measurement: the old regex split this into 5 parts; the reference gives 2.
        self.assertEqual(split_sentences(ABBREVIATION_TEXT),
                         ["Див. проф. Іванова у вул. Хрещатик, 5.", "Він прийшов о 5 год."])

    def test_initial_does_not_end_sentence(self):
        sentences = split_sentences("Він прийшов о 5 год. І. Петренко сказав. Доц. Сидоренко відповів.")
        self.assertEqual(sentences, ["Він прийшов о 5 год.", "І. Петренко сказав.",
                                     "Доц. Сидоренко відповів."])

    def test_written_laughter_joins_neighbours(self):
        self.assertEqual(split_sentences("Він сміявся. Ха-ха! Вона теж."),
                         ["Він сміявся. Ха-ха! Вона теж."])
        self.assertEqual(split_sentences("Ха-ха! Він прийшов."), ["Ха-ха! Він прийшов."])

    def test_plain_prose_splits_at_closers(self):
        self.assertEqual(split_sentences("Три речення. Друге речення тут. І третє."),
                         ["Три речення.", "Друге речення тут.", "І третє."])

    def test_whitespace_only_yields_nothing(self):
        self.assertEqual(split_sentences("   "), [])


class AddFinalMarkTest(unittest.TestCase):
    def test_unpunctuated_tail_gets_final_mark(self):
        self.assertEqual(add_final_mark("Він прийшов"), "Він прийшов.")
        self.assertEqual(add_final_mark("Він сказав: привіт"), "Він сказав: привіт.")

    def test_punctuated_tail_unchanged(self):
        for text in ("Він прийшов.", "Він прийшов!", "Він прийшов…", "Він прийшов,", "   "):
            self.assertEqual(add_final_mark(text), text)


class CutPieceTest(unittest.TestCase):
    def test_commas_semicolons_dashes_first(self):
        self.assertEqual(cut_piece("раз, два, три"), ["раз,", "два,", "три"])
        self.assertEqual(cut_piece("раз; два— три"), ["раз;", "два—", "три"])

    def test_halved_between_words_without_punctuation(self):
        self.assertEqual(cut_piece("слово слово слово слово"), ["слово слово", "слово слово"])

    def test_single_word_too_long_raises(self):
        with self.assertRaises(ValueError):
            cut_piece("однослово")


class PlanUtterancesTest(unittest.TestCase):
    def test_three_sentence_prose_gives_three_parts(self):
        # Analyst measurement: the old 150-symbol word-boundary cutter tore this into 4 parts.
        parts = plan_utterances(PROSE_3_SENTENCES, len, 500)
        self.assertEqual(len(parts), 3)
        self.assertEqual(parts, split_sentences(PROSE_3_SENTENCES))

    def test_abbreviation_text_gives_two_parts(self):
        self.assertEqual(plan_utterances(ABBREVIATION_TEXT, len, 500),
                         ["Див. проф. Іванова у вул. Хрещатик, 5.", "Він прийшов о 5 год."])

    def test_unpunctuated_tail_gets_final_mark(self):
        self.assertEqual(plan_utterances("Він прийшов", len, 500), ["Він прийшов."])

    def test_over_long_piece_cuts_at_commas_first(self):
        parts = plan_utterances("аааааааааа, бббббббббб, вввввввввв", len, 20)
        self.assertEqual(parts, ["аааааааааа,", "бббббббббб,", "вввввввввв."])

    def test_over_long_piece_without_commas_halves(self):
        parts = plan_utterances("слово слово слово слово", len, 12)
        self.assertEqual(parts, ["слово слово", "слово слово."])

    def test_unreadable_pieces_are_skipped(self):
        def measure(text):
            return 0 if "5" in text else len(text)  # stands in for UnreadableText -> 0
        self.assertEqual(plan_utterances("Добре. 5. Кінець.", measure, 500), ["Добре.", "Кінець."])

    def test_single_word_over_cap_raises(self):
        with self.assertRaises(ValueError):
            plan_utterances("дужедовгесловобезпробілів", len, 5)


class LimitPeakTest(unittest.TestCase):
    def test_scales_down_only(self):
        samples = np.array([0.5, -1.5], dtype=np.float32)
        limited = limit_peak(samples)
        self.assertAlmostEqual(float(np.abs(limited).max()), 0.99, places=6)
        quiet = np.array([0.1, -0.2], dtype=np.float32)
        self.assertTrue(np.array_equal(limit_peak(quiet), quiet))  # never scales up

    def test_exact_peak_left_alone(self):
        samples = np.array([0.99, -0.5], dtype=np.float32)
        self.assertTrue(np.array_equal(limit_peak(samples), samples))

    def test_none_peak_and_empty(self):
        samples = np.array([2.0], dtype=np.float32)
        self.assertTrue(np.array_equal(limit_peak(samples, None), samples))
        self.assertEqual(len(limit_peak(np.array([], dtype=np.float32))), 0)


class AssembleClipTest(unittest.TestCase):
    def test_zero_pause_inserts_no_silence_samples(self):
        parts = [np.full(100, 0.5, dtype=np.float32), np.full(50, 0.4, dtype=np.float32)]
        clip = assemble_clip(parts, 24000, 0.0)
        self.assertEqual(len(clip), 150)
        self.assertAlmostEqual(float(clip[100]), 0.4, places=6)  # part 2 starts on the very next sample
        self.assertFalse(bool((clip == 0).any()))

    def test_whole_clip_peak_limited_once(self):
        # One global scale factor: the quiet part is scaled down together with the loud one
        # (per-part limiting would have left the quiet part untouched).
        parts = [np.full(100, 0.5, dtype=np.float32), np.full(50, 1.5, dtype=np.float32)]
        clip = assemble_clip(parts, 24000, 0.0)
        scale = np.float32(0.99) / np.float32(1.5)
        self.assertAlmostEqual(float(clip[0]), float(np.float32(0.5) * scale), places=6)
        self.assertAlmostEqual(float(np.abs(clip).max()), 0.99, places=6)

    def test_configurable_pause_between_parts(self):
        parts = [np.full(100, 0.5, dtype=np.float32), np.full(50, 0.4, dtype=np.float32)]
        clip = assemble_clip(parts, 1000, 120.0)
        self.assertEqual(len(clip), 100 + 120 + 50)
        self.assertTrue(bool((clip[100:220] == 0).all()))
        self.assertAlmostEqual(float(clip[220]), 0.4, places=6)

    def test_empty_input(self):
        self.assertEqual(len(assemble_clip([], 24000, 0.0)), 0)


class PartPauseMsTest(unittest.TestCase):
    def test_liltts_defaults_to_zero(self):
        self.assertEqual(part_pause_ms("liltts-gpu"), 0.0)
        self.assertEqual(part_pause_ms("liltts-cpu"), 0.0)
        self.assertEqual(part_pause_ms("liltts-gpu", ""), 0.0)

    def test_other_engines_keep_historical_default(self):
        self.assertEqual(part_pause_ms("holos-int8"), 120.0)
        self.assertEqual(part_pause_ms("piper-lada"), 120.0)

    def test_env_override(self):
        self.assertEqual(part_pause_ms("liltts-gpu", "250"), 250.0)
        self.assertEqual(part_pause_ms("holos-int8", "0"), 0.0)
        with self.assertRaises(ValueError):
            part_pause_ms("liltts-gpu", "abc")


class ConstantsTest(unittest.TestCase):
    def test_pinned_constants(self):
        self.assertEqual(BROWSER_MARGIN, 12)  # speak.py:12
        self.assertEqual(PEAK, 0.99)          # speak.py:11
        self.assertTrue(issubclass(TooManyFrames, ValueError))  # network.py:31


if __name__ == "__main__":
    unittest.main()
