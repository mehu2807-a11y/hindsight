"""Provider adapters: Anthropic, OpenAI, and deterministic Fake/Replay adapters.

Implements exponential backoff on 429 and 5xx errors, temperature 0,
and token/cost accounting.
"""

from __future__ import annotations

import datetime as dt
import email.utils
import json
import random
import re
import threading
from collections.abc import Callable
from typing import Any, TypeVar

import httpx
from tenacity import RetryCallState, Retrying, retry_if_exception, stop_after_attempt
from tenacity.wait import wait_base

from hindsight.core.http import build_http_client
from hindsight.llm.cost import estimate_cost_usd

_T = TypeVar("_T")


def _is_retryable_llm_error(exc: BaseException) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in (429, 500, 502, 503, 504, 529)
    return isinstance(exc, (httpx.TimeoutException, httpx.TransportError))


def parse_retry_after_seconds(headers: Any, max_wait: float = 65.0) -> float | None:
    """Parse HTTP Retry-After header (delta-seconds or HTTP-date), clamped to [0, max_wait]."""
    if headers is None:
        return None
    raw = headers.get("retry-after")
    if raw is None and hasattr(headers, "items"):
        for k, v in headers.items():
            if str(k).lower() == "retry-after":
                raw = v
                break
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        secs = float(text)
        return max(0.0, min(max_wait, secs))
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(text)
        if when.tzinfo is None:
            when = when.replace(tzinfo=dt.timezone.utc)
        now = dt.datetime.now(dt.timezone.utc)
        return max(0.0, min(max_wait, (when - now).total_seconds()))
    except (TypeError, ValueError):
        return None


class RetryWaitWithJitterAndRetryAfter(wait_base):
    """Exponential backoff with equal jitter, honoring HTTP Retry-After when present."""

    def __init__(
        self,
        multiplier: float = 2.0,
        min_wait: float = 1.0,
        max_wait: float = 65.0,
        rng_fn: Callable[[], float] | None = None,
    ) -> None:
        self.multiplier = multiplier
        self.min_wait = min_wait
        self.max_wait = max_wait
        self._rng = rng_fn or random.random

    def __call__(self, retry_state: RetryCallState) -> float:
        attempt = max(1, int(retry_state.attempt_number or 1))
        exc = retry_state.outcome.exception() if retry_state.outcome is not None else None
        if isinstance(exc, httpx.HTTPStatusError):
            ra = parse_retry_after_seconds(exc.response.headers, max_wait=self.max_wait)
            if ra is not None:
                return min(self.max_wait, ra + 0.5 * self._rng())
        exp_delay = min(self.max_wait, self.multiplier * (2 ** (attempt - 1)))
        jittered = max(self.min_wait * 0.5, exp_delay * (0.5 + 0.5 * self._rng()))
        return min(self.max_wait, jittered)


def call_with_retry(
    fn: Callable[[], _T],
    *,
    max_attempts: int = 6,
    multiplier: float = 2.0,
    min_wait: float = 1.0,
    max_wait: float = 65.0,
    sleep_fn: Callable[[float], None] | None = None,
    rng_fn: Callable[[], float] | None = None,
) -> _T:
    """Execute an LLM HTTP call with exponential backoff, jitter, and Retry-After support."""
    kwargs: dict[str, Any] = {
        "retry": retry_if_exception(_is_retryable_llm_error),
        "wait": RetryWaitWithJitterAndRetryAfter(
            multiplier=multiplier,
            min_wait=min_wait,
            max_wait=max_wait,
            rng_fn=rng_fn,
        ),
        "stop": stop_after_attempt(max_attempts),
        "reraise": True,
    }
    if sleep_fn is not None:
        kwargs["sleep"] = sleep_fn
    for attempt in Retrying(**kwargs):
        with attempt:
            return fn()
    raise RuntimeError("unreachable retry exit")


class BaseAdapter:
    provider: str = "base"
    stated_training_cutoff: str = "2025-03-31"

    def complete(
        self,
        prompt: str,
        model_id: str,
        parameters: dict[str, Any],
        schema: dict[str, Any] | None = None,
        timeout_s: float = 30.0,
    ) -> dict[str, Any]:
        raise NotImplementedError


class AnthropicAdapter(BaseAdapter):
    provider = "anthropic"
    stated_training_cutoff = "2025-03-31"

    def __init__(
        self,
        api_key: str,
        max_concurrency: int = 4,
        max_attempts: int = 6,
        sleep_fn: Callable[[float], None] | None = None,
    ):
        self.api_key = api_key
        self._sem = threading.BoundedSemaphore(max(1, max_concurrency))
        self.max_attempts = max_attempts
        self._sleep_fn = sleep_fn

    def _post(self, body: dict[str, Any], timeout_s: float) -> dict[str, Any]:
        def _do_post() -> dict[str, Any]:
            with self._sem, build_http_client(timeout=timeout_s) as client:
                r = client.post(
                    "https://api.anthropic.com/v1/messages",
                    headers={
                        "x-api-key": self.api_key,
                        "anthropic-version": "2023-06-01",
                        "content-type": "application/json",
                    },
                    json=body,
                )
                r.raise_for_status()
                data: dict[str, Any] = r.json()
                return data

        return call_with_retry(_do_post, max_attempts=self.max_attempts, sleep_fn=self._sleep_fn)

    def complete(
        self,
        prompt: str,
        model_id: str,
        parameters: dict[str, Any],
        schema: dict[str, Any] | None = None,
        timeout_s: float = 30.0,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": model_id,
            "max_tokens": parameters.get("max_tokens", 1500),
            "temperature": parameters.get("temperature", 0.0),
            "system": parameters.get("system", "You are a careful pharmacovigilance analyst."),
            "messages": [{"role": "user", "content": prompt}],
        }
        if schema:
            body["tools"] = [
                {
                    "name": "structured_output",
                    "description": "Emit structured output matching the JSON schema.",
                    "input_schema": schema,
                }
            ]
            body["tool_choice"] = {"type": "tool", "name": "structured_output"}
        data = self._post(body, timeout_s=timeout_s)
        content = ""
        for block in data.get("content", []):
            if block.get("type") == "text":
                content += block.get("text", "")
            elif block.get("type") == "tool_use":
                content = json.dumps(block.get("input", {}))
        usage = data.get("usage", {})
        in_tok = int(usage.get("input_tokens", 0))
        out_tok = int(usage.get("output_tokens", 0))
        total_tok = in_tok + out_tok
        cost = estimate_cost_usd(total_tok, model_id, input_tokens=in_tok, output_tokens=out_tok)
        served_model = (
            str(data.get("model") or data.get("modelVersion") or "")
            .removeprefix("models/")
            .strip()
        )
        return {
            "text": content,
            "tokens": total_tok,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "cost_usd": cost,
            "served_model": served_model,
            "raw": data,
        }


class OpenAIAdapter(BaseAdapter):
    provider = "openai"
    stated_training_cutoff = "2023-10-31"

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.openai.com/v1",
        max_concurrency: int = 4,
        max_attempts: int = 6,
        sleep_fn: Callable[[float], None] | None = None,
    ):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self._sem = threading.BoundedSemaphore(max(1, max_concurrency))
        self.max_attempts = max_attempts
        self._sleep_fn = sleep_fn

    def _post(self, body: dict[str, Any], timeout_s: float) -> dict[str, Any]:
        def _do_post() -> dict[str, Any]:
            with self._sem, build_http_client(timeout=timeout_s) as client:
                r = client.post(
                    f"{self.base_url}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "content-type": "application/json",
                    },
                    json=body,
                )
                r.raise_for_status()
                data: dict[str, Any] = r.json()
                return data

        return call_with_retry(_do_post, max_attempts=self.max_attempts, sleep_fn=self._sleep_fn)

    def complete(
        self,
        prompt: str,
        model_id: str,
        parameters: dict[str, Any],
        schema: dict[str, Any] | None = None,
        timeout_s: float = 30.0,
    ) -> dict[str, Any]:
        messages = [
            {
                "role": "system",
                "content": parameters.get("system", "You are a careful pharmacovigilance analyst."),
            },
            {"role": "user", "content": prompt},
        ]
        body: dict[str, Any] = {
            "model": model_id,
            "messages": messages,
            "temperature": parameters.get("temperature", 0.0),
            "max_tokens": parameters.get("max_tokens", 1500),
        }
        if schema:
            body["response_format"] = {"type": "json_object"}
            messages.insert(
                1,
                {
                    "role": "system",
                    "content": (
                        "Return valid JSON only matching this JSON schema: "
                        f"{json.dumps(schema)}"
                    ),
                },
            )
        data = self._post(body, timeout_s=timeout_s)
        content = data.get("choices", [{}])[0].get("message", {}).get("content", "")
        usage = data.get("usage", {})
        in_tok = int(usage.get("prompt_tokens", 0))
        out_tok = int(usage.get("completion_tokens", 0))
        total_tok = int(usage.get("total_tokens", in_tok + out_tok))
        cost = estimate_cost_usd(total_tok, model_id, input_tokens=in_tok, output_tokens=out_tok)
        served_model = (
            str(data.get("model") or data.get("modelVersion") or "")
            .removeprefix("models/")
            .strip()
        )
        return {
            "text": content,
            "tokens": total_tok,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "cost_usd": cost,
            "served_model": served_model,
            "raw": data,
        }


_FENCE_RE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL | re.IGNORECASE)


MODEL_DOCUMENTED_CUTOFFS: dict[str, str] = {
    "gemini-3.1-flash-lite": "2025-01-31",
    "gemini-3.1-flash-lite-preview": "2025-01-31",
    "gemini-3-flash-preview": "2025-01-31",
    "gemini-3.5-flash": "2025-01-31",
    "gemini-3.5-flash-lite": "2026-03-31",
    "gemini-3.8-flash": "2026-03-31",
    "gemini-4-hydrogen": "2026-03-31",
    "gemini-4-argon": "2026-03-31",
    "gemini-4-carbon": "2026-03-31",
    "gemini-4-neon": "2026-03-31",
    "gemini-2.5-flash": "2025-01-31",
    "claude-sonnet-4-20250514": "2025-03-31",
    "gpt-4o": "2023-10-31",
}


def documented_cutoff_for_model(model_id: str, fallback: str = "2025-01-31") -> str:
    clean = model_id.removeprefix("models/").strip()
    return MODEL_DOCUMENTED_CUTOFFS.get(clean, fallback)


def _strip_json_fences(text: str) -> str:
    m = _FENCE_RE.match(text.strip())
    return m.group(1).strip() if m else text.strip()


class GoogleAdapter(BaseAdapter):
    """Google Gemini Developer API (AI Studio) and Vertex AI publisher adapter."""

    provider = "google"
    stated_training_cutoff = "2025-01-31"

    def __init__(
        self,
        api_key: str,
        mode: str = "aistudio",
        max_concurrency: int = 4,
        max_attempts: int = 6,
        sleep_fn: Callable[[float], None] | None = None,
    ):
        self.api_key = api_key
        self.mode = mode.strip().lower() or "aistudio"
        self._sem = threading.BoundedSemaphore(max(1, max_concurrency))
        self._client_lock = threading.Lock()
        self._client: httpx.Client | None = None
        self.max_attempts = max_attempts
        self._sleep_fn = sleep_fn

    def _get_client(self, timeout_s: float) -> httpx.Client:
        with self._client_lock:
            if self._client is None or self._client.is_closed:
                self._client = build_http_client(timeout=timeout_s)
            return self._client

    def _post(self, model_id: str, body: dict[str, Any], timeout_s: float) -> dict[str, Any]:
        clean_model = model_id.removeprefix("models/")
        if self.mode == "vertex":
            endpoints = [
                f"https://aiplatform.googleapis.com/v1/publishers/google/models/{clean_model}:generateContent",
                f"https://generativelanguage.googleapis.com/v1beta/models/{clean_model}:generateContent",
            ]
        else:
            endpoints = [
                f"https://generativelanguage.googleapis.com/v1beta/models/{clean_model}:generateContent",
                f"https://aiplatform.googleapis.com/v1/publishers/google/models/{clean_model}:generateContent",
            ]
        client = self._get_client(timeout_s)

        def _do_post() -> dict[str, Any]:
            last_resp: httpx.Response | None = None
            with self._sem:
                for idx, url in enumerate(endpoints):
                    r = client.post(
                        url,
                        headers={
                            "x-goog-api-key": self.api_key,
                            "content-type": "application/json",
                        },
                        json=body,
                        timeout=timeout_s,
                    )
                    last_resp = r
                    if r.status_code in (403, 404) and idx + 1 < len(endpoints):
                        continue
                    r.raise_for_status()
                    data: dict[str, Any] = r.json()
                    return data
            assert last_resp is not None
            last_resp.raise_for_status()
            return {}

        return call_with_retry(_do_post, max_attempts=self.max_attempts, sleep_fn=self._sleep_fn)

    def complete(
        self,
        prompt: str,
        model_id: str,
        parameters: dict[str, Any],
        schema: dict[str, Any] | None = None,
        timeout_s: float = 30.0,
    ) -> dict[str, Any]:
        sys_txt = str(
            parameters.get("system", "You are a careful pharmacovigilance analyst.")
        )
        if schema:
            sys_txt += (
                "\nReturn valid JSON only matching schema: "
                f"{json.dumps(schema, separators=(',', ':'))}"
            )
        low_mid = model_id.lower()
        max_out = max(int(parameters.get("max_tokens", 1024)), 1024)
        gen_cfg: dict[str, Any] = {
            "temperature": parameters.get("temperature", 0.0),
            "maxOutputTokens": max_out,
        }
        thinking_override = parameters.get("thinkingConfig") or parameters.get("thinking_config")
        if isinstance(thinking_override, dict):
            gen_cfg["thinkingConfig"] = dict(thinking_override)
        elif "gemini-4" in low_mid:
            gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}
        elif "gemini-3" in low_mid and "lite" not in low_mid:
            gen_cfg["thinkingConfig"] = {"thinkingLevel": "LOW"}
        elif "gemini-2.5" in low_mid and "lite" not in low_mid and "pro" not in low_mid:
            gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}
        elif "gemini-2.5-pro" in low_mid:
            gen_cfg["thinkingConfig"] = {"thinkingBudget": 128}
        if schema and not low_mid.startswith("gemma"):
            gen_cfg["responseMimeType"] = "application/json"

        body: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": gen_cfg,
        }
        if not low_mid.startswith("gemma"):
            body["systemInstruction"] = {"parts": [{"text": sys_txt}]}
        else:
            body["contents"] = [
                {"role": "user", "parts": [{"text": f"{sys_txt}\n\n{prompt}"}]}
            ]

        data = self._post(model_id, body, timeout_s=max(timeout_s, 30.0))
        parts = (
            (data.get("candidates") or [{}])[0]
            .get("content", {})
            .get("parts", [])
        )
        raw_text = "".join(str(pt.get("text", "")) for pt in parts if isinstance(pt, dict))
        content = _strip_json_fences(raw_text) if schema else raw_text
        usage = data.get("usageMetadata", {})
        in_tok = int(usage.get("promptTokenCount", 0))
        cand_tok = int(usage.get("candidatesTokenCount", 0))
        thought_tok = int(usage.get("thoughtsTokenCount", 0))
        out_tok = cand_tok + thought_tok
        total_tok = int(usage.get("totalTokenCount", in_tok + out_tok))
        cost = estimate_cost_usd(total_tok, model_id, input_tokens=in_tok, output_tokens=out_tok)
        served_model = str(data.get("modelVersion") or "").removeprefix("models/").strip()
        return {
            "text": content,
            "tokens": total_tok,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "cost_usd": cost,
            "served_model": served_model,
            "raw": data,
        }


class FakeAdapter(BaseAdapter):
    """Deterministic canned adapter for tests and zero-key replay mode."""

    provider = "fake"
    stated_training_cutoff = "2025-03-31"

    def __init__(
        self,
        outputs: dict[str, Any] | None = None,
        model_id: str = "fake-deterministic",
        served_model: str | None = None,
    ):
        self.outputs = outputs or {}
        self.model_id = model_id
        self.served_model = served_model
        self.calls: list[dict[str, Any]] = []

    def complete(
        self,
        prompt: str,
        model_id: str,
        parameters: dict[str, Any],
        schema: dict[str, Any] | None = None,
        timeout_s: float = 30.0,
    ) -> dict[str, Any]:
        self.calls.append({"prompt": prompt[:200], "model_id": model_id, "parameters": parameters})
        system_txt = str(parameters.get("system", ""))
        first_line = system_txt.splitlines()[0].lower() if system_txt else ""
        # 1. Match explicit agent title on first line of system prompt first
        # 2. Fall back to prompt substring match
        matched_val: Any = None
        for k, v in self.outputs.items():
            if k.lower() in first_line:
                matched_val = v
                break
        if matched_val is None:
            low_prompt = prompt.lower()
            for k, v in self.outputs.items():
                if k.lower() in low_prompt:
                    matched_val = v
                    break
        if matched_val is not None:
            resolved = matched_val(prompt, parameters) if callable(matched_val) else matched_val
            txt = resolved if isinstance(resolved, str) else json.dumps(resolved)
            return {
                "text": txt,
                "tokens": 50,
                "input_tokens": 30,
                "output_tokens": 20,
                "cost_usd": 0.0,
                "served_model": (
                    self.served_model if self.served_model is not None else "fake-deterministic"
                ),
                "raw": {},
            }
        return {
            "text": json.dumps({}),
            "tokens": 50,
            "input_tokens": 30,
            "output_tokens": 20,
            "cost_usd": 0.0,
            "served_model": (
                self.served_model if self.served_model is not None else "fake-deterministic"
            ),
            "raw": {},
        }


def build_adapter(provider: str, api_key: str = "", **kwargs: Any) -> BaseAdapter:
    p = provider.strip().lower()
    if p == "anthropic":
        return AnthropicAdapter(api_key=api_key)
    if p == "openai":
        return OpenAIAdapter(api_key=api_key)
    if p in ("google", "gemini", "vertex"):
        mode = str(kwargs.get("google_api_mode") or ("vertex" if p == "vertex" else "aistudio"))
        return GoogleAdapter(api_key=api_key, mode=mode)
    if p in ("fake", "replay"):
        return FakeAdapter()
    raise ValueError(f"Unsupported MODEL_PROVIDER: {provider!r}")


__all__ = [
    "BaseAdapter",
    "AnthropicAdapter",
    "OpenAIAdapter",
    "GoogleAdapter",
    "FakeAdapter",
    "MODEL_DOCUMENTED_CUTOFFS",
    "documented_cutoff_for_model",
    "build_adapter",
]
