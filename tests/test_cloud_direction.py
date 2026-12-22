import json
import unittest
import urllib.error
from unittest import mock

from src.books.cloud_direction import (MistralProvider, ProviderError, RulesProvider,
                                       get_provider, providers, run_direction)


def fake_response(payload):
    class Response:
        def __init__(self, data):
            self.data = data

        def read(self):
            return json.dumps(self.data).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    return Response(payload)


class MistralProviderTest(unittest.TestCase):
    def setUp(self):
        self.provider = MistralProvider(api_key="test-key", base_url="https://api.test",
                                        model="test-model")

    def test_models_are_listed_and_filtered(self):
        payload = {"data": [
            {"id": "mistral-5-0-flash", "capabilities": {"completion_chat": True}},
            {"id": "mistral-embed", "capabilities": {"embeddings": True}},
            {"id": "ministral-8b-latest", "capabilities": {"completion_chat": True}},
        ]}
        with mock.patch("urllib.request.urlopen", return_value=fake_response(payload)):
            models = self.provider.models()
        self.assertEqual([m["id"] for m in models],
                         ["ministral-8b-latest", "mistral-5-0-flash"])

    def test_default_model_prefers_known_chat_models(self):
        provider = MistralProvider(api_key="test-key", base_url="https://api.test")
        with mock.patch("urllib.request.urlopen", return_value=fake_response(
                {"data": [{"id": "mistral-5-0-flash", "capabilities": {"completion_chat": True}}]})):
            self.assertEqual(provider.default_model(), "mistral-5-0-flash")

    def test_infer_joins_reasoning_content_parts(self):
        payload = {"choices": [{"message": {"content": [
            {"type": "thinking", "thinking": [{"type": "text", "text": "hmm"}]},
            {"type": "text", "text": '[{"id":0,"speaker":"Філіп","emotion":"neutral"}]'},
        ]}}]}
        with mock.patch("urllib.request.urlopen", return_value=fake_response(payload)) as call:
            answer = self.provider.infer("prompt")
        self.assertEqual(answer, '[{"id":0,"speaker":"Філіп","emotion":"neutral"}]')
        request = call.call_args[0][0]
        body = json.loads(request.data.decode("utf-8"))
        self.assertNotIn("temperature", body)  # reasoning models reject it
        self.assertEqual(body["model"], "test-model")

    def test_infer_accepts_plain_string_content(self):
        payload = {"choices": [{"message": {"content": "[{\"id\":0}]"}}]}
        with mock.patch("urllib.request.urlopen", return_value=fake_response(payload)):
            self.assertEqual(self.provider.infer("prompt"), "[{\"id\":0}]")

    def test_missing_key_is_a_clear_error(self):
        provider = MistralProvider(api_key="", base_url="https://api.test", model="test-model")
        with self.assertRaises(ProviderError):
            provider.infer("prompt")

    def test_http_error_becomes_provider_error_with_body(self):
        error = urllib.error.HTTPError("https://api.test/v1/chat/completions", 400, "Bad Request",
                                       None, __import__("io").BytesIO(b'{"message":"bad model"}'))
        with mock.patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaises(ProviderError) as context:
                self.provider.infer("prompt")
        self.assertIn("400", str(context.exception))
        self.assertIn("bad model", str(context.exception))

    def test_run_direction_records_infer_failures(self):
        class Failing(MistralProvider):
            def infer(self, prompt):
                raise ProviderError("boom")

            def models(self):
                return [{"id": "x", "label": "x"}]

            def default_model(self):
                return "x"

        data = {"chapters": [{"id": "c", "clips": [
            {"id": "1", "text": "— Привіт! — сказав Олена."}]}]}
        plan, meta = run_direction(data, Failing(api_key="k", base_url="https://api.test"))
        self.assertEqual(meta["infer_errors"], 1)
        self.assertIn("boom", meta["infer_error"])
        self.assertEqual(meta["model_groups"], 0)  # rules fallback kept the plan valid


class ProviderRegistryTest(unittest.TestCase):
    def test_rules_provider_is_always_available(self):
        self.assertEqual(providers()[0].id, "rules")
        self.assertIsInstance(get_provider("rules"), RulesProvider)

    def test_unknown_provider_is_rejected(self):
        with self.assertRaises(ProviderError):
            get_provider("nonexistent")

    def test_providers_declare_purpose_and_models(self):
        description = RulesProvider().describe()
        self.assertTrue(description["purpose"])
        self.assertTrue(description["local"])
        self.assertEqual(description["models"], [])


if __name__ == "__main__":
    unittest.main()
