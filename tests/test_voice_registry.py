import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.books.book_direction import compact, plan_book
from src.books.voice_registry import (CAST_GENDER_CONFIDENCE, HARD_GENDER_CONFIDENCE, default_engines,
                                      infer_gender, load_catalog, load_overrides,
                                      map_cast, mapping_weights, merge_overrides, normalize_cast,
                                      request_casting, request_overrides, validate_catalog)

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


class MergeOverridesTest(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(merge_overrides(None, None), {})
        self.assertEqual(merge_overrides({}, {}), {})

    def test_narrator_replaced_wholesale(self):
        base = {"narrator": {"engine": "a", "voice": "x", "gender": "male"},
                "characters": {"Олена": {"engine": "e1"}}}
        extra = {"narrator": {"engine": "b", "voice": "y"}}
        merged = merge_overrides(base, extra)
        self.assertEqual(merged["narrator"], {"engine": "b", "voice": "y"})
        self.assertEqual(merged["characters"], {"Олена": {"engine": "e1"}})

    def test_base_narrator_kept_without_request_narrator(self):
        base = {"narrator": {"engine": "a", "voice": "x"}}
        merged = merge_overrides(base, {"characters": {"Олена": {"voice": "v"}}})
        self.assertEqual(merged["narrator"], {"engine": "a", "voice": "x"})

    def test_characters_merge_per_name(self):
        base = {"characters": {"Олена": {"voice": "a"}, "Філіп": {"voice": "b"}}}
        extra = {"characters": {"Філіп": {"voice": "c"}, "Дмитро": {"voice": "d"}}}
        merged = merge_overrides(base, extra)
        self.assertEqual(merged["characters"], {
            "Олена": {"voice": "a"}, "Філіп": {"voice": "c"}, "Дмитро": {"voice": "d"}})

    def test_no_mutation_of_inputs(self):
        base = {"narrator": {"engine": "a"}, "characters": {"Олена": {"voice": "x"}}}
        extra = {"narrator": {"engine": "b"}, "characters": {"Олена": {"voice": "y"}}}
        base_copy, extra_copy = copy.deepcopy(base), copy.deepcopy(extra)
        merged = merge_overrides(base, extra)
        self.assertEqual(base, base_copy)
        self.assertEqual(extra, extra_copy)
        merged["narrator"]["engine"] = "mutated"
        merged["characters"]["Олена"]["voice"] = "mutated"
        self.assertEqual(base, base_copy)
        self.assertEqual(extra, extra_copy)


class RequestOverridesTest(unittest.TestCase):
    def test_missing_casting_key_is_legacy(self):
        self.assertEqual(request_overrides({}), {})
        self.assertEqual(request_overrides({"chapters": []}), {})

    def test_casting_without_overrides(self):
        self.assertEqual(request_overrides({"casting": {}}), {})

    def test_valid_document_passed_through(self):
        doc = {"narrator": {"engine": "e"}, "characters": {"Олена": {"voice": "v"}}}
        self.assertEqual(request_overrides({"casting": {"overrides": doc}}), doc)

    def test_invalid_shapes_raise(self):
        bad_inputs = [
            {"casting": "yes"}, {"casting": ["x"]}, {"casting": 1}, {"casting": None},
            {"casting": {"overrides": "yes"}}, {"casting": {"overrides": ["x"]}},
            {"casting": {"overrides": None}},
            {"casting": {"overrides": {"characters": ["x"]}}},
            {"casting": {"overrides": {"characters": "x"}}},
            {"casting": {"overrides": {"characters": None}}},
        ]
        for bad in bad_inputs:
            with self.assertRaises(ValueError, msg=repr(bad)):
                request_overrides(bad)

    def test_whole_casting_document_validated(self):
        with self.assertRaises(ValueError):
            request_overrides({"casting": {"weights": {"tier": "no"}}})
        self.assertEqual(request_overrides({"casting": {"weights": {"tier": 1}}}), {})


class RequestCastingTest(unittest.TestCase):
    def test_missing_casting_key_is_legacy(self):
        self.assertEqual(request_casting({}), {})
        self.assertEqual(request_casting({"chapters": []}), {})

    def test_empty_and_partial_configs(self):
        self.assertEqual(request_casting({"casting": {}}), {})
        doc = {"weights": {"tier": 1}, "overrides": {"characters": {}},
               "narrator": {"engine": "e", "voice": "v"}}
        self.assertEqual(request_casting({"casting": doc}), doc)

    def test_narrator_null_is_valid(self):
        self.assertIsNone(request_casting({"casting": {"narrator": None}})["narrator"])

    def test_invalid_weights_raise(self):
        bad_values = [
            {"weights": "fast"}, {"weights": ["tier"]}, {"weights": None},
            {"weights": {"tier": "5"}}, {"weights": {"tier": True}},
            {"weights": {"distinct": -1}}, {"weights": {"gender": -0.5}},
            {"weights": {"punch": 1.5}},
        ]
        for bad in bad_values:
            with self.assertRaises(ValueError, msg=repr(bad)):
                request_casting({"casting": bad})

    def test_invalid_narrator_raises(self):
        bad_values = [
            {"narrator": "M1"}, {"narrator": ["holos-cuda", "M1"]},
            {"narrator": {}}, {"narrator": {"engine": "holos-cuda"}},
            {"narrator": {"voice": "M1"}},
            {"narrator": {"engine": "", "voice": "M1"}},
            {"narrator": {"engine": "holos-cuda", "voice": 1}},
            {"narrator": {"engine": "holos-cuda", "voice": "M1", "gender": 7}},
        ]
        for bad in bad_values:
            with self.assertRaises(ValueError, msg=repr(bad)):
                request_casting({"casting": bad})

    def test_error_messages_name_the_field(self):
        cases = [
            ({"weights": [1]}, "casting.weights must be an object"),
            ({"weights": {"tier": "5"}}, "casting.weights.tier must be a number >= 0"),
            ({"weights": {"gender": -1}}, "casting.weights.gender must be a number >= 0"),
            ({"weights": {"punch": 1}}, "casting.weights.punch is not a known weight key"),
            ({"narrator": "M1"}, "casting.narrator must be null or an object"),
            ({"narrator": {"voice": "M1"}}, "casting.narrator.engine must be a non-empty string"),
            ({"narrator": {"engine": "holos-cuda"}}, "casting.narrator.voice must be a non-empty string"),
        ]
        for bad, expected in cases:
            with self.assertRaises(ValueError) as ctx:
                request_casting({"casting": bad})
            self.assertIn(expected, str(ctx.exception), msg=repr(bad))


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

    def test_weights_argument_changes_assignment(self):
        roles = [
            {"name": "Олена", "clips": 10, "tags": ["сказала"]},
            {"name": "Галя", "clips": 5, "tags": ["сказала"]},
        ]
        with_distinct = self.map(roles)
        self.assertNotEqual((with_distinct["Галя"]["engine"], with_distinct["Галя"]["voice"]),
                            (with_distinct["Олена"]["engine"], with_distinct["Олена"]["voice"]))
        collapsed = map_cast(roles, ENGINES, overrides={},
                             weights={"tier": 2.0, "distinct": 0.0, "gender": 1.5})
        self.assertEqual((collapsed["Галя"]["engine"], collapsed["Галя"]["voice"]),
                         (collapsed["Олена"]["engine"], collapsed["Олена"]["voice"]))


class CastTableTest(unittest.TestCase):
    """Book cast-table metadata flows into mapping: pin > cast > inference."""

    def setUp(self):
        self.env = mock.patch.dict(os.environ, {}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)

    def cast_map(self, roles, cast=None, overrides=None, engines=ENGINES):
        return map_cast(roles, engines, overrides=overrides or {},
                        weights=mapping_weights(), cast=cast)

    def test_infer_gender_cast_param(self):
        result = infer_gender("Джозі", ["— Гей! — сказав Джозі."], cast="female")
        self.assertEqual((result["gender"], result["method"], result["confidence"]), ("female", "cast", 90))
        self.assertGreaterEqual(result["confidence"], HARD_GENDER_CONFIDENCE)
        self.assertFalse(result["conflict"])
        self.assertEqual(infer_gender("Олена", cast="female")["method"], "cast")

    def test_cast_gender_overrides_local_inference(self):
        roles = [{"name": "Філіп", "clips": 10, "tags": ["— Гей! — сказав Філіп."]}]
        result = self.cast_map(roles, cast=[{"name": "Філіп", "gender": "female"}])
        self.assertEqual((result["Філіп"]["gender"], result["Філіп"]["gender_method"]),
                         ("female", "cast"))
        self.assertEqual(result["Філіп"]["gender_confidence"], CAST_GENDER_CONFIDENCE)
        self.assertFalse(result["Філіп"]["gender_conflict"])
        self.assertEqual(voice_gender(result["Філіп"]["engine"], result["Філіп"]["voice"]), "female")

    def test_explicit_override_gender_beats_cast(self):
        roles = [{"name": "Філіп", "clips": 10, "tags": []}]
        overrides = {"characters": {"Філіп": {"gender": "male"}}}
        result = self.cast_map(roles, cast=[{"name": "Філіп", "gender": "female"}], overrides=overrides)
        self.assertEqual((result["Філіп"]["gender"], result["Філіп"]["gender_method"]),
                         ("male", "override"))
        self.assertEqual(result["Філіп"]["gender_confidence"], 100)

    def test_override_voice_pin_beats_cast_gender(self):
        overrides = {"characters": {"Філіп": {"engine": "holos-cuda",
                                              "voice": "male-bass-adult-ringing"}}}
        result = self.cast_map([{"name": "Філіп", "clips": 10, "tags": []}],
                               cast=[{"name": "Філіп", "gender": "female"}], overrides=overrides)
        self.assertEqual((result["Філіп"]["engine"], result["Філіп"]["voice"]),
                         ("holos-cuda", "male-bass-adult-ringing"))
        self.assertTrue(result["Філіп"]["override"])
        # The pin carries no gender, so the cast entry still fills the metadata.
        self.assertEqual(result["Філіп"]["gender_method"], "cast")

    def test_unknown_cast_gender_falls_back_to_inference(self):
        roles = [{"name": "Філіп", "clips": 10, "tags": []}]
        for gender in ("unknown", None):
            result = self.cast_map(roles, cast=[{"name": "Філіп", "gender": gender}])
            self.assertEqual((result["Філіп"]["gender"], result["Філіп"]["gender_method"],
                              result["Філіп"]["gender_confidence"]), ("male", "lexicon", 80),
                             msg=repr(gender))

    def test_alias_and_case_insensitive_matching(self):
        # "Лена" alone only reaches the low-confidence ending heuristic; the
        # cast alias match upgrades it to a hard female filter.
        result = self.cast_map([{"name": "Лена", "clips": 10, "tags": []}],
                               cast=[{"name": "Олена Петрівна", "aliases": ["Лена"], "gender": "female"}])
        self.assertEqual((result["Лена"]["gender"], result["Лена"]["gender_method"]),
                         ("female", "cast"))
        result = self.cast_map([{"name": "ФІЛІП", "clips": 10, "tags": []}],
                               cast=[{"name": "Філіп", "gender": "female"}])
        self.assertEqual(result["ФІЛІП"]["gender_method"], "cast")

    def test_first_entry_wins_on_duplicate_names(self):
        result = self.cast_map([{"name": "Філіп", "clips": 10, "tags": []}],
                               cast=[{"name": "Філіп", "gender": "female"},
                                     {"name": "Філіп", "gender": "male"}])
        self.assertEqual(result["Філіп"]["gender"], "female")

    def test_cast_age_bias_prefers_matching_catalog_age(self):
        engines = ["liltts-gpu", "holos-cuda", "supertonic-rknn-v3"]
        roles = [{"name": "Філіп", "clips": 10, "tags": ["сказав"]}]
        baseline = self.cast_map(roles, engines=engines)
        self.assertEqual((baseline["Філіп"]["engine"], baseline["Філіп"]["voice"]),
                         ("liltts-gpu", "Boyd"))
        aged = self.cast_map(roles, engines=engines,
                             cast=[{"name": "Філіп", "gender": "male", "age": "mature"}])
        self.assertEqual((aged["Філіп"]["engine"], aged["Філіп"]["voice"]),
                         ("holos-cuda", "male-baritone-mature-warm"))

    def test_cast_age_child_maps_to_young(self):
        engines = ["liltts-gpu", "holos-cuda"]
        roles = [{"name": "Олена", "clips": 10, "tags": ["сказала"]}]
        self.assertEqual(self.cast_map(roles, engines=engines)["Олена"]["voice"], "Siren")
        child = self.cast_map(roles, engines=engines, cast=[{"name": "Олена", "age": "child"}])
        self.assertEqual(child["Олена"]["voice"], "female-mezzo-young-light")

    def test_cast_age_without_matching_voices_changes_nothing(self):
        engines = ["liltts-gpu", "holos-cuda", "supertonic-rknn-v3"]
        roles = [{"name": "Філіп", "clips": 10, "tags": ["сказав"]}]
        baseline = self.cast_map(roles, engines=engines)
        # No male "young" voice exists; "unknown"/absent age never biases.
        for entry in ({"name": "Філіп", "age": "young"}, {"name": "Філіп", "age": "unknown"},
                      {"name": "Філіп"}):
            result = self.cast_map(roles, engines=engines, cast=[entry])
            self.assertEqual((result["Філіп"]["engine"], result["Філіп"]["voice"]),
                             (baseline["Філіп"]["engine"], baseline["Філіп"]["voice"]), msg=repr(entry))

    def test_dict_keyed_cast_accepted(self):
        roles = [{"name": "Джозі", "clips": 10, "tags": ["— Гей! — сказав Джозі."]}]
        as_dict = self.cast_map(roles, cast={"Джозі": {"gender": "female"}})
        as_list = self.cast_map(roles, cast=[{"name": "Джозі", "gender": "female"}])
        self.assertEqual(as_dict["Джозі"], as_list["Джозі"])
        self.assertEqual(as_dict["Джозі"]["gender_method"], "cast")

    def test_cast_never_applies_to_narrator(self):
        roles = [{"name": "Narrator", "clips": 20, "tags": [], "narrator": True}]
        result = self.cast_map(roles, cast=[{"name": "Narrator", "gender": "female"}],
                               engines=["liltts-gpu", "supertonic-rknn-v3"])
        self.assertEqual((result["Narrator"]["engine"], result["Narrator"]["voice"]),
                         ("supertonic-rknn-v3", "M1"))
        self.assertEqual(result["Narrator"]["gender_method"], "role")

    def test_missing_cast_matches_legacy(self):
        roles = [{"name": "Narrator", "clips": 20, "tags": [], "narrator": True},
                 {"name": "Олена", "clips": 10, "tags": ["сказала"]}]
        legacy = map_cast(roles, ENGINES, overrides={}, weights=mapping_weights())
        for empty in (None, [], [{}]):
            self.assertEqual(self.cast_map(roles, cast=empty), legacy, msg=repr(empty))

    def test_invalid_cast_entries_are_ignored(self):
        roles = [{"name": "Філіп", "clips": 10, "tags": []}]
        legacy = self.cast_map(roles)
        junk = ["yes", 7, None, {"gender": "female"}, {"name": ""}, {"name": "   "},
                {"name": 5}, {"name": "Філіп", "gender": "dragon"}]
        self.assertEqual(self.cast_map(roles, cast=junk), legacy)

    def test_valid_entry_survives_junk(self):
        roles = [{"name": "Філіп", "clips": 10, "tags": []}]
        result = self.cast_map(roles, cast=[None, {"name": "Філіп", "gender": "female",
                                                   "aliases": "oops", "age": 42}])
        self.assertEqual((result["Філіп"]["gender"], result["Філіп"]["gender_method"]),
                         ("female", "cast"))


class NormalizeCastTest(unittest.TestCase):
    def test_list_form_normalized(self):
        entries = normalize_cast([{"name": " Філіп ", "aliases": ["Фіп", "", 5], "gender": "Female",
                                   "age": "Mature", "prominence": "main"}])
        self.assertEqual(entries, [{"name": "Філіп", "aliases": ["Фіп"], "gender": "female",
                                    "age": "mature", "prominence": "main"}])

    def test_dict_keyed_by_name(self):
        entries = normalize_cast({"Джозі": {"gender": "female"},
                                  "Олена": {"name": "Олена К.", "age": "child"}})
        by_name = {entry["name"]: entry for entry in entries}
        self.assertEqual(by_name["Джозі"]["gender"], "female")
        self.assertEqual(by_name["Олена К."]["name"], "Олена К.")
        self.assertEqual(by_name["Олена К."]["age"], "young")  # child -> young

    def test_unrecognized_values_drop_to_none(self):
        entry = normalize_cast([{"name": "Хтось", "gender": "unknown", "age": "elder",
                                 "prominence": 5}])[0]
        self.assertEqual((entry["gender"], entry["age"], entry["prominence"]), (None, None, None))

    def test_advisory_never_raises(self):
        for junk in (None, "cast", 5, {"bad": "row"},
                     [{"name": "ok", "aliases": "oops", "age": 42}, 3, {"gender": "female"}]):
            self.assertTrue(isinstance(normalize_cast(junk), list), msg=repr(junk))
        self.assertEqual(normalize_cast({"bad": "row"}), [])
        self.assertEqual(normalize_cast("cast"), [])

    def test_idempotent(self):
        once = normalize_cast([{"name": "Філіп", "aliases": ["Фіп"], "gender": "female",
                                "age": "child", "prominence": "main"}])
        self.assertEqual(normalize_cast(once), once)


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
            "— Як справи? — запитала Галя.",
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

    def test_request_pin_beats_env_pin(self):
        engines = ["liltts-gpu", "supertonic-rknn-v3", "holos-cuda"]
        env_doc = json.dumps({"characters": {"Олена": {"engine": "holos-cuda",
                                                       "voice": "female-mezzo-young-light"}}})
        with mock.patch.dict(os.environ, {"TTS_CAST_OVERRIDES": env_doc}):
            env_only = plan_book(self.book(engines))
            data = self.book(engines)
            data["casting"] = {"overrides": {"characters": {"Олена": {
                "engine": "supertonic-rknn-v3", "voice": "F2"}}}}
            plan = plan_book(data)
        env_cast = {row["name"]: row for row in env_only["cast"]}
        self.assertEqual((env_cast["Олена"]["engine"], env_cast["Олена"]["voice"]),
                         ("holos-cuda", "female-mezzo-young-light"))
        cast = {row["name"]: row for row in plan["cast"]}
        self.assertEqual((cast["Олена"]["engine"], cast["Олена"]["voice"]),
                         ("supertonic-rknn-v3", "F2"))

    def test_request_character_pin_end_to_end(self):
        data = self.book(["liltts-gpu", "supertonic-rknn-v3", "holos-cuda"])
        data["casting"] = {"overrides": {"characters": {"Філіп": {
            "engine": "holos-cuda", "voice": "male-bass-adult-ringing"}}}}
        plan = plan_book(data)
        cast = {row["name"]: row for row in plan["cast"]}
        self.assertEqual((cast["Філіп"]["engine"], cast["Філіп"]["voice"]),
                         ("holos-cuda", "male-bass-adult-ringing"))
        pinned = [clip for clip in plan["chapters"][0]["clips"] if clip["speaker"] == "Філіп"]
        self.assertTrue(pinned)
        for clip in pinned:
            self.assertEqual(clip["prefs"]["engine"], "holos-cuda")
            self.assertEqual(clip["prefs"]["voice"], "male-bass-adult-ringing")

    def test_request_narrator_pin_applies(self):
        data = self.book(["liltts-gpu", "supertonic-rknn-v3", "holos-cuda"])
        data["casting"] = {"overrides": {"narrator": {
            "engine": "holos-cuda", "voice": "male-bass-adult-ringing"}}}
        with mock.patch.dict(os.environ, {"TTS_NARRATOR_VOICE": "liltts-gpu:Boyd"}):
            plan = plan_book(data)
        cast = {row["name"]: row for row in plan["cast"]}
        self.assertEqual((cast["Narrator"]["engine"], cast["Narrator"]["voice"]),
                         ("holos-cuda", "male-bass-adult-ringing"))

    def test_request_weights_beat_env_weights(self):
        engines = ["liltts-gpu", "supertonic-rknn-v3", "holos-cuda"]
        with mock.patch.dict(os.environ, {"TTS_VOICE_MAP_W_DISTINCT": "0"}):
            env_only = {row["name"]: (row["engine"], row["voice"])
                        for row in plan_book(self.book(engines))["cast"]}
            data = self.book(engines)
            data["casting"] = {"weights": {"distinct": 3.0}}
            request = {row["name"]: (row["engine"], row["voice"])
                       for row in plan_book(data)["cast"]}
        # distinct=0 collapses the fresh-voice preference: env alone lets both
        # characters share a voice, the request weight restores separation.
        self.assertEqual(env_only["Олена"], env_only["Галя"])
        self.assertNotEqual(request["Олена"], request["Галя"])

    def test_request_narrator_beats_env_pins(self):
        engines = ["liltts-gpu", "supertonic-rknn-v3", "holos-cuda"]
        env_doc = json.dumps({"narrator": {"engine": "liltts-gpu", "voice": "Boyd"}})
        data = self.book(engines)
        data["casting"] = {"narrator": {"engine": "supertonic-rknn-v3", "voice": "F2"}}
        with mock.patch.dict(os.environ, {"TTS_CAST_OVERRIDES": env_doc,
                                          "TTS_NARRATOR_VOICE": "holos-cuda:male-bass-adult-ringing"}):
            plan = plan_book(data)
        cast = {row["name"]: row for row in plan["cast"]}
        self.assertEqual((cast["Narrator"]["engine"], cast["Narrator"]["voice"]),
                         ("supertonic-rknn-v3", "F2"))

    def test_request_narrator_null_keeps_env_pin(self):
        engines = ["liltts-gpu", "supertonic-rknn-v3", "holos-cuda"]
        data = self.book(engines)
        data["casting"] = {"narrator": None}
        with mock.patch.dict(os.environ, {"TTS_NARRATOR_VOICE": "holos-cuda:male-bass-adult-ringing"}):
            plan = plan_book(data)
        cast = {row["name"]: row for row in plan["cast"]}
        self.assertEqual((cast["Narrator"]["engine"], cast["Narrator"]["voice"]),
                         ("holos-cuda", "male-bass-adult-ringing"))

    def test_request_narrator_null_keeps_env_overrides_narrator(self):
        engines = ["liltts-gpu", "supertonic-rknn-v3", "holos-cuda"]
        env_doc = json.dumps({"narrator": {"engine": "liltts-gpu", "voice": "Boyd"}})
        data = self.book(engines)
        data["casting"] = {"narrator": None, "overrides": {}}
        with mock.patch.dict(os.environ, {"TTS_CAST_OVERRIDES": env_doc}):
            plan = plan_book(data)
        cast = {row["name"]: row for row in plan["cast"]}
        self.assertEqual((cast["Narrator"]["engine"], cast["Narrator"]["voice"]),
                         ("liltts-gpu", "Boyd"))

    def test_env_weights_still_apply_without_casting(self):
        engines = ["liltts-gpu", "supertonic-rknn-v3", "holos-cuda"]
        baseline = {row["name"]: (row["engine"], row["voice"])
                    for row in plan_book(self.book(engines))["cast"]}
        self.assertNotEqual(baseline["Олена"], baseline["Галя"])
        with mock.patch.dict(os.environ, {"TTS_VOICE_MAP_W_DISTINCT": "0"}):
            collapsed = {row["name"]: (row["engine"], row["voice"])
                         for row in plan_book(self.book(engines))["cast"]}
        self.assertEqual(collapsed["Олена"], collapsed["Галя"])

    def test_invalid_request_casting_raises(self):
        bad_castings = [
            {"weights": {"tier": "high"}}, {"weights": {"distinct": -1}},
            {"weights": {"freshness": 1}}, {"weights": 3},
            {"narrator": "M1"}, {"narrator": {"engine": "holos-cuda"}},
            {"narrator": {"voice": "F2", "engine": 1}},
        ]
        for bad in bad_castings:
            data = self.book(["liltts-gpu"])
            data["casting"] = bad
            with self.assertRaises(ValueError, msg=repr(bad)):
                plan_book(data)

    def test_override_for_absent_speaker_ignored(self):
        engines = ["liltts-gpu", "supertonic-rknn-v3", "holos-cuda"]
        baseline = plan_book(self.book(engines))
        data = self.book(engines)
        data["casting"] = {"overrides": {"characters": {"Неіснуючий": {
            "engine": "holos-cuda", "voice": "male-bass-adult-ringing"}}}}
        plan = plan_book(data)
        self.assertEqual(plan, baseline)
        self.assertNotIn("Неіснуючий", {row["name"] for row in plan["cast"]})

    def test_legacy_input_without_casting_unchanged(self):
        engines = ["liltts-gpu", "supertonic-rknn-v3", "holos-cuda"]
        legacy = plan_book(self.book(engines))
        self.assertEqual(plan_book(dict(self.book(engines), casting={})), legacy)
        self.assertEqual(plan_book(dict(self.book(engines), casting={"overrides": {}})), legacy)

    def test_invalid_casting_shapes_raise(self):
        bad_values = ["yes", ["x"], 1, None,
                      {"overrides": "yes"}, {"overrides": ["x"]},
                      {"overrides": {"characters": []}},
                      {"overrides": {"characters": "x"}}]
        for bad in bad_values:
            data = self.book(["liltts-gpu"])
            data["casting"] = bad
            with self.assertRaises(ValueError, msg=repr(bad)):
                plan_book(data)


if __name__ == "__main__":
    unittest.main()
