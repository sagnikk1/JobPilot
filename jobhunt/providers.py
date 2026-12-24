"""Provider-agnostic LLM clients.

One tiny interface, five backends. Screening and drafting each pick their own
provider from env vars, so you can point the cheap pass at Groq or Gemini and
keep Claude for the expensive drafting pass - or run the whole thing on a free
tier with no card on file.

    complete(system, user)            -> str   (every provider)
    complete_document(prompt, pdf)    -> str   (Anthropic + Gemini only)

Nothing here parses JSON or knows what a Job is. That lives in llm.py.
"""
from __future__ import annotations

import base64
import logging
import os
import random
import time
from typing import Any

import requests

from .log import get_logger, log_event

logger = get_logger("jobhunt.providers")

TIMEOUT = 120
RETRYABLE_HTTP = frozenset({429, 500, 502, 503, 504})


class LLMError(RuntimeError):
    """Anything that came back wrong from a provider."""


class UnsupportedDocument(LLMError):
    """Provider cannot read a PDF; caller should fall back to plain text."""


# ---------------------------------------------------------------------------


class Provider:
    name = "base"
    required_env: str | None = None

    def __init__(self) -> None:
        self.last_usage: dict[str, int] | None = None

    def preflight(self) -> None:
        """Fail before the first call, not on batch 1 of 40.

        Without this a missing key surfaces as a per-batch warning, every batch
        fails the same way, and the run ends with an empty digest that reads as
        "no good jobs today".
        """
        if self.required_env:
            self._env(self.required_env)

    def complete(self, model: str, system: str, user: str, max_tokens: int,
                 json_mode: bool = False) -> str:
        """`json_mode` asks the provider to guarantee valid JSON where it can.

        Most providers have a native switch for this. It is a request, not a
        promise — llm.parse_json still has to cope with whatever comes back.
        """
        raise NotImplementedError

    def complete_document(self, model: str, prompt: str, pdf: bytes,
                          max_tokens: int) -> str:
        raise UnsupportedDocument(
            f"{self.name} cannot read PDFs here - pass a .txt/.md resume instead"
        )

    @staticmethod
    def _env(key: str) -> str:
        # An empty value is a missing value. A blank line in .env otherwise
        # sails past the check and fails much later as an opaque 401.
        value = (os.environ.get(key) or "").strip()
        if not value:
            raise LLMError(f"{key} is not set (see .env.example)")
        return value

    def _post_with_retry(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
        max_retries: int = 2,
        base_backoff: float = 1.0,
    ) -> requests.Response:
        last_err: Exception | None = None
        for attempt in range(max_retries + 1):
            try:
                r = requests.post(
                    url,
                    params=params,
                    headers=headers,
                    json=json_body,
                    timeout=TIMEOUT,
                )
                if r.status_code == 200:
                    return r
                if r.status_code in RETRYABLE_HTTP and attempt < max_retries:
                    retry_after = r.headers.get("Retry-After")
                    delay = self._retry_delay(attempt, retry_after, base_backoff)
                    log_event(
                        logger,
                        logging.WARNING,
                        "retrying provider HTTP error",
                        provider=self.name,
                        status=r.status_code,
                        delay_s=round(delay, 2),
                    )
                    time.sleep(delay)
                    continue
                raise LLMError(f"{self.name} HTTP {r.status_code}: {r.text[:300]}")
            except (requests.Timeout, requests.ConnectionError) as e:
                last_err = e
                if attempt < max_retries:
                    delay = self._retry_delay(attempt, None, base_backoff)
                    log_event(
                        logger,
                        logging.WARNING,
                        "retrying provider network error",
                        provider=self.name,
                        error=type(e).__name__,
                        delay_s=round(delay, 2),
                    )
                    time.sleep(delay)
                    continue
                raise LLMError(f"{self.name} request failed: {type(e).__name__}: {e}") from e
        raise LLMError(f"{self.name} request failed: {last_err}")

    @staticmethod
    def _retry_delay(attempt: int, retry_after: str | None, base_backoff: float) -> float:
        if retry_after:
            try:
                return max(0.0, min(30.0, float(retry_after)))
            except ValueError:
                pass
        return min(20.0, base_backoff * (2 ** attempt) + random.uniform(0.0, 0.3))


class AnthropicProvider(Provider):
    """Claude via the official SDK."""

    name = "anthropic"
    required_env = "ANTHROPIC_API_KEY"

    def _client(self):
        try:
            from anthropic import Anthropic
        except ImportError:
            raise LLMError("pip install anthropic") from None
        return Anthropic(api_key=self._env("ANTHROPIC_API_KEY"))

    @staticmethod
    def _text(msg) -> str:
        return "".join(b.text for b in msg.content if getattr(b, "type", None) == "text")

    def _record_usage(self, msg) -> None:
        usage = getattr(msg, "usage", None)
        if usage is not None:
            pt = int(getattr(usage, "input_tokens", 0) or 0)
            ct = int(getattr(usage, "output_tokens", 0) or 0)
            self.last_usage = {
                "prompt_tokens": pt,
                "completion_tokens": ct,
                "total_tokens": pt + ct,
            }

    def complete(self, model: str, system: str, user: str, max_tokens: int,
                 json_mode: bool = False) -> str:
        self.last_usage = None
        msg = self._client().messages.create(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        self._record_usage(msg)
        return self._text(msg)

    def complete_document(self, model: str, prompt: str, pdf: bytes,
                          max_tokens: int) -> str:
        self.last_usage = None
        msg = self._client().messages.create(
            model=model,
            max_tokens=max_tokens,
            messages=[{"role": "user", "content": [
                {"type": "document", "source": {
                    "type": "base64",
                    "media_type": "application/pdf",
                    "data": base64.b64encode(pdf).decode(),
                }},
                {"type": "text", "text": prompt},
            ]}],
        )
        self._record_usage(msg)
        return self._text(msg)


class GeminiProvider(Provider):
    """Google AI Studio REST API. Generous free tier, no card needed."""

    name = "gemini"
    required_env = "GEMINI_API_KEY"
    BASE = "https://generativelanguage.googleapis.com/v1beta/models"

    def _post(self, model: str, body: dict) -> str:
        self.last_usage = None
        r = self._post_with_retry(
            f"{self.BASE}/{model}:generateContent",
            params={"key": self._env("GEMINI_API_KEY")},
            json_body=body,
        )
        payload = r.json()
        um = payload.get("usageMetadata") or {}
        if um:
            pt = int(um.get("promptTokenCount", 0) or 0)
            ct = int(um.get("candidatesTokenCount", 0) or 0)
            tt = int(um.get("totalTokenCount", pt + ct) or (pt + ct))
            self.last_usage = {
                "prompt_tokens": pt,
                "completion_tokens": ct,
                "total_tokens": tt,
            }
        try:
            candidate = payload["candidates"][0]
        except (KeyError, IndexError, ValueError) as e:
            raise LLMError(f"gemini returned no candidates: {r.text[:300]}") from e

        reason = candidate.get("finishReason")
        parts = (candidate.get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if "text" in p)
        if reason == "MAX_TOKENS" or (not text and reason not in (None, "STOP")):
            raise LLMError(
                f"gemini stopped early (finishReason={reason}) with "
                f"{len(text)} chars of output — raise max_tokens for this stage"
            )
        if not text:
            raise LLMError(f"gemini returned no text: {r.text[:300]}")
        return text

    def complete(self, model: str, system: str, user: str, max_tokens: int,
                 json_mode: bool = False) -> str:
        gen: dict[str, Any] = {"maxOutputTokens": max_tokens, "temperature": 0.2}
        if json_mode:
            gen["responseMimeType"] = "application/json"
        body: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": gen,
        }
        if system:
            body["system_instruction"] = {"parts": [{"text": system}]}
        return self._post(model, body)

    def complete_document(self, model: str, prompt: str, pdf: bytes,
                          max_tokens: int) -> str:
        return self._post(model, {
            "contents": [{"role": "user", "parts": [
                {"inline_data": {"mime_type": "application/pdf",
                                 "data": base64.b64encode(pdf).decode()}},
                {"text": prompt},
            ]}],
            "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0.2},
        })


class OpenAICompatProvider(Provider):
    """Anything speaking /chat/completions - Groq, Together, OpenRouter, vLLM."""

    name = "openai-compatible"
    required_env = "GROQ_API_KEY"
    default_base = "https://api.groq.com/openai/v1"
    key_env = "GROQ_API_KEY"

    def complete(self, model: str, system: str, user: str, max_tokens: int,
                 json_mode: bool = False) -> str:
        self.last_usage = None
        base = os.getenv("LLM_BASE_URL", self.default_base).rstrip("/")
        messages = ([{"role": "system", "content": system}] if system else []) + \
                   [{"role": "user", "content": user}]
        payload: dict[str, Any] = {"model": model, "messages": messages,
                                   "max_tokens": max_tokens, "temperature": 0.2}
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        r = self._post_with_retry(
            f"{base}/chat/completions",
            headers={"Authorization": f"Bearer {self._env(self.key_env)}"},
            json_body=payload,
        )
        data = r.json()
        usage = data.get("usage") or {}
        if usage:
            pt = int(usage.get("prompt_tokens", 0) or 0)
            ct = int(usage.get("completion_tokens", 0) or 0)
            self.last_usage = {
                "prompt_tokens": pt,
                "completion_tokens": ct,
                "total_tokens": int(usage.get("total_tokens", pt + ct) or (pt + ct)),
            }
        try:
            return data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, ValueError) as e:
            raise LLMError(f"{self.name} malformed reply: {r.text[:300]}") from e


class GroqProvider(OpenAICompatProvider):
    name = "groq"


class OllamaProvider(Provider):
    """Fully local. No key, no cost, no rate limit - just a slower model."""

    name = "ollama"

    def complete(self, model: str, system: str, user: str, max_tokens: int,
                 json_mode: bool = False) -> str:
        self.last_usage = None
        base = os.getenv("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
        messages = ([{"role": "system", "content": system}] if system else []) + \
                   [{"role": "user", "content": user}]
        payload: dict[str, Any] = {
            "model": model, "messages": messages, "stream": False,
            "options": {"temperature": 0.2, "num_predict": max_tokens},
        }
        if json_mode:
            payload["format"] = "json"
        try:
            r = requests.post(
                f"{base}/api/chat", json=payload, timeout=TIMEOUT,
            )
        except requests.RequestException as e:
            raise LLMError(
                f"ollama unreachable at {base} - is `ollama serve` running?") from e
        if r.status_code != 200:
            raise LLMError(f"ollama HTTP {r.status_code}: {r.text[:300]}")
        data = r.json()
        if "prompt_eval_count" in data or "eval_count" in data:
            pt = int(data.get("prompt_eval_count", 0) or 0)
            ct = int(data.get("eval_count", 0) or 0)
            self.last_usage = {
                "prompt_tokens": pt,
                "completion_tokens": ct,
                "total_tokens": pt + ct,
            }
        try:
            return data["message"]["content"]
        except (KeyError, ValueError) as e:
            raise LLMError(f"ollama malformed reply: {r.text[:300]}") from e


PROVIDERS = {
    "anthropic": AnthropicProvider,
    "gemini": GeminiProvider,
    "groq": GroqProvider,
    "openai-compatible": OpenAICompatProvider,
    "ollama": OllamaProvider,
}

# What each provider gets if you do not name a model, so `--scorer llm` works
# after setting nothing but a key.
DEFAULT_MODELS = {
    "anthropic": {"screen": "claude-haiku-4-5-20251001", "draft": "claude-sonnet-5"},
    "gemini": {"screen": "gemini-2.0-flash", "draft": "gemini-2.0-flash"},
    "groq": {"screen": "llama-3.3-70b-versatile", "draft": "llama-3.3-70b-versatile"},
    "openai-compatible": {"screen": "gpt-4o-mini", "draft": "gpt-4o"},
    "ollama": {"screen": "llama3.1", "draft": "llama3.1"},
}


def get_provider(name: str) -> Provider:
    try:
        return PROVIDERS[name]()
    except KeyError:
        raise LLMError(
            f"unknown provider {name!r}; pick one of {', '.join(PROVIDERS)}"
        ) from None


def resolve(stage: str, check: bool = True) -> tuple[Provider, str]:
    """Which provider + model handles this stage ("screen" or "draft")?

    Precedence: stage-specific env var -> global env var -> built-in default.
    Raises LLMError if the provider's credentials are missing, so the caller
    can bail before spending anything.
    """
    name = (os.getenv(f"{stage.upper()}_PROVIDER")
            or os.getenv("LLM_PROVIDER")
            or "anthropic").strip().lower()
    provider = get_provider(name)
    model = (os.getenv(f"{stage.upper()}_MODEL") or "").strip() \
        or DEFAULT_MODELS.get(name, {}).get(stage)
    if not model:
        raise LLMError(f"set {stage.upper()}_MODEL for provider {name!r}")
    if check:
        provider.preflight()
    return provider, model
