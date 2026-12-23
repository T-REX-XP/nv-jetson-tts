import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.books.book_direction import compact, plan_book
from src.books.voice_registry import (HARD_GENDER_CONFIDENCE, default_engines,
                                      infer_gender, load_catalog, load_overrides,
                                      map_cast, mapping_weights, validate_catalog)

ENGINES = ["liltts-gpu", "supertonic-rknn-v3", "holos-cuda", "piper-english"]


def voice_gender(engine, voice):
    for row in load_catalog()["voices"]:
        if row["engine"] == engine and row["voice"] == voice:
            return row["gender"]
    raise AssertionError(f"voice not in catalog: {engine}:{voice}")


class CatalogTest(unittest.TestCase):
    def test_catalog_is_valid(self):
        data = json.loads(Path("src/books/voices.catalog.json").read_text(encoding="utf-8"))
        self.assertEqual(validate_catalog(data), [])
        self.assertGreaterEqual(len(data["voices"]), 40)

    def test_catalog_covers_legacy_engines(self):
        voices = load_catalog()["voices"]
        engines = {row["engine"] for row in voices}
        self.assertIn("liltts-gpu", engines)
        self.assertIn("supertonic-rknn-v3", engines)
        self.assertEqual(voice_gender("liltts-gpu", "Siren"), "female")
        self.assertEqual(voice_gender("liltts-gpu", "Boyd"), "male")
        self.assertEqual(voice_gender("supertonic-rknn-v3", "M1"), "male")
        self.assertEqual(voice_gender("supertonic-rknn-v3", "F1"), "female")

    def test_default_engines_legacy_derivation(self):
        self.assertEqual(default_engines({}), ["liltts-gpu"])
        self.assertEqual(default_engines({"supertonic": True}),
                         ["liltts-gpu", "supertonic-rknn-v3"])


class GenderTest(unittest.TestCase):
    def test_lexicon(self):
        self.assertEqual(infer_gender("Олена")["gender"], "female")
        self.assertEqual(infer_gender("Олена")["method"], "lexicon")
        self.assertEqual(infer_gender("Філіп")["gender"], "male")
        self.assertEqual(infer_gender("Дмитро")["confidence"], 80)

    def test_patronymic(self):
        self.assertEqual(infer_gender("Петрівна")["gender"], "female")
        self.assertEqual(infer_gender("Петрівна")["method"], "patronymic")
        self.assertEqual(infer_gender("Іванович")["gender"], "male")

    def test_verb_agreement(self):
        female = infer_gender("Джозі", ["— Привіт! — сказала Олена."])
        self.assertEqual((female["gender"], female["method"]), ("female", "verb"))
        male = infer_gender("Джозі", ["— Гей! — відповів Філіп."])
        self.assertEqual((male["gender"], male["method"]), ("male", "verb"))
        self.assertGreaterEqual(female["confidence"], HARD_GENDER_CONFIDENCE)

    def test_pronoun_needs_a_verb(self):
        with_verb = infer_gender("Джозі", ["— Гей! — сказала вона."])
        self.assertEqual(with_verb["gender"], "female")
        without_verb = infer_gender("Джозі", ["Вона прийшла додому."])
        self.assertEqual(without_verb["gender"], "unknown")

    def test_ending_heuristic_is_low_confidence(self):
        result = infer_gender("Касандра")
        self.assertEqual((result["gender"], result["method"]), ("female", "ending"))
        self.assertLess(result["confidence"], HARD_GENDER_CONFIDENCE)

    def test_unknown_name(self):
        result = infer_gender("Джозі")
        self.assertEqual((result["gender"], result["confidence"]), ("unknown", 0))

    def test_override_wins(self):
        result = infer_gender("Олена", override="male")
        self.assertEqual((result["gender"], result["method"]), ("male", "override"))

    def test_conflict_is_flagged(self):
        result = infer_gender("Дмитро", ["— Гей! — сказала Дмитро."])
        self.assertEqual(result["gender"], "male")
        self.assertTrue(result["conflict"])


class OverridesTest(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(load_overrides(""), {})
        self.assertEqual(load_overrides(None), {})

    def test_inline_json(self):
        data = load_overrides('{"characters": {"Олена": {"gender": "female"}}}')
        self.assertEqual(data["characters"]["Олена"]["gender"], "female")

    def test_file(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "overrides.json"
            path.write_text('{"narrator": {"engine": "holos-cuda", "voice": "male-bass-adult-ringing"}}',
                            encoding="utf-8")
            data = load_overrides(str(path))
        self.assertEqual(data["narrator"]["engine"], "holos-cuda")

    def test_invalid_json_raises(self):
        with self.assertRaises(ValueError):
            load_overrides("{not json")
        with self.assertRaises(ValueError):
            load_overrides("[1, 2]")


class MappingTest(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)

    def map(self, roles, engines=ENGINES, language="uk", overrides=None):
        return map_cast(roles, engines, language=language,
                        overrides=overrides or {}, weights=mapping_weights())

    def test_gender_hard_filter(self):
        roles = [
            {"name": "Narrator", "clips": 20, "tags": [], "narrator": True},
            {"name": "Олена", "clips": 10, "tags": ["— Привіт! — сказала Олена."]},
            {"name": "Філіп", "clips": 5, "tags": ["— Гей! — сказав Філіп."]},
        ]
        result = self.map(roles)
        self.assertEqual(voice_gender(result["Олена"]["engine"], result["Олена"]["voice"]), "female")
        self.assertEqual(voice_gender(result["Філіп"]["engine"], result["Філіп"]["voice"]), "male")

    def test_distinct_voices_per_character(self):
        roles = [
            {"name": "Філіп", "clips": 10, "tags": ["сказав"]},
            {"name": "Дмитро", "clips": 5, "tags": ["сказав"]},
        ]
        result = self.map(roles)
        first = (result["Філіп"]["engine"], result["Філіп"]["voice"])
        second = (result["Дмитро"]["engine"], result["Дмитро"]["voice"])
        self.assertNotEqual(first, second)

    def test_narrator_legacy_defaults(self):
        narrator = {"name": "Narrator", "clips": 20, "tags": [], "narrator": True}
        remote = self.map([narrator], engines=["liltts-gpu", "supertonic-rknn-v3"])
        self.assertEqual((remote["Narrator"]["engine"], remote["Narrator"]["voice"]),
                         ("supertonic-rknn-v3", "M1"))
        local = self.map([narrator], engines=["liltts-gpu"])
        self.assertEqual((local["Narrator"]["engine"], local["Narrator"]["voice"]),
                         ("liltts-gpu", "Siren"))

    def test_narrator_env_pin(self):
        with mock.patch.dict(os.environ, {"TTS_NARRATOR_VOICE": "holos-cuda:male-bass-adult-ringing"}):
            result = self.map([{"name": "Narrator", "clips": 1, "tags": [], "narrator": True}])
        self.assertEqual((result["Narrator"]["engine"], result["Narrator"]["voice"]),
                         ("holos-cuda", "male-bass-adult-ringing"))
        self.assertTrue(result["Narrator"]["override"])

    def test_character_pin_wins(self):
        overrides = {"characters": {"Олена": {"engine": "holos-cuda",
                                              "voice": "female-mezzo-young-light"}}}
        roles = [{"name": "Олена", "clips": 10, "tags": ["сказала"]}]
        result = self.map(roles, overrides=overrides)
        self.assertEqual((result["Олена"]["engine"], result["Олена"]["voice"]),
                         ("holos-cuda", "female-mezzo-young-light"))
        self.assertTrue(result["Олена"]["override"])

    def test_override_gender_beats_verb(self):
        overrides = {"characters": {"Джозі": {"gender": "female"}}}
        roles = [{"name": "Джозі", "clips": 10, "tags": ["— Гей! — сказав Джозі."]}]
        result = self.map(roles, overrides=overrides)
        self.assertEqual(result["Джозі"]["gender"], "female")
        self.assertEqual(voice_gender(result["Джозі"]["engine"], result["Джозі"]["voice"]), "female")

    def test_language_filter(self):
        roles = [
            {"name": "Narrator", "clips": 20, "tags": [], "narrator": True},
            {"name": "Олена", "clips": 10, "tags": ["сказала"]},
        ]
        result = self.map(roles, language="en")
        for row in result.values():
            self.assertEqual(row["engine"], "piper-english")
            self.assertEqual(row["voice"], "lessac")

    def test_unavailable_engines_excluded(self):
        roles = [{"name": "Олена", "clips": 10, "tags": ["сказала"]}]
        result = self.map(roles, engines=["liltts-gpu"])
        self.assertEqual(result["Олена"]["engine"], "liltts-gpu")

    def test_relaxed_when_no_gender_match(self):
        roles = [{"name": "Філіп", "clips": 10, "tags": ["сказав"]}]
        result = self.map(roles, engines=["piper-lada"])
        self.assertEqual(result["Філіп"]["voice"], "lada")
        self.assertTrue(result["Філіп"]["relaxed"])

    def test_no_candidates_raises(self):
        with self.assertRaises(ValueError):
            self.map([{"name": "Олена", "clips": 1, "tags": []}], engines=["no-such-engine"])

    def test_weights_from_env(self):
        self.assertEqual(mapping_weights(), {"tier": 2.0, "distinct": 3.0, "gender": 1.5})
        with mock.patch.dict(os.environ, {"TTS_VOICE_MAP_W_TIER": "5", "TTS_VOICE_MAP_W_DISTINCT": "bad"}):
            weights = mapping_weights()
        self.assertEqual(weights["tier"], 5.0)
        self.assertEqual(weights["distinct"], 3.0)


class PlanBookCastingTest(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)

    def book(self, engines):
        source = [
            "Олена підійшла до вікна.",
            "— Привіт! — сказала Олена.",
            "— Здоров! — відповів Філіп.",
            "— Як справи? — запитала Олена.",
        ]
        return {"chapters": [{"id": "chapter", "clips": [
            {"id": str(i), "text": text} for i, text in enumerate(source)]}],
            "engines": engines, "supertonic": True}

    def test_gender_aware_casting(self):
        plan = plan_book(self.book(["liltts-gpu", "supertonic-rknn-v3", "holos-cuda"]))
        cast = {row["name"]: row for row in plan["cast"]}
        self.assertEqual(cast["Олена"]["gender"], "female")
        self.assertEqual(cast["Філіп"]["gender"], "male")
        self.assertEqual(voice_gender(cast["Олена"]["engine"], cast["Олена"]["voice"]), "female")
        self.assertEqual(voice_gender(cast["Філіп"]["engine"], cast["Філіп"]["voice"]), "male")
        self.assertEqual((cast["Narrator"]["engine"], cast["Narrator"]["voice"]),
                         ("supertonic-rknn-v3", "M1"))
        self.assertTrue(plan["analyzer"].endswith("registry casting"))

    def test_one_voice_per_speaker_and_text_preserved(self):
        data = self.book(["liltts-gpu", "supertonic-rknn-v3", "holos-cuda"])
        plan = plan_book(data)
        prefs = {}
        for clip in plan["chapters"][0]["clips"]:
            key = (clip["prefs"]["engine"], clip["prefs"]["voice"])
            prefs.setdefault(clip["speaker"], key)
            self.assertEqual(prefs[clip["speaker"]], key)
        source_text = " ".join(clip["text"] for clip in data["chapters"][0]["clips"])
        plan_text = " ".join(clip["text"] for clip in plan["chapters"][0]["clips"])
        self.assertEqual(compact(plan_text), compact(source_text))

    def test_legacy_input_without_engines(self):
        data = self.book(None)
        del data["engines"]
        plan = plan_book(data)
        cast = {row["name"]: row for row in plan["cast"]}
        self.assertEqual((cast["Narrator"]["engine"], cast["Narrator"]["voice"]),
                         ("supertonic-rknn-v3", "M1"))
        self.assertIn("gender", cast["Олена"])


if __name__ == "__main__":
    unittest.main()
