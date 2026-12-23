"""Unit tests for src.books.cast_extraction.

The provider is always mocked (an injected fake callable or a keyless client
that fails before any request); these tests never touch the network.
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.books.cast_extraction import (FALLBACK_CONFIDENCE, FALLBACK_SOURCE, SAMPLE_MAX_CHARS,
                                       build_prompt, extract_cast, fallback_rows, parse_extraction,
                                       sample_chapters, sample_hash)

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "src" / "books" / "cast_extraction.py"


def valid_row(name="Іван", **overrides):
    row = {"name": name, "aliases": [], "gender": "unknown", "age": "unknown",
           "prominence": "minor", "description": "", "sample_quote": ""}
    row.update(overrides)
    return row


def chapter(marker, lines):
    return {"id": f"ch-{marker}", "clips": [{"id": f"{marker}-{i}", "text": line}
                                            for i, line in enumerate(lines)]}


def marker_chapter(index, line_count=4, dialogue=False):
    lines = ["— Репліка. — сказав Іван." if dialogue else f"Оповідь {index} рядок {i}."
             for i in range(line_count)]
    return chapter(f"МІТКА{index}", [f"МІТКА{index} початок."] + lines + [f"МІТКА{index} кінець."])


def fixed_chapter(index, length):
    head, tail = f"МІТКА{index} ", f" КІНЕЦЬ{index}"
    text = head + "а" * (length - len(head) - len(tail)) + tail
    assert len(text) == length
    return chapter(f"МІТКА{index}", [text])


def fake_provider(answer):
    def infer(prompt):
        return answer
    return infer


class SampleChaptersTest(unittest.TestCase):
    def test_first_chapter_always_included(self):
        chapters = [marker_chapter(i) for i in range(4)]  # all narration: ties -> chapter order
        text, _ = sample_chapters(chapters)
        self.assertIn("МІТКА0", text)
        self.assertIn("МІТКА1", text)
        self.assertIn("МІТКА2", text)
        self.assertNotIn("МІТКА3", text)

    def test_dialogue_dense_chapters_selected(self):
        chapters = [
            marker_chapter(0),                                   # first, kept unconditionally
            marker_chapter(1, dialogue=True),                    # ratio 1.0
            marker_chapter(2),                                   # ratio 0.0
            {"id": "ch3", "clips": [
                {"id": f"d{i}", "text": "— Репліка. — сказав Іван." if i % 2 else f"Оповідь {i}."}
                for i in range(10)] + ["МІТКА3 кінець."]},       # ratio ~0.45
        ]
        text, _ = sample_chapters(chapters)
        self.assertIn("МІТКА0", text)
        self.assertIn("МІТКА1", text)
        self.assertIn("МІТКА3", text)
        self.assertNotIn("МІТКА2", text)

    def test_cap_truncates_lowest_priority_first(self):
        chapters = [fixed_chapter(i, 10000) for i in range(4)]
        text, digest = sample_chapters(chapters)
        self.assertEqual(len(text), SAMPLE_MAX_CHARS)  # 10000 + 10000 + truncated rest
        self.assertIn("МІТКА0", text)          # higher priority kept whole
        self.assertIn("КІНЕЦЬ0", text)
        self.assertIn("КІНЕЦЬ1", text)
        self.assertIn("МІТКА2", text)          # lowest priority included but cut
        self.assertNotIn("КІНЕЦЬ2", text)
        self.assertNotIn("МІТКА3", text)       # nothing left for it
        self.assertEqual(digest, sample_hash(text))

    def test_cap_respected_with_many_chapters(self):
        chapters = [marker_chapter(i, line_count=40) for i in range(30)]
        text, digest = sample_chapters(chapters)
        self.assertLessEqual(len(text), SAMPLE_MAX_CHARS)
        starts = sorted(line for line in text.split("\n")
                        if line.startswith("МІТКА") and line.endswith("початок."))
        self.assertEqual(starts, ["МІТКА0 початок.", "МІТКА1 початок.", "МІТКА2 початок."])
        self.assertEqual(digest, sample_hash(text))

    def test_hash_is_sha256_of_exact_sample_text(self):
        chapters = [marker_chapter(0), marker_chapter(1, dialogue=True)]
        text, digest = sample_chapters(chapters)
        self.assertEqual(digest, hashlib.sha256(text.encode("utf-8")).hexdigest())
        self.assertEqual(sample_chapters(chapters)[1], digest)  # stable across calls
        self.assertEqual(len(digest), 64)

    def test_non_list_chapters_rejected(self):
        with self.assertRaises(ValueError):
            sample_chapters("not a list")

    def test_empty_book_gives_empty_sample(self):
        text, digest = sample_chapters([])
        self.assertEqual(text, "")
        self.assertEqual(digest, hashlib.sha256(b"").hexdigest())


class BuildPromptTest(unittest.TestCase):
    def test_prompt_requests_strict_json_schema(self):
        prompt = build_prompt("ЗРАЗОК")
        self.assertIn("STRICT JSON", prompt)
        self.assertIn("no markdown fences", prompt)
        for field in ("name", "aliases", "gender", "age", "prominence", "description", "sample_quote"):
            self.assertIn(f'"{field}"', prompt)
        for value in ("male", "female", "unknown", "child", "young", "adult", "mature",
                      "main", "secondary", "minor"):
            self.assertIn(value, prompt)

    def test_prompt_carries_sample_and_narrator_rule(self):
        prompt = build_prompt("Текст першого розділу.")
        self.assertIn("Текст першого розділу.", prompt)
        self.assertIn("Оповідач", prompt)
        self.assertIn("ONLY", prompt)
        self.assertIn("first-person", prompt)


class ParseExtractionTest(unittest.TestCase):
    def test_valid_array_is_normalized(self):
        raw = json.dumps([
            valid_row(" Іван ", gender="MALE", age="adult", prominence="MAIN",
                      aliases=["Івась"], description=" Головний герой. ", sample_quote=" Привіт! "),
            valid_row("Олена", gender="чоловіча", age="стара", prominence="головна"),
            valid_row("  "),  # empty name -> dropped
            "сміття", None,  # non-object entries -> dropped
        ], ensure_ascii=False)
        self.assertEqual(parse_extraction(raw), [
            valid_row("Іван", gender="male", age="adult", prominence="main",
                      aliases=["Івась"], description="Головний герой.", sample_quote="Привіт!"),
            valid_row("Олена"),
        ])

    def test_missing_keys_get_defaults(self):
        self.assertEqual(parse_extraction('[{"name": "Іван"}]'), [valid_row("Іван")])

    def test_wrapped_object_accepted(self):
        raw = json.dumps({"characters": [valid_row("Іван", gender="male")]}, ensure_ascii=False)
        self.assertEqual(parse_extraction(raw), [valid_row("Іван", gender="male")])

    def test_wrapped_object_without_characters_raises(self):
        with self.assertRaises(ValueError):
            parse_extraction('{"foo": []}')

    def test_aliases_deduped_and_name_alias_removed(self):
        raw = json.dumps([valid_row("Іван", aliases=["Івась", " іван ", "Івась", "", 5, "Іван"])],
                         ensure_ascii=False)
        self.assertEqual(parse_extraction(raw), [valid_row("Іван", aliases=["Івась"])])

    def test_case_insensitive_duplicate_names_merge_first_wins(self):
        raw = json.dumps([
            valid_row("Іван", gender="male", aliases=["Івась"]),
            valid_row("ІВАН", gender="female", age="child", prominence="main", aliases=["Івасик"]),
        ], ensure_ascii=False)
        self.assertEqual(parse_extraction(raw),
                         [valid_row("Іван", gender="male", aliases=["Івась", "Івасик"])])

    def test_unparseable_output_raises(self):
        for bad in ("Не можу допомогти з цим.", '{"name": "Іван"}', ""):
            with self.assertRaises(ValueError):
                parse_extraction(bad)

    def test_empty_array_is_valid(self):
        self.assertEqual(parse_extraction("[]"), [])

    def test_markdown_fence_and_commentary_tolerated(self):
        fenced = "```json\n" + json.dumps([valid_row("Іван")], ensure_ascii=False) + "\n```"
        self.assertEqual(parse_extraction(fenced), [valid_row("Іван")])
        chatty = "Ось результат: " + json.dumps([valid_row("Олена")], ensure_ascii=False)
        self.assertEqual(parse_extraction(chatty), [valid_row("Олена")])


class FallbackRowsTest(unittest.TestCase):
    def test_explicit_tags_extract_names_and_gender(self):
        text = "— Привіт! — сказала Олена.\n— Здоров! — відповів Дмитро.\n"
        rows = fallback_rows(text)
        self.assertEqual([row["name"] for row in rows], ["Олена", "Дмитро"])
        self.assertEqual(rows[0]["gender"], "female")
        self.assertEqual(rows[1]["gender"], "male")
        for row in rows:
            self.assertEqual(row["age"], "unknown")
            self.assertEqual(row["prominence"], "minor")
            self.assertEqual(row["aliases"], [])
            self.assertEqual(row["confidence"], FALLBACK_CONFIDENCE)
            self.assertEqual(row["source"], FALLBACK_SOURCE)
        self.assertIn("сказала Олена", rows[0]["sample_quote"])

    def test_plural_verb_gives_unknown_gender(self):
        rows = fallback_rows("Козаки сказали: — Гей!\n")
        self.assertEqual([row["name"] for row in rows], ["Козаки"])
        self.assertEqual(rows[0]["gender"], "unknown")
        self.assertEqual(rows[0]["confidence"], FALLBACK_CONFIDENCE)

    def test_pronoun_subject_is_ignored(self):
        self.assertEqual(fallback_rows("Він сказав: — Привіт.\n"), [])

    def test_repeated_mentions_dedupe_first_occurrence_wins(self):
        text = "— Раз! — сказав Іван.\n— Два! — сказав Іван.\n— Три! — сказала Олена.\n"
        rows = fallback_rows(text)
        self.assertEqual([row["name"] for row in rows], ["Іван", "Олена"])
        self.assertIn("сказав Іван", rows[0]["sample_quote"])

    def test_fallback_is_deterministic(self):
        text = "— Привіт! — сказала Олена.\n— Здоров! — відповів Дмитро.\n"
        self.assertEqual(fallback_rows(text), fallback_rows(text))


class ExtractCastTest(unittest.TestCase):
    SAMPLE = "— Привіт! — сказала Олена.\n— Здоров! — відповів Дмитро.\n"

    def test_valid_provider_output_is_marked(self):
        answer = json.dumps([valid_row("Олена", gender="female", prominence="main")],
                            ensure_ascii=False)
        rows, meta = extract_cast(self.SAMPLE, "mistral", model="test-model",
                                  infer_fn=fake_provider(answer))
        self.assertEqual(rows, [{**valid_row("Олена", gender="female", prominence="main"),
                                 "confidence": 1.0, "source": "mistral"}])
        self.assertEqual(meta["provider"], "mistral")
        self.assertEqual(meta["model"], "test-model")
        self.assertEqual(meta["sample_hash"], sample_hash(self.SAMPLE))
        self.assertFalse(meta["degraded"])

    def test_infer_fn_receives_the_extraction_prompt(self):
        seen = {}

        def infer(prompt):
            seen["prompt"] = prompt
            return "[]"

        extract_cast(self.SAMPLE, "mistral", infer_fn=infer)
        self.assertEqual(seen["prompt"], build_prompt(self.SAMPLE))

    def test_malformed_output_falls_back_degraded(self):
        rows, meta = extract_cast(self.SAMPLE, "mistral", infer_fn=fake_provider("я не зрозумів"))
        self.assertEqual([row["name"] for row in rows], ["Олена", "Дмитро"])
        self.assertEqual(rows[0]["source"], FALLBACK_SOURCE)
        self.assertEqual(rows[0]["confidence"], FALLBACK_CONFIDENCE)
        self.assertTrue(meta["degraded"])
        self.assertEqual(meta["provider"], "mistral")

    def test_provider_exception_falls_back_degraded(self):
        def broken(prompt):
            raise RuntimeError("boom")

        rows, meta = extract_cast(self.SAMPLE, "mistral", infer_fn=broken)
        self.assertEqual(rows[0]["source"], FALLBACK_SOURCE)
        self.assertTrue(meta["degraded"])

    def test_empty_provider_array_is_valid_not_degraded(self):
        rows, meta = extract_cast(self.SAMPLE, "mistral", infer_fn=fake_provider("[]"))
        self.assertEqual(rows, [])
        self.assertFalse(meta["degraded"])

    def test_rules_provider_needs_no_network(self):
        rows, meta = extract_cast(self.SAMPLE, "rules")
        self.assertEqual([row["name"] for row in rows], ["Олена", "Дмитро"])
        self.assertEqual(rows[0]["source"], FALLBACK_SOURCE)
        self.assertEqual(meta["provider"], "rules")
        self.assertIsNone(meta["model"])
        self.assertFalse(meta["degraded"])  # deliberate local run, not a degradation
        self.assertEqual(meta["sample_hash"], sample_hash(self.SAMPLE))

    def test_unknown_provider_uses_rules(self):
        rows, meta = extract_cast(self.SAMPLE, "dne")
        self.assertEqual(rows, fallback_rows(self.SAMPLE))
        self.assertEqual(meta["provider"], "rules")
        self.assertFalse(meta["degraded"])

    def test_narrator_row_is_preserved(self):
        answer = json.dumps([valid_row("Оповідач", prominence="main", gender="male"),
                             valid_row("Іван", gender="male")], ensure_ascii=False)
        rows, _ = extract_cast("Я йшов дорогою. Іван ішов попереду.", "mistral",
                               infer_fn=fake_provider(answer))
        self.assertEqual([row["name"] for row in rows], ["Оповідач", "Іван"])
        self.assertEqual(rows[0]["source"], "mistral")

    def test_keyless_mistral_client_degrades_without_network(self):
        env = os.environ.copy()
        env.pop("TTS_MISTRAL_API_KEY", None)
        env.pop("TTS_MISTRAL_MODEL", None)
        with mock.patch.dict(os.environ, env, clear=True):
            rows, meta = extract_cast(self.SAMPLE, "mistral")
        self.assertEqual(rows, fallback_rows(self.SAMPLE))
        self.assertTrue(meta["degraded"])  # missing key fails before any request
        self.assertIsNone(meta["model"])


class CliTest(unittest.TestCase):
    BOOK = {"chapters": [{"id": "c1", "clips": [
        {"id": "1", "text": "— Привіт! — сказала Олена."},
        {"id": "2", "text": "— Здоров! — відповів Дмитро."},
    ]}]}
    BOOK_TEXT = "— Привіт! — сказала Олена.\n— Здоров! — відповів Дмитро."

    def run_cli(self, book_text, *extra_args, expect_code=0):
        """Run the CLI in a temp dir; returns (run, parsed output document or None).

        The output file is read (if written) before the temp dir disappears.
        """
        env = {k: v for k, v in os.environ.items()
               if k not in ("TTS_MISTRAL_API_KEY", "TTS_MISTRAL_MODEL", "TTS_MISTRAL_BASE_URL")}
        env.update(PYTHONIOENCODING="utf-8", PYTHONPATH=str(REPO_ROOT))
        result = None
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = Path(tmp_dir)
            book, out = tmp / "book.json", tmp / "out.json"
            book.write_text(book_text, encoding="utf-8")
            argv = [sys.executable, str(SCRIPT), "--input", str(book), *extra_args]
            if "--output" in extra_args:
                argv.append(str(out))
            run = subprocess.run(argv, cwd=REPO_ROOT, env=env, capture_output=True,
                                 encoding="utf-8", timeout=120)
            self.assertEqual(run.returncode, expect_code,
                             f"stdout={run.stdout!r} stderr={run.stderr!r}")
            if out.exists():
                result = json.loads(out.read_text(encoding="utf-8"))
        return run, result

    def test_cli_writes_output_file(self):
        run, result = self.run_cli(json.dumps(self.BOOK, ensure_ascii=False),
                                   "--provider", "rules", "--output")
        self.assertEqual([row["name"] for row in result["rows"]], ["Олена", "Дмитро"])
        self.assertEqual(result["rows"][0]["source"], FALLBACK_SOURCE)
        self.assertEqual(result["meta"]["provider"], "rules")
        self.assertFalse(result["meta"]["degraded"])
        self.assertEqual(result["sample_hash"], result["meta"]["sample_hash"])
        self.assertEqual(result["sample_hash"], sample_hash(self.BOOK_TEXT))
        self.assertEqual(run.stdout, "")

    def test_cli_prints_one_line_status_without_output(self):
        run, _ = self.run_cli(json.dumps(self.BOOK, ensure_ascii=False), "--provider", "rules")
        self.assertEqual(run.stdout.count("\n"), 1)
        result = json.loads(run.stdout)
        self.assertIn("rows", result)
        self.assertIn("meta", result)
        self.assertIn("sample_hash", result)

    def test_cli_mistral_without_key_degrades_exit_zero(self):
        run, result = self.run_cli(json.dumps(self.BOOK, ensure_ascii=False),
                                   "--provider", "mistral", "--model", "test-model", "--output")
        self.assertEqual(result["rows"], fallback_rows(self.BOOK_TEXT))
        self.assertTrue(result["meta"]["degraded"])
        self.assertEqual(result["meta"]["provider"], "mistral")
        self.assertEqual(result["meta"]["model"], "test-model")

    def test_cli_invalid_json_exits_two(self):
        self.run_cli("{not json", "--provider", "rules", "--output", expect_code=2)

    def test_cli_wrong_shape_exits_two(self):
        self.run_cli(json.dumps({"foo": 1}), "--provider", "rules", "--output", expect_code=2)


if __name__ == "__main__":
    unittest.main()



class HashOnlyCliTest(CliTest):
    """--hash-only: staleness digest without extraction (Rust bot contract)."""

    def test_hash_only_matches_extraction_hash(self):
        plain, _ = self.run_cli(json.dumps(self.BOOK), "--provider", "rules")
        document = json.loads(plain.stdout)
        hashed, _ = self.run_cli(json.dumps(self.BOOK), "--hash-only")
        self.assertEqual(json.loads(hashed.stdout),
                         {"sample_hash": document["sample_hash"]})

    def test_hash_only_writes_output_file(self):
        plain, _ = self.run_cli(json.dumps(self.BOOK), "--provider", "rules")
        document = json.loads(plain.stdout)
        run, out = self.run_cli(json.dumps(self.BOOK), "--hash-only", "--output")
        self.assertEqual(out, {"sample_hash": document["sample_hash"]})
