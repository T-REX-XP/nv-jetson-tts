"""Verbalizer stage tests: no network, no model files — the ONNX sessions are stubbed."""
import os
import unittest
from collections import OrderedDict
from pathlib import Path
from unittest import mock

from src.engines.ukrainian_stress import (UkrainianFrontEnd, Verbalizer, _merge_spans, _plan_windows,
                                          _splice, _spans_from_tags, _Vocab,
                                          build_verbalizer_from_env, sentence_pieces,
                                          verbalizer_enabled, verbalizer_model_dir, VERBALIZABLE)

A = chr(0x301)


def make_verbalizer(outputs=None, error=None):
    """A Verbalizer whose ONNX backend is replaced by a recording stub."""
    verbalizer = Verbalizer.__new__(Verbalizer)
    verbalizer.cache = OrderedDict()
    verbalizer.outputs = outputs or {}
    verbalizer.error = error
    verbalizer.batches = []

    def normalize_batch(texts):
        verbalizer.batches.append(list(texts))
        if verbalizer.error is not None:
            raise verbalizer.error
        return [verbalizer.outputs.get(text, text) for text in texts]

    verbalizer.normalize_batch = normalize_batch
    return verbalizer


class StubDictionary:
    """Records the words the stress stage sees; marks every word on its first vowel."""

    def __init__(self):
        self.seen = []

    def __call__(self, word):
        self.seen.append(word)
        return word[:1] + A + word[1:] if len(word) > 2 else word


class StageTest(unittest.TestCase):
    def test_verbalizer_output_feeds_the_stress_stage(self):
        dictionary = StubDictionary()
        verbalizer = make_verbalizer({"У 1985 році.": "У тисяча дев'ятсот вісімдесят п'ятому році."})
        front = UkrainianFrontEnd(dictionary=dictionary, verbalizer=verbalizer)
        result = front.annotate("У 1985 році.")
        # the stress stage saw the verbalized words, never the digits
        self.assertIn("тисяча", dictionary.seen)
        self.assertNotIn("1985", dictionary.seen)
        self.assertIn("т" + A + "исяча", result)  # the verbalized words got stress marks

    def test_off_switch_bypasses(self):
        verbalizer = make_verbalizer({"У 1985 році.": "вербалізовано"})
        front = UkrainianFrontEnd(verbalizer=verbalizer)
        self.assertEqual(front.annotate("У 1985 році."), "вербалізовано")  # wiring works
        front.verbalizer = None  # what build_verbalizer_from_env returns when off
        self.assertEqual(front.annotate("У 1985 році."), "У 1985 році.")
        with mock.patch.dict(os.environ, {"TTS_VERBALIZER": "off"}):
            self.assertFalse(verbalizer_enabled())
            self.assertIsNone(build_verbalizer_from_env())

    def test_failure_passes_text_through(self):
        verbalizer = make_verbalizer(error=RuntimeError("onnxruntime boom"))
        front = UkrainianFrontEnd(dictionary=None, verbalizer=verbalizer)
        text = "У 1985 році."
        self.assertEqual(front.annotate(text), text)
        self.assertGreaterEqual(front.stats.get("verbalizer_ms", 0), 0)

    def test_cache_hit_runs_the_backend_once(self):
        verbalizer = make_verbalizer({"Код 45-07-21.": "Код сорок п'ять."})
        text = "Код 45-07-21."
        first = verbalizer(text)
        second = verbalizer(text)
        self.assertEqual(first, second)
        self.assertEqual(len(verbalizer.batches), 1)  # session invoked once per sentence
        self.assertEqual(verbalizer.batches[0], [text])

    def test_sentences_batch_into_one_backend_call(self):
        verbalizer = make_verbalizer({
            "У 1985 році він поїхав.": "У тисяча дев'ятсот вісімдесят п'ятому році він поїхав.",
            "Квиток коштує 350 ₴.": "Квиток коштує триста п'ятдесят гривень.",
            "О 18:30 ми зустрічаємося.": "О вісімнадцятій тридцять ми зустрічаємося.",
        })
        text = "У 1985 році він поїхав. Квиток коштує 350 ₴. О 18:30 ми зустрічаємося."
        result = verbalizer(text)
        self.assertEqual(len(verbalizer.batches), 1)  # one batched call, not one per sentence
        self.assertEqual(len(verbalizer.batches[0]), 3)
        self.assertIn("триста п'ятдесят гривень", result)

    def test_plain_sentences_never_reach_the_model(self):
        verbalizer = make_verbalizer()
        text = "Це звичайне речення. А тут 1985 рік."
        verbalizer(text)
        self.assertEqual(verbalizer.batches, [["А тут 1985 рік."]])

    def test_garbage_output_keeps_the_original(self):
        verbalizer = make_verbalizer({"Розділ 4.": ""})
        self.assertEqual(verbalizer("Розділ 4."), "Розділ 4.")

    def test_sentence_pieces_cover_the_text_exactly(self):
        text = "Перше. Друге!\nТретє…"
        pieces = sentence_pieces(text)
        self.assertEqual("".join(chunk for chunk, _ in pieces), text)  # separators preserved
        self.assertEqual([is_sentence for _, is_sentence in pieces], [True, False, True, False, True])

    def test_verbalizable_filter(self):
        self.assertTrue(VERBALIZABLE.search("У 1985 році."))
        self.assertTrue(VERBALIZABLE.search("350 ₴."))
        self.assertFalse(VERBALIZABLE.search("Це звичайне речення."))
        self.assertFalse(VERBALIZABLE.search("Це речення з наго́лосом."))

    def test_duplicate_sentences_share_one_backend_entry(self):
        verbalizer = make_verbalizer({"Розділ 4.": "Розділ чотири."})
        result = verbalizer("Розділ 4. Розділ 4.")
        self.assertEqual(result, "Розділ чотири. Розділ чотири.")
        self.assertEqual(verbalizer.batches, [["Розділ 4."]])


class EnvTest(unittest.TestCase):
    def test_enabled_by_default_and_off_flags(self):
        for value in ("", "auto", "on", "1"):
            with mock.patch.dict(os.environ, {"TTS_VERBALIZER": value}, clear=True):
                self.assertTrue(verbalizer_enabled())
        for value in ("off", "0", "false", "no"):
            with mock.patch.dict(os.environ, {"TTS_VERBALIZER": value}, clear=True):
                self.assertFalse(verbalizer_enabled())

    def test_dir_override_wins(self):
        with mock.patch.dict(os.environ, {"TTS_LILNORMALIZER_DIR": "/nonexistent"}, clear=True):
            self.assertEqual(verbalizer_model_dir(), Path("/nonexistent"))

    def test_missing_model_builds_none(self):
        with mock.patch.dict(os.environ, {"TTS_LILNORMALIZER_DIR": "/nonexistent"}, clear=True):
            self.assertIsNone(build_verbalizer_from_env())  # logs once, does not raise

    def test_from_env_wires_the_verbalizer(self):
        with mock.patch.dict(os.environ, {"TTS_VERBALIZER": "off"}, clear=True):
            front = UkrainianFrontEnd.from_env()
            self.assertIsNone(front.verbalizer)
            self.assertEqual(front.verbalize("У 1985 році."), "У 1985 році.")


class VerbalizerUnitTest(unittest.TestCase):
    """The pure-Python pieces of the ONNX runner (vocab, BIOES, windowing)."""

    def setUp(self):
        self.vocab = _Vocab({"specials": {"BOS": 1, "EOS": 2, "BYTE0": 4, "FIRST_CHAR": 260},
                             "vocab_chars": "абв0123456789"})

    def test_vocab_round_trip_and_byte_fallback(self):
        ids, offs = self.vocab.encode("а0")
        self.assertEqual(offs, [0, 1])
        self.assertEqual(self.vocab.decode(ids), "а0")
        emoji_ids, emoji_offs = self.vocab.encode("😊а")
        self.assertEqual(emoji_offs, [0, 0, 0, 0, 1])  # 4 UTF-8 bytes for the emoji
        self.assertEqual(self.vocab.decode(emoji_ids), "😊а")

    def test_spans_from_tags(self):
        # O B I E O S -> one [1, 4) span and one [5, 6) span
        self.assertEqual(_spans_from_tags([0, 1, 2, 3, 0, 4]), [(1, 4), (5, 6)])

    def test_merge_and_splice(self):
        spans = [(10, 14, "чотири"), (0, 5, "тисяча"), (11, 12, "x")]
        self.assertEqual(_merge_spans(spans), [(0, 5, "тисяча"), (10, 14, "чотири")])
        # "У 1985 і 2000 році": [2,6) = "1985", [9,13) = "2000", plus an overlapping decoy;
        # production always passes _merge_spans' output to _splice
        merged = _merge_spans([(2, 6, "тисяча"), (9, 13, "дві тисячі"), (3, 5, "x")])
        self.assertEqual(_splice("У 1985 і 2000 році", merged), "У тисяча і дві тисячі році")

    def test_plan_windows_short_text_single_window(self):
        self.assertEqual(_plan_windows("коротке речення", 320, 64), [(0, 15, 0, 15)])

    def test_plan_windows_covers_long_text(self):
        text = ". ".join(f"Речення номер {i} трохи довше." for i in range(60))
        windows = _plan_windows(text, 320, 64)
        self.assertGreater(len(windows), 1)
        covered = [(lo, hi) for _, _, lo, hi in windows]
        self.assertEqual(covered[0][0], 0)
        self.assertEqual(covered[-1][1], len(text))
        for (_, _, lo, hi), (_, _, next_lo, _) in zip(windows, windows[1:]):
            self.assertEqual(hi, next_lo)  # cores partition the text


if __name__ == "__main__":
    unittest.main()
