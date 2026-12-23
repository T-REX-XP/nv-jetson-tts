import unittest

from src.engines.supertonic_backend import Supertonic


class SupertonicTextTest(unittest.TestCase):
    def test_ukrainian_low_double_quote(self):
        engine = Supertonic.__new__(Supertonic)
        engine.use_npu = True
        engine.stress = None
        engine.indexer = list(range(65536))
        # This punctuation is absent from the model's character inventory.
        engine.indexer[ord("„")] = -1
        ids = engine.encode("„Е, я то давно знав!“")
        self.assertEqual("".join(chr(index) for index in ids), '<uk>"Е, я то давно знав!"</uk>')

    def test_soft_hyphen_and_zero_width_chars_removed(self):
        engine = Supertonic.__new__(Supertonic)
        engine.use_npu = True
        engine.stress = None
        engine.indexer = list(range(65536))
        # Ebooks: soft hyphen inside a word (U+00AD), zero-width space (U+200B),
        # word joiner (U+2060), BOM (U+FEFF) — all stripped, word spoken whole.
        ids = engine.encode("по\u00adда\u200bють\u2060 пев\ufeffне")
        text = "".join(chr(index) for index in ids)
        self.assertEqual(text, "<uk>подають певне.</uk>")

    def test_unsupported_characters_named_with_codepoints(self):
        engine = Supertonic.__new__(Supertonic)
        engine.use_npu = True
        engine.stress = None
        engine.indexer = list(range(200))  # Latin/digits only; Cyrillic beyond
        with self.assertRaises(ValueError) as caught:
            engine.encode("щи")
        message = str(caught.exception)
        self.assertIn("U+0449", message)  # щ
        self.assertIn("U+0438", message)  # і NFKD-decomposes to и
        self.assertNotIn("щи", message)   # the text itself is not echoed


if __name__ == "__main__":
    unittest.main()
