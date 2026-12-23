"""Pluggable book-direction providers: local rules, on-device RKLLM and cloud LLMs.

Every provider implements the same `infer(prompt) -> str` contract that
`src.books.book_direction.plan_book` already uses, so results are directly
comparable. Providers declare their `purpose` (role) and available `models`
so the coordinator and the Studio UI can offer a real choice.

Configuration (environment, never committed):
    TTS_MISTRAL_API_KEY   Mistral API key (required for the mistral provider)
    TTS_MISTRAL_BASE_URL  default https://api.mistral.ai
    TTS_MISTRAL_MODEL     default model when the caller does not choose one

CLI:
    python src/books/cloud_direction.py --list-providers
    python src/books/cloud_direction.py --provider mistral --list-models
    python src/books/cloud_direction.py --input book.json --output plan.json \
        --provider mistral --model mistral-5-0-flash
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repository root

from src.books.book_direction import plan_book  # noqa: E402

DEFAULT_BASE_URL = "https://api.mistral.ai"
DEFAULT_MODEL_PREFERENCE = (
    "mistral-5-0-flash", "mistral-small-latest", "ministral-8b-latest",
    "mistral-5-0-nano", "ministral-3b-latest",
)


class ProviderError(RuntimeError):
    """A provider could not complete an inference request."""


class Provider:
    """Base class: identity, purpose (role) and model catalogue."""

    id = "base"
    label = "Base provider"
    purpose = ""
    local = True

    def models(self):
        return []

    def default_model(self):
        models = self.models()
        return models[0]["id"] if models else None

    def infer(self, prompt):  # pragma: no cover - overridden
        raise ProviderError(f"{self.id} does not implement infer()")

    def describe(self):
        return {"id": self.id, "label": self.label, "purpose": self.purpose,
                "local": self.local, "models": self.models()}


class RulesProvider(Provider):
    """Deterministic Ukrainian dialogue rules; the no-model baseline."""

    id = "rules"
    label = "Ukrainian speech rules"
    purpose = "Deterministic baseline: attribution verbs, name cues and turn taking. Free, offline, instant."
    local = True

    def infer(self, prompt):
        raise ProviderError("rules provider has no model; plan_book runs with infer=None")


class RKLLMProvider(Provider):
    """On-device RK3588 NPU model through the RKLLM runtime (CM5 worker)."""

    id = "rkllm"
    label = "RKLLM (on-device NPU)"
    purpose = "Local Qwen2.5 1.5B on the RK3588 NPU. Offline, private, slow on large books."
    local = True

    def __init__(self, model_dir):
        self.model_dir = Path(model_dir)
        self._sdk = None
        self._model = None

    def models(self):
        path = self.model_dir / "qwen2.5-1.5b.rkllm"
        return [{"id": "qwen2.5-1.5b-rkllm", "label": "Qwen2.5 1.5B Instruct (RK3588 NPU)"}] if path.is_file() else []

    def _load(self):
        if self._model is not None:
            return
        os.chdir(self.model_dir)
        sys.path.insert(0, str(self.model_dir))
        import flask_server as sdk  # RKLLM runtime module shipped with the model
        self._sdk = sdk
        self._model = sdk.RKLLM(str(self.model_dir / "qwen2.5-1.5b.rkllm"), platform="rk3588")

    def infer(self, prompt):
        self._load()
        self._sdk.global_text = []
        self._sdk.global_state = -1
        self._model.run("user", False, prompt)
        return "".join(self._sdk.global_text)

    def close(self):
        if self._model is not None:
            self._model.release()
            self._model = None


class MistralProvider(Provider):
    """Cloud Mistral API (La Plateforme). Models are listed from /v1/models."""

    id = "mistral"
    label = "Mistral API (cloud)"
    purpose = "Cloud LLM direction: best speaker/emotion quality, needs internet and an API key."
    local = False

    def __init__(self, api_key=None, base_url=None, model=None, timeout=120, temperature=None):
        self.api_key = api_key or os.environ.get("TTS_MISTRAL_API_KEY", "")
        self.base_url = (base_url or os.environ.get("TTS_MISTRAL_BASE_URL")
                         or DEFAULT_BASE_URL).rstrip("/")
        self.model = model or os.environ.get("TTS_MISTRAL_MODEL") or None
        self.timeout = timeout
        # Reasoning models (e.g. mistral-5-0-flash) reject an explicit temperature;
        # omit it unless the caller overrides via TTS_MISTRAL_TEMPERATURE.
        raw = temperature if temperature is not None else os.environ.get("TTS_MISTRAL_TEMPERATURE")
        self.temperature = float(raw) if raw not in (None, "") else None
        self._models = None

    def _request(self, method, path, payload=None):
        if not self.api_key:
            raise ProviderError("TTS_MISTRAL_API_KEY is not configured")
        url = self.base_url + path
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        })
        for attempt in range(3):
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    return json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as error:
                body = error.read().decode("utf-8", "replace")[:300]
                if error.code in (429, 500, 502, 503) and attempt < 2:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise ProviderError(f"Mistral API {error.code}: {body}") from error
            except urllib.error.URLError as error:
                if attempt < 2:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise ProviderError(f"Mistral API unreachable: {error.reason}") from error
        raise ProviderError("Mistral API request failed")

    def models(self):
        if self._models is None:
            try:
                data = self._request("GET", "/v1/models")
                rows = data.get("data", [])
                chat = [m for m in rows if "chat" in json.dumps(m.get("capabilities", {})).lower()
                        or "completion_chat" in json.dumps(m.get("capabilities", {}))]
                if not chat:
                    chat = rows
                self._models = [{"id": m["id"], "label": m["id"]} for m in chat
                                if not any(k in m["id"] for k in ("embed", "moderation", "ocr", "fim"))]
                self._models.sort(key=lambda m: m["id"])
            except ProviderError:
                self._models = []
        return self._models

    def default_model(self):
        if self.model:
            return self.model
        available = {m["id"] for m in self.models()}
        for candidate in DEFAULT_MODEL_PREFERENCE:
            if candidate in available:
                return candidate
        models = self.models()
        return models[0]["id"] if models else None

    def infer(self, prompt):
        model = self.model or self.default_model()
        if not model:
            raise ProviderError("No Mistral chat model available")
        payload = {
            "model": model,
            "max_tokens": 8192,
            "messages": [
                {"role": "system", "content": (
                    "You analyze Ukrainian literary dialogue. Return ONLY compact JSON. "
                    "Never repeat or alter the story text.")},
                {"role": "user", "content": prompt},
            ],
        }
        if self.temperature is not None:
            payload["temperature"] = self.temperature
        data = self._request("POST", "/v1/chat/completions", payload)
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as error:
            raise ProviderError(f"Unexpected Mistral response: {json.dumps(data)[:300]}") from error
        # Reasoning models return content as a list of parts (thinking + text).
        if isinstance(content, list):
            content = "".join(part.get("text", "") for part in content
                              if isinstance(part, dict) and part.get("type") == "text")
        if not isinstance(content, str) or not content.strip():
            raise ProviderError(f"Empty Mistral content: {json.dumps(data)[:300]}")
        return content


def providers(rkllm_dir=None):
    """All configured providers, in display order."""
    result = [RulesProvider()]
    if rkllm_dir and (Path(rkllm_dir) / "qwen2.5-1.5b.rkllm").is_file():
        result.append(RKLLMProvider(rkllm_dir))
    if os.environ.get("TTS_MISTRAL_API_KEY"):
        result.append(MistralProvider())
    return result


def get_provider(provider_id, rkllm_dir=None, model=None):
    for provider in providers(rkllm_dir):
        if provider.id == provider_id:
            if model and hasattr(provider, "model"):
                provider.model = model
            return provider
    raise ProviderError(f"Unknown or unconfigured provider: {provider_id}")


def run_direction(data, provider, model=None):
    """Run plan_book with the chosen provider; returns (plan, metadata).

    plan_book falls back to rules when a model call fails; the metadata records
    how many infer calls failed so callers can tell a real model run apart from
    a silent fallback.
    """
    started = time.monotonic()
    calls = {"count": 0, "errors": 0, "first_error": None}
    if isinstance(provider, RulesProvider):
        plan = plan_book(data, None)
    else:
        if model and hasattr(provider, "model"):
            provider.model = model

        def infer(prompt):
            calls["count"] += 1
            try:
                return provider.infer(prompt)
            except Exception as error:  # plan_book also swallows these; record them
                calls["errors"] += 1
                if calls["first_error"] is None:
                    calls["first_error"] = str(error)[:300]
                raise

        plan = plan_book(data, infer)
    meta = {
        "provider": provider.id,
        "provider_label": provider.label,
        "model": getattr(provider, "model", None) or (provider.default_model() if not isinstance(provider, RulesProvider) else None),
        "purpose": provider.purpose,
        "wall_seconds": round(time.monotonic() - started, 3),
        "dialogue_groups": plan.get("dialogue_groups", 0),
        "model_groups": plan.get("model_groups", 0),
        "attribution_stats": plan.get("attribution_stats", {}),
        "analyzer": plan.get("analyzer", ""),
        "infer_calls": calls["count"],
        "infer_errors": calls["errors"],
        "infer_error": calls["first_error"],
    }
    return plan, meta


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--provider", default="rules")
    parser.add_argument("--model")
    parser.add_argument("--rkllm", type=Path, help="RKLLM model directory (CM5)")
    parser.add_argument("--list-providers", action="store_true")
    parser.add_argument("--list-models", action="store_true")
    args = parser.parse_args()

    if args.list_providers:
        for provider in providers(args.rkllm):
            print(json.dumps(provider.describe(), ensure_ascii=False))
        return
    provider = get_provider(args.provider, args.rkllm, args.model)
    if args.list_models:
        for row in provider.models():
            print(json.dumps(row, ensure_ascii=False))
        return
    if not args.input or not args.output:
        parser.error("--input and --output are required unless listing")
    data = json.loads(args.input.read_text(encoding="utf-8"))
    plan, meta = run_direction(data, provider, args.model)
    plan["provider_meta"] = meta
    args.output.resolve().write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(meta, ensure_ascii=False))


if __name__ == "__main__":
    main()
