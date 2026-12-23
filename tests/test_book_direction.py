import json
import os
import unittest
from unittest import mock

from src.books.book_direction import ROLE_UNKNOWN, compact, plan_book
from src.books.voice_registry import CAST_GENDER_CONFIDENCE, load_catalog


def voice_gender(engine, voice):
    for row in load_catalog()["voices"]:
        if row["engine"] == engine and row["voice"] == voice:
            return row["gender"]
    raise AssertionError(f"voice not in catalog: {engine}:{voice}")


class BookDirectionTest(unittest.TestCase):
    def test_explicit_speakers_and_turns_survive_model_error(self):
        source = [
            "Олена підійшла до Дмитра.",
            "— Привіт! — сказала Олена.",
            "— Здоров! — відповів Дмитро.",
            "— Як справи?",
        ]
        data = {"chapters": [{"id": "chapter", "clips": [
            {"id": str(i), "text": text} for i, text in enumerate(source)]}], "npu": True}

        def incorrect_model(prompt):
            batch = json.loads(prompt.split("Dialogue and context: ", 1)[1])
            return json.dumps([{"id": item["id"], "speaker": "Дмитро", "emotion": "neutral"}
                               for item in batch])

        plan = plan_book(data, incorrect_model)
        clips = plan["chapters"][0]["clips"]
        # sentence-aware-clip-splitting 2.1: speech tags are method "tag"
        # metadata now, no longer "narration" Narrator pieces, so the
        # spoken-clip filter excludes both instead of only "narration".
        dialogue = [clip for clip in clips if clip["method"] not in ("narration", "tag")]
        # BEHAVIOR CHANGE (attribution-cast-context 1.1): the untagged third
        # line goes to the model pass and its answer now stands; turn-taking
        # is a 0.4 rules-cue and no longer overrides model evidence, so the
        # old expectation of the corrected speaker "Олена" is replaced by the
        # model's "Дмитро".
        self.assertEqual([clip["speaker"] for clip in dialogue], ["Олена", "Дмитро", "Дмитро"])
        self.assertEqual(compact(" ".join(clip["text"] for clip in clips)),
                         compact(" ".join(source)))
        # Anchored lines keep the anchor method/confidence; the model-only
        # line carries "model" at 0.7.
        self.assertEqual([(clip["method"], clip["confidence"]) for clip in dialogue],
                         [("anchor", 0.95), ("anchor", 0.95), ("model", 0.7)])
        # BEHAVIOR CHANGE: the third line now carries the model's speaker, so
        # it shares Дмитро's voice with the second line instead of Олена's.
        self.assertNotEqual(dialogue[0]["prefs"]["voice"], dialogue[1]["prefs"]["voice"])
        self.assertEqual(dialogue[1]["prefs"]["voice"], dialogue[2]["prefs"]["voice"])
        # Only the untagged line was resolved by the model; anchors win instantly.
        self.assertEqual(plan["model_groups"], 1)

    def test_quality_narration_prefers_supertonic(self):
        source = {"chapters": [{"id": "chapter", "clips": [
            {"id": "1", "text": "Олена прийшла додому."},
            {"id": "2", "text": "— Привіт! — сказала Олена."}]}], "supertonic": True}
        clips = plan_book(source)["chapters"][0]["clips"]
        narrator = next(clip for clip in clips if clip["speaker"] == "Narrator")
        self.assertEqual(narrator["prefs"]["engine"], "supertonic-rknn-v3")
        self.assertEqual(narrator["prefs"]["voice"], "M1")
        self.assertFalse(any(clip["prefs"]["engine"].startswith("piper") for clip in clips))


class RequestCastingTest(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)

    def book(self):
        source = [
            "Олена підійшла до вікна.",
            "— Привіт! — сказала Олена.",
            "— Здоров! — відповів Філіп.",
            "— Як справи? — запитала Галя.",
        ]
        return {"chapters": [{"id": "chapter", "clips": [
            {"id": str(i), "text": text} for i, text in enumerate(source)]}],
            "engines": ["liltts-gpu", "supertonic-rknn-v3", "holos-cuda"]}

    def test_request_overrides_flow_into_plan(self):
        data = self.book()
        data["casting"] = {"overrides": {
            "narrator": {"engine": "holos-cuda", "voice": "male-baritone-mature-warm"},
            "characters": {"Олена": {"engine": "supertonic-rknn-v3", "voice": "F3"}}}}
        plan = plan_book(data)
        cast = {row["name"]: (row["engine"], row["voice"]) for row in plan["cast"]}
        self.assertEqual(cast["Narrator"], ("holos-cuda", "male-baritone-mature-warm"))
        self.assertEqual(cast["Олена"], ("supertonic-rknn-v3", "F3"))
        for clip in plan["chapters"][0]["clips"]:
            self.assertEqual((clip["prefs"]["engine"], clip["prefs"]["voice"]),
                             cast[clip["speaker"]])

    def test_request_weights_beat_env_weights(self):
        with mock.patch.dict(os.environ, {"TTS_VOICE_MAP_W_DISTINCT": "0"}):
            env_only = {row["name"]: (row["engine"], row["voice"])
                        for row in plan_book(self.book())["cast"]}
            data = self.book()
            data["casting"] = {"weights": {"distinct": 3.0}}
            request = {row["name"]: (row["engine"], row["voice"])
                       for row in plan_book(data)["cast"]}
        self.assertEqual(env_only["Олена"], env_only["Галя"])
        self.assertNotEqual(request["Олена"], request["Галя"])

    def test_request_narrator_beats_env_pin(self):
        data = self.book()
        data["casting"] = {"narrator": {"engine": "holos-cuda",
                                        "voice": "male-bass-adult-ringing"}}
        with mock.patch.dict(os.environ, {"TTS_NARRATOR_VOICE": "liltts-gpu:Boyd"}):
            plan = plan_book(data)
        cast = {row["name"]: (row["engine"], row["voice"]) for row in plan["cast"]}
        self.assertEqual(cast["Narrator"], ("holos-cuda", "male-bass-adult-ringing"))

    def test_request_narrator_null_keeps_env_pin(self):
        data = self.book()
        data["casting"] = {"narrator": None}
        with mock.patch.dict(os.environ, {"TTS_NARRATOR_VOICE": "holos-cuda:male-bass-adult-ringing"}):
            plan = plan_book(data)
        cast = {row["name"]: (row["engine"], row["voice"]) for row in plan["cast"]}
        self.assertEqual(cast["Narrator"], ("holos-cuda", "male-bass-adult-ringing"))

    def test_invalid_request_casting_raises(self):
        bad_castings = [
            {"weights": {"tier": "high"}}, {"weights": {"gender": -2}},
            {"weights": {"unknown_key": 1}}, {"narrator": "M1"},
            {"narrator": {"engine": "holos-cuda"}},
        ]
        for bad in bad_castings:
            data = self.book()
            data["casting"] = bad
            with self.assertRaises(ValueError, msg=repr(bad)):
                plan_book(data)


class CastDirectionTest(unittest.TestCase):
    """data["cast"] (book cast table) is advisory input to registry casting."""

    def setUp(self):
        self.env = mock.patch.dict(os.environ, {}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)

    def book(self):
        source = [
            "Олена підійшла до вікна.",
            "— Привіт! — сказала Олена.",
            "— Здоров! — відповів Філіп.",
            "— Як справи? — запитала Галя.",
        ]
        return {"chapters": [{"id": "chapter", "clips": [
            {"id": str(i), "text": text} for i, text in enumerate(source)]}],
            "engines": ["liltts-gpu", "supertonic-rknn-v3", "holos-cuda"]}

    def test_cast_gender_flows_into_plan(self):
        data = self.book()
        data["cast"] = [{"name": "Філіп", "gender": "female"}]
        plan = plan_book(data)
        cast = {row["name"]: row for row in plan["cast"]}
        self.assertEqual((cast["Філіп"]["gender"], cast["Філіп"]["gender_method"]),
                         ("female", "cast"))
        self.assertEqual(cast["Філіп"]["gender_confidence"], CAST_GENDER_CONFIDENCE)
        self.assertEqual(voice_gender(cast["Філіп"]["engine"], cast["Філіп"]["voice"]), "female")
        for clip in plan["chapters"][0]["clips"]:
            if clip["speaker"] == "Філіп":
                self.assertEqual((clip["prefs"]["engine"], clip["prefs"]["voice"]),
                                 (cast["Філіп"]["engine"], cast["Філіп"]["voice"]))

    def test_request_override_beats_cast_table(self):
        data = self.book()
        data["cast"] = [{"name": "Філіп", "gender": "female"}]
        data["casting"] = {"overrides": {"characters": {"Філіп": {"gender": "male"}}}}
        cast = {row["name"]: row for row in plan_book(data)["cast"]}
        self.assertEqual((cast["Філіп"]["gender"], cast["Філіп"]["gender_method"]),
                         ("male", "override"))

    def test_cast_alias_matches_role(self):
        data = self.book()
        data["cast"] = [{"name": "Пилип Охріменко", "aliases": ["Філіп"], "gender": "female"}]
        cast = {row["name"]: row for row in plan_book(data)["cast"]}
        self.assertEqual((cast["Філіп"]["gender"], cast["Філіп"]["gender_method"]),
                         ("female", "cast"))

    def test_cast_age_biases_plan_voice(self):
        baseline = {row["name"]: (row["engine"], row["voice"])
                    for row in plan_book(self.book())["cast"]}
        self.assertEqual(baseline["Філіп"], ("liltts-gpu", "Boyd"))
        data = self.book()
        data["cast"] = [{"name": "Філіп", "gender": "male", "age": "mature"}]
        cast = {row["name"]: (row["engine"], row["voice"]) for row in plan_book(data)["cast"]}
        self.assertEqual(cast["Філіп"], ("holos-cuda", "male-baritone-mature-warm"))
        self.assertEqual(cast["Олена"], baseline["Олена"])

    def test_invalid_cast_ignored_and_legacy_unchanged(self):
        baseline = plan_book(self.book())
        for junk in ("yes", 5, {"Філіп": "female"}, [],
                     [None, 7, {"gender": "female"}, {"name": ""},
                      {"name": "Філіп", "gender": "dragon", "age": 42}]):
            data = self.book()
            data["cast"] = junk
            self.assertEqual(plan_book(data), baseline, msg=repr(junk))


class AttributionConfidenceTest(unittest.TestCase):
    """Confidence model and fallback removal (attribution-cast-context 1.1/1.2)."""

    def setUp(self):
        self.env = mock.patch.dict(os.environ, {}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)

    @staticmethod
    def book(source):
        return {"chapters": [{"id": "chapter", "clips": [
            {"id": str(i), "text": text} for i, text in enumerate(source)]}]}

    @staticmethod
    def dialogue(plan):
        # sentence-aware-clip-splitting 2.1: tag spans are method "tag"
        # metadata now (previously indistinguishable "narration" pieces).
        return [clip for clip in plan["chapters"][0]["clips"]
                if clip["method"] not in ("narration", "tag")]

    def test_no_blind_inheritance_between_consecutive_dialogues(self):
        # BEHAVIOR CHANGE (1.1): a group must NOT inherit the previous speaker
        # just because dialogue continues. The second dialogue has no
        # attribution tag and no name in its 2-clip context window, so under
        # the old code it silently inherited "Олена"; now it stays unknown.
        source = [
            "— Привіт! — сказала Олена.",
            "Тоді тиша.",
            "І тільки вітер.",
            "— Ні!",
        ]
        dialogue = self.dialogue(plan_book(self.book(source)))
        self.assertEqual([clip["speaker"] for clip in dialogue], ["Олена", ROLE_UNKNOWN])
        self.assertEqual([(clip["method"], clip["confidence"]) for clip in dialogue],
                         [("anchor", 0.95), ("unknown", 0.0)])

    def test_recent_role_survives_only_as_low_confidence_cue(self):
        # BEHAVIOR CHANGE (1.1): the old code assigned the first group's
        # recent_role hit with method "rules" and no confidence; it now stays
        # an honest low-confidence cue. (The second group previously inherited
        # its speaker blindly; the cue evidence is what carries it now.)
        source = ["Михайло гукнув.", "— Так!"]
        dialogue = self.dialogue(plan_book(self.book(source)))
        self.assertEqual([(clip["speaker"], clip["method"], clip["confidence"]) for clip in dialogue],
                         [("Михайло", "rules-cue", 0.4)])

    def test_turn_taking_assigns_other_speaker_at_low_confidence(self):
        # BEHAVIOR CHANGE (1.1): turn-taking still fires for an untagged line
        # between alternating identified distinct speakers, but yields
        # "rules-cue" (0.4) instead of the old "dialogue turn" method.
        source = [
            "— Привіт! — сказала Олена.",
            "— Здоров! — відповів Дмитро.",
            "— Як справи?",
        ]
        dialogue = self.dialogue(plan_book(self.book(source)))
        self.assertEqual([clip["speaker"] for clip in dialogue], ["Олена", "Дмитро", "Олена"])
        self.assertEqual([(clip["method"], clip["confidence"]) for clip in dialogue],
                         [("anchor", 0.95), ("anchor", 0.95), ("rules-cue", 0.4)])

    def test_turn_taking_needs_distinct_identified_neighbors(self):
        # BEHAVIOR CHANGE (1.1): turn-taking never fires when the two
        # neighboring speakers are not distinct. g2 keeps its own recent_role
        # cue (its 2-clip window still sees the anchored line) and g3 has no
        # cue at all; both would have been blindly assigned "Олена" before.
        source = [
            "— Привіт! — сказала Олена.",
            "— Так!",
            "— Ні!",
            "— Га!",
        ]
        dialogue = self.dialogue(plan_book(self.book(source)))
        self.assertEqual([clip["speaker"] for clip in dialogue],
                         ["Олена", "Олена", "Олена", ROLE_UNKNOWN])
        self.assertEqual([(clip["method"], clip["confidence"]) for clip in dialogue],
                         [("anchor", 0.95), ("rules-cue", 0.4), ("rules-cue", 0.4), ("unknown", 0.0)])

    def test_turn_taking_needs_identified_previous_neighbor(self):
        # BEHAVIOR CHANGE (1.1): turn-taking applies only when BOTH neighbors
        # are identified. Chapter 2's first group is unidentified (fresh
        # chapter, no cues), so the following untagged group must not take the
        # earlier chapter's speaker — the old code assigned "Олена" to it.
        data = {"chapters": [
            {"id": "c1", "clips": [{"id": "1", "text": "— Ой! — сказала Олена."}]},
            {"id": "c2", "clips": [{"id": "2", "text": "— Так!"},
                                    {"id": "3", "text": "— Ні!"}]}]}
        plan = plan_book(data)
        # sentence-aware-clip-splitting 2.1: spoken-clip filters exclude the
        # new method "tag" metadata pieces as well as "narration".
        first = [clip for clip in plan["chapters"][0]["clips"]
                 if clip["method"] not in ("narration", "tag")]
        second = [clip for clip in plan["chapters"][1]["clips"]
                  if clip["method"] not in ("narration", "tag")]
        self.assertEqual(first[0]["speaker"], "Олена")
        self.assertEqual([(clip["speaker"], clip["method"], clip["confidence"]) for clip in second],
                         [(ROLE_UNKNOWN, "unknown", 0.0), (ROLE_UNKNOWN, "unknown", 0.0)])

    def test_attribution_stats_counts_spoken_clips_per_method(self):
        source = [
            "— Привіт! — сказала Олена.",    # anchor
            "— Здоров! — відповів Дмитро.",  # anchor
            "— Як справи?",                  # turn-taking -> rules-cue
            "І тиша.",                       # narrator, breaks adjacency
            "— Ой!",                         # no cue, no turn-taking -> unknown
        ]
        plan = plan_book(self.book(source))
        self.assertEqual(plan["attribution_stats"],
                         {"anchor": 2, "model-cast": 0, "model": 0, "rules-cue": 1, "unknown": 1})
        dialogue = self.dialogue(plan)
        self.assertEqual([clip["speaker"] for clip in dialogue],
                         ["Олена", "Дмитро", "Олена", ROLE_UNKNOWN])


class ModelAttributionTest(unittest.TestCase):
    """Chapter-batched model calls with cast-aware resolution (2.1/2.2/2.2b)."""

    def setUp(self):
        self.env = mock.patch.dict(os.environ, {}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)

    @staticmethod
    def batch(prompt):
        return json.loads(prompt.split("Dialogue and context: ", 1)[1])

    @staticmethod
    def dialogue(plan, chapter=0):
        # sentence-aware-clip-splitting 2.1: tag spans are method "tag"
        # metadata now (previously indistinguishable "narration" pieces).
        return [clip for clip in plan["chapters"][chapter]["clips"]
                if clip["method"] not in ("narration", "tag")]

    def test_cast_answer_normalizes_to_canonical_name(self):
        data = {"chapters": [{"id": "chapter", "clips": [
            {"id": "1", "text": "— Привіт!"},
            {"id": "2", "text": "— Здоров!"}]}],
            "cast": [{"name": "Олена", "aliases": ["Лена"], "gender": "female", "prominence": "main"}]}
        prompts = []

        def infer(prompt):
            prompts.append(prompt)
            return json.dumps([{"id": item["id"], "speaker": "лена", "emotion": "sad"}
                               for item in self.batch(prompt)])

        plan = plan_book(data, infer)
        dialogue = self.dialogue(plan)
        # 2.2: the alias answer matches the cast table case-insensitively and
        # normalizes to the canonical name at model-cast confidence.
        self.assertEqual([(clip["speaker"], clip["method"], clip["confidence"]) for clip in dialogue],
                         [("Олена", "model-cast", 0.9), ("Олена", "model-cast", 0.9)])
        self.assertEqual(plan["attribution_stats"],
                         {"anchor": 0, "model-cast": 2, "model": 0, "rules-cue": 0, "unknown": 0})
        # 2.1a: the prompt carries the cast list; 2.1c: the unknown instruction.
        self.assertIn("Cast: Олена (aliases: Лена; female; main)", prompts[0])
        self.assertIn("Answer unknown when uncertain", prompts[0])

    def test_model_answer_without_cast_match_is_kept(self):
        data = {"chapters": [{"id": "chapter", "clips": [{"id": "1", "text": "— Привіт!"}]}]}
        prompts = []

        def infer(prompt):
            prompts.append(prompt)
            return json.dumps([{"id": item["id"], "speaker": "Богдан", "emotion": "neutral"}
                               for item in self.batch(prompt)])

        dialogue = self.dialogue(plan_book(data, infer))
        self.assertEqual([(clip["speaker"], clip["method"], clip["confidence"]) for clip in dialogue],
                         [("Богдан", "model", 0.7)])
        # 2.1a: no cast table in the input -> no cast section in the prompt.
        self.assertNotIn("Cast: ", prompts[0])

    def test_model_unknown_answer_keeps_rules_state(self):
        data = {"chapters": [{"id": "chapter", "clips": [
            {"id": "1", "text": "Михайло гукнув."},
            {"id": "2", "text": "— Так!"}]}]}

        def infer(prompt):
            return json.dumps([{"id": item["id"], "speaker": "unknown", "emotion": "neutral"}
                               for item in self.batch(prompt)])

        plan = plan_book(data, infer)
        dialogue = self.dialogue(plan)
        # 2.2: an unknown answer falls back to the group's rules-cue state.
        self.assertEqual([(clip["speaker"], clip["method"], clip["confidence"]) for clip in dialogue],
                         [("Михайло", "rules-cue", 0.4)])
        self.assertEqual(plan["attribution_stats"],
                         {"anchor": 0, "model-cast": 0, "model": 0, "rules-cue": 1, "unknown": 0})

    def test_one_model_call_per_chapter(self):
        data = {"chapters": [
            {"id": "c1", "clips": [{"id": "1", "text": "— Привіт! — сказала Олена."}]},
            {"id": "c2", "clips": [{"id": "2", "text": "— Так! — сказав він."},
                                    {"id": "3", "text": "— Ні!"}]}]}
        prompts = []

        def infer(prompt):
            prompts.append(prompt)
            return json.dumps([{"id": item["id"], "speaker": "Богдан", "emotion": "neutral"}
                               for item in self.batch(prompt)])

        plan = plan_book(data, infer)
        # 2.1: one call per chapter (anchor groups ride along with
        # explicit_speaker; no more 3-group batching).
        self.assertEqual(len(prompts), 2)
        self.assertEqual([len(self.batch(prompt)) for prompt in prompts], [1, 2])
        self.assertIn("explicit_speaker", prompts[0])
        c1 = self.dialogue(plan, 0)
        # Anchors keep their speaker even when the model answers differently.
        self.assertEqual([(clip["speaker"], clip["method"], clip["confidence"]) for clip in c1],
                         [("Олена", "anchor", 0.95)])
        c2 = self.dialogue(plan, 1)
        self.assertEqual([(clip["speaker"], clip["method"], clip["confidence"]) for clip in c2],
                         [("Богдан", "model", 0.7), ("Богдан", "model", 0.7)])
        self.assertEqual(plan["model_groups"], 2)

    def test_history_uses_resolved_speakers_else_raw_tags(self):
        data = {"chapters": [
            {"id": "c1", "clips": [{"id": "1", "text": "— Привіт! — сказала Олена."}]},
            {"id": "c2", "clips": [{"id": "2", "text": "— Так! — сказав він."},
                                    {"id": "3", "text": "— Ні!"}]}]}
        prompts = []

        def infer(prompt):
            prompts.append(prompt)
            return json.dumps([{"id": item["id"], "speaker": "Богдан", "emotion": "neutral"}
                               for item in self.batch(prompt)])

        plan_book(data, infer)
        first, second = (self.batch(prompt) for prompt in prompts)
        # 2.1b: the first group has no previous turns at all.
        self.assertEqual(first[0]["history"], [])
        # Chapter 2's first group sees chapter 1's resolved anchor speaker.
        self.assertEqual(second[0]["history"], [{"speech": "— Привіт!", "speaker": "Олена"}])
        # The same chapter's second group is not answered yet: raw tag fallback.
        self.assertEqual(second[1]["history"], [
            {"speech": "— Привіт!", "speaker": "Олена"},
            {"speech": "— Так!", "tag": "— сказав він."}])

    def test_oversized_chapter_splits_at_group_boundaries(self):
        speech = "—" + " слово" * 490 + "!"  # ~2.9k chars per dialogue
        data = {"chapters": [{"id": "c", "clips": [
            {"id": str(i), "text": speech} for i in range(7)]}]}
        sizes = []

        def infer(prompt):
            sizes.append(len(self.batch(prompt)))
            return json.dumps([{"id": item["id"], "speaker": "Богдан", "emotion": "neutral"}
                               for item in self.batch(prompt)])

        plan = plan_book(data, infer)
        # 2.1: the ~12000-char cap splits the chapter at dialogue-group
        # boundaries only: three groups, three groups, then the last one.
        self.assertEqual(sizes, [3, 3, 1])
        self.assertEqual(plan["attribution_stats"]["model"], 7)

    def test_failed_model_answer_keeps_rules_state(self):
        data = {"chapters": [{"id": "chapter", "clips": [
            {"id": "1", "text": "Михайло гукнув."},
            {"id": "2", "text": "— Так!"}]}]}

        def broken(prompt):
            raise RuntimeError("model exploded")

        plan = plan_book(data, broken)
        dialogue = self.dialogue(plan)
        self.assertEqual([(clip["speaker"], clip["method"], clip["confidence"]) for clip in dialogue],
                         [("Михайло", "rules-cue", 0.4)])
        self.assertEqual(plan["attribution_stats"]["model"], 0)
        # Invalid JSON is just as survivable as a raised error.
        plan = plan_book(data, lambda prompt: "це не JSON")
        dialogue = self.dialogue(plan)
        self.assertEqual([(clip["speaker"], clip["method"], clip["confidence"]) for clip in dialogue],
                         [("Михайло", "rules-cue", 0.4)])
        self.assertEqual(plan["model_groups"], 0)


class TagMetadataTest(unittest.TestCase):
    """Speech tags are metadata (method "tag"), never synthesizable clips
    (sentence-aware-clip-splitting 2.1/2.4, owner decision 2026-12-23)."""

    def setUp(self):
        self.env = mock.patch.dict(os.environ, {}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)

    @staticmethod
    def book(source):
        return {"chapters": [{"id": "chapter", "clips": [
            {"id": str(i), "text": text} for i, text in enumerate(source)]}]}

    @staticmethod
    def spoken(clips):
        return [clip for clip in clips if clip["method"] not in ("narration", "tag")]

    def test_tag_spans_become_tag_pieces_not_narrator_clips(self):
        # BEHAVIOR CHANGE (2.1): a tag span used to be emitted exactly like a
        # narration piece (method "narration", speaker "Narrator"), so the
        # bot saved it as a Narrator segment and read «— сказала Олена.»
        # aloud. It now carries method "tag": still present in the plan's
        # clip list with its full text (the Rust save_plan joins every piece
        # to verify the source text), but never a synthesizable segment.
        source = [
            "Олена підійшла до вікна.",
            "— Привіт! — сказала Олена.",
            "— Раз! — гукнув Дмитро. — Два! — відповіла Галя.",
        ]
        clips = plan_book(self.book(source))["chapters"][0]["clips"]
        tags = [clip for clip in clips if clip["method"] == "tag"]
        self.assertEqual([clip["text"] for clip in tags],
                         ["— сказала Олена.", "— гукнув Дмитро.", "— відповіла Галя."])
        # Tag pieces stay plain metadata carriers: Narrator speaker, no
        # confidence, no character voice.
        self.assertTrue(all(clip["speaker"] == "Narrator" for clip in tags))
        self.assertTrue(all("confidence" not in clip for clip in tags))
        # Plain prose keeps its Narrator narration piece unchanged.
        self.assertEqual([clip["text"] for clip in clips if clip["method"] == "narration"],
                         ["Олена підійшла до вікна."])

    def test_spoken_piece_count_and_text_unchanged(self):
        # BEHAVIOR CHANGE (2.1) touched only tag pieces: one spoken piece per
        # spoken span, same methods vocabulary, and no tag text embedded in
        # the spoken piece (tags were never inside spoken text, so nothing is
        # double-handled now that tags also leave the piece as metadata).
        source = ["Олена підійшла до вікна.", "— Привіт! — сказала Олена.", "— Як справи?"]
        clips = plan_book(self.book(source))["chapters"][0]["clips"]
        spoken = self.spoken(clips)
        self.assertEqual([clip["text"] for clip in spoken], ["— Привіт!", "— Як справи?"])
        self.assertEqual([clip["method"] for clip in spoken], ["anchor", "rules-cue"])
        self.assertEqual([clip["speaker"] for clip in spoken], ["Олена", "Олена"])
        self.assertFalse(any("сказала" in clip["text"] for clip in spoken))

    def test_text_reconstruction_holds_with_tags(self):
        # The Rust save_plan verifies each source clip against ALL of its
        # plan pieces (tags included), so the joined piece text must still
        # reproduce the source clip exactly.
        source = [
            "Олена підійшла до вікна.",
            "— Привіт! — сказала Олена.",
            "— Раз! — гукнув Дмитро. — Два! — відповіла Галя.",
            "«— текст — ми!»",
        ]
        clips = plan_book(self.book(source))["chapters"][0]["clips"]
        by_source = {}
        for clip in clips:
            by_source.setdefault(clip["source_id"], []).append(clip)
        self.assertEqual([compact(" ".join(clip["text"] for clip in by_source[str(i)]))
                          for i in range(len(source))],
                         [compact(text) for text in source])
        # A tag-less tail the splitter kept inside the spoken span
        # («— текст — ми!») is one spoken piece, never split and re-tagged.
        self.assertEqual([(clip["text"], clip["method"] == "tag") for clip in by_source["3"]],
                         [("«— текст — ми!»", False)])

    def test_clip_that_is_only_a_tag_yields_tag_piece(self):
        # BEHAVIOR CHANGE (2.1): a clip's tag-only tail must surface as
        # method "tag", never as a synthesizable Narrator clip. Reachability
        # note: split_dialogue always marks the first span of a dialogue-led
        # clip as spoken, so within one source clip a tag piece never stands
        # alone; the clip below is the realizable "only a tag after the
        # spoken span" shape. (A clip with no spoken span at all is prose by
        # split_dialogue's contract — see the next test.)
        clips = plan_book(self.book(["— Так! — мовив він."]))["chapters"][0]["clips"]
        self.assertEqual([(clip["text"], clip["method"]) for clip in clips],
                         [("— Так!", "unknown"), ("— мовив він.", "tag")])

    def test_prose_without_spoken_span_stays_narration(self):
        # Guard for the same contract: the only realizable clip shape with no
        # spoken span is plain prose (split_dialogue's [(text, False)] path),
        # and it must stay a synthesizable Narrator narration piece — only
        # tag spans of dialogue clips become metadata.
        source = ["Олена прийшла додому.", "Михайло гукнув."]
        clips = plan_book(self.book(source))["chapters"][0]["clips"]
        self.assertEqual([(clip["text"], clip["method"], clip["speaker"]) for clip in clips],
                         [("Олена прийшла додому.", "narration", "Narrator"),
                          ("Михайло гукнув.", "narration", "Narrator")])

    def test_group_tag_metadata_unchanged_for_attribution(self):
        # group["tag"] (what the model prompt and history rows see) is
        # untouched by the piece-level change: full tag span text, leading
        # dash included.
        prompts = []

        def infer(prompt):
            prompts.append(prompt)
            batch = json.loads(prompt.split("Dialogue and context: ", 1)[1])
            return json.dumps([{"id": item["id"], "speaker": "Олена", "emotion": "neutral"}
                               for item in batch])

        plan_book(self.book(["— Привіт! — сказала Олена.", "— Так! — мовив він."]), infer)
        batch = json.loads(prompts[0].split("Dialogue and context: ", 1)[1])
        self.assertEqual([entry["tag"] for entry in batch], ["— сказала Олена.", "— мовив він."])

    def test_attribution_stats_ignore_tag_pieces(self):
        # Tag pieces are attribution metadata, not evidence: the spoken-clip
        # stats count the same clips as before the change.
        plan = plan_book(self.book(["— Привіт! — сказала Олена.", "І тиша."]))
        self.assertEqual(plan["attribution_stats"],
                         {"anchor": 1, "model-cast": 0, "model": 0, "rules-cue": 0, "unknown": 0})


if __name__ == "__main__":
    unittest.main()
