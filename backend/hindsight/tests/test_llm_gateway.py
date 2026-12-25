"""Tests for LLM gateway: cache hit, schema repair retries, budget exhaustion, circuit breaker."""

from __future__ import annotations

import json
import pathlib

from pydantic import BaseModel

from hindsight.llm.adapters import FakeAdapter
from hindsight.llm.cache import ResponseCache
from hindsight.llm.gateway import CIRCUIT_OPEN, ModelGateway


class _MiniSchema(BaseModel):
    ok: bool


def test_cache_hit_and_jsonl_roundtrip(tmp_path: pathlib.Path) -> None:
    cache = ResponseCache(dir=tmp_path / "c1")
    adapter = FakeAdapter(outputs={"hello": {"ok": True}})
    mg = ModelGateway(adapter=adapter, cache=cache)
    r1 = mg.call("hello", model_id="fake-deterministic", as_of="2019-12-31")
    r2 = mg.call("hello", model_id="fake-deterministic", as_of="2019-12-31")
    assert r1.cache_hit is False
    assert r2.cache_hit is True
    assert mg.stats.total_calls == 1
    assert mg.stats.cache_hits == 1

    jsonl = tmp_path / "export.jsonl"
    assert cache.export_jsonl(jsonl) == 1
    cache2 = ResponseCache(dir=tmp_path / "c2")
    assert cache2.import_jsonl(jsonl) == 1

    # Different schemas must not collide on the same cache key
    k_a = mg._cache_key("fake", {}, "hello", provider="fake", schema={"type": "a"})
    k_b = mg._cache_key("fake", {}, "hello", provider="fake", schema={"type": "b"})
    k_p = mg._cache_key("fake", {}, "hello", provider="openai", schema={"type": "a"})
    assert len({k_a, k_b, k_p}) == 3


def test_structured_repair_and_budget_and_circuit_breaker() -> None:
    calls = {"n": 0}

    def _bad_then_good(prompt: str, params: dict[str, object]) -> str:
        calls["n"] += 1
        return "{not-valid-json" if calls["n"] == 1 else json.dumps({"ok": True})

    mg = ModelGateway(adapter=FakeAdapter(outputs={"check": _bad_then_good}), budget_tokens=60)
    res = mg.structured(
        "check",
        model_id="fake-deterministic",
        schema=_MiniSchema.model_json_schema(),
        pydantic_model=_MiniSchema,
    )
    assert res.error is None
    assert res.repair_attempts == 1

    # Budget now >= 60 tokens -> next call blocked gracefully
    exhausted = mg.call("another prompt", model_id="fake-deterministic")
    assert exhausted.error == "budget exhausted"

    # Circuit breaker opens after 3 failures
    class _FailingAdapter:
        def complete(self, *args: object, **kwargs: object) -> dict[str, object]:
            raise RuntimeError("503 upstream down")

    mg_fail = ModelGateway(adapter=_FailingAdapter(), circuit_threshold=3)
    for _ in range(3):
        mg_fail.call("x", model_id="fake")
    assert mg_fail.circuit == CIRCUIT_OPEN
    blocked = mg_fail.call("x", model_id="fake")
    assert blocked.error == "circuit breaker open"


def test_google_adapter_vertex_fallback_and_cutoff(monkeypatch: object) -> None:
    import httpx

    from hindsight.llm.adapters import GoogleAdapter, build_adapter
    from hindsight.settings import settings

    seen_urls: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        if "aiplatform.googleapis.com" in str(request.url):
            return httpx.Response(403, json={"error": {"code": 403, "message": "disabled"}})
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": '```json\n{"ok": true}\n```'}]}}],
                "usageMetadata": {
                    "promptTokenCount": 12,
                    "candidatesTokenCount": 6,
                    "thoughtsTokenCount": 4,
                    "totalTokenCount": 22,
                },
            },
        )

    transport = httpx.MockTransport(_handler)
    adapter = build_adapter("vertex", api_key="dummy-test-key")
    assert isinstance(adapter, GoogleAdapter)
    assert adapter.provider == "google"
    assert settings.cutoff_for_provider("google") == settings.cutoff_google

    from hindsight.llm import adapters as adapters_mod

    monkeypatch.setattr(  # type: ignore[attr-defined]
        adapters_mod,
        "build_http_client",
        lambda timeout=30.0, **kw: httpx.Client(transport=transport, timeout=timeout),
    )
    out = adapter.complete(
        "Return JSON",
        "gemini-3-flash-preview",
        {"system": "Test"},
        schema={"type": "object"},
    )
    assert out["text"] == '{"ok": true}'
    assert out["input_tokens"] == 12
    assert out["output_tokens"] == 10
    assert out["tokens"] == 22
    assert len(seen_urls) == 2
    assert "aiplatform.googleapis.com" in seen_urls[0]
    assert "generativelanguage.googleapis.com" in seen_urls[1]
