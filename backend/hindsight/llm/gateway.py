"""ModelGateway: provider-agnostic LLM layer with cache, budgets, circuit, and schema repair."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from hindsight.core.ids import evidence_id

CIRCUIT_OPEN = "open"
CIRCUIT_CLOSED = "closed"
CIRCUIT_HALF_OPEN = "half_open"

T = TypeVar("T", bound=BaseModel)


class ModelMismatchError(RuntimeError):
    """Raised when the provider serves a different modelVersion than configured."""


@dataclass
class ModelCall:
    model_id: str
    parameters: dict[str, Any]
    prompt: str
    as_of: str
    stated_training_cutoff: str = ""
    served_model: str = ""
    output: dict[str, Any] | None = None
    tokens: int = 0
    cost_usd: float = 0.0
    latency_s: float = 0.0
    cache_hit: bool = False
    repair_attempts: int = 0
    error: str | None = None
    evidence_id: str = ""


@dataclass
class GatewayStats:
    total_calls: int = 0
    total_tokens: int = 0
    total_cost_usd: float = 0.0
    cache_hits: int = 0
    errors: int = 0


class SharedRateLimiter:
    """Thread-safe pacing limiter (RPM) per provider, honoring shared Retry-After windows."""

    def __init__(self, max_rpm: float = 60.0) -> None:
        self.max_rpm = float(max_rpm)
        self._min_interval_s = (60.0 / self.max_rpm) if self.max_rpm > 0 else 0.0
        self._lock = threading.Lock()
        self._next_allowed = 0.0

    def record_retry_after(self, seconds: float) -> None:
        """Push back the shared provider gate when any worker receives HTTP 429 Retry-After."""
        if seconds <= 0.0:
            return
        with self._lock:
            target = time.monotonic() + float(seconds)
            if target > self._next_allowed:
                self._next_allowed = target

    def acquire(self) -> float:
        """Reserve the next request slot and sleep outside the lock if needed. Returns wait_s."""
        with self._lock:
            now = time.monotonic()
            scheduled = max(now, self._next_allowed)
            if self._min_interval_s > 0.0:
                self._next_allowed = scheduled + self._min_interval_s
            else:
                self._next_allowed = scheduled
            wait_s = scheduled - now
        if wait_s > 0.0:
            time.sleep(wait_s)
        return wait_s


class ModelGateway:
    def __init__(
        self,
        adapter: Any,
        cache: Any = None,
        budget_tokens: int = 28_000_000,
        budget_cost_usd: float = 16.0,
        circuit_threshold: int = 3,
        circuit_cooldown_s: float = 30.0,
        enforce_model_match: bool = True,
        rate_limiter: SharedRateLimiter | None = None,
        rate_limiters_by_provider: dict[str, SharedRateLimiter] | None = None,
    ):
        self.adapter = adapter
        self.cache = cache
        self.budget_tokens = budget_tokens
        self.budget_cost_usd = budget_cost_usd
        self.circuit_threshold = circuit_threshold
        self.circuit_cooldown_s = circuit_cooldown_s
        self.enforce_model_match = enforce_model_match
        self.rate_limiter = rate_limiter
        self.rate_limiters_by_provider = dict(rate_limiters_by_provider or {})
        self.stats = GatewayStats()
        self.circuit = CIRCUIT_CLOSED
        self.circuit_failures = 0
        self.circuit_opened_at = 0.0
        self.history: list[ModelCall] = []
        self._lock = threading.RLock()

    def _cache_key(
        self,
        model_id: str,
        parameters: dict[str, Any],
        prompt: str,
        provider: str = "",
        schema: dict[str, Any] | None = None,
    ) -> str:
        h = hashlib.sha256()
        h.update(provider.encode("utf-8"))
        h.update(model_id.encode("utf-8"))
        h.update(json.dumps(parameters, sort_keys=True, separators=(",", ":")).encode("utf-8"))
        h.update(json.dumps(schema or {}, sort_keys=True, separators=(",", ":")).encode("utf-8"))
        h.update(prompt.encode("utf-8"))
        return h.hexdigest()

    def _budget_exhausted(self) -> bool:
        return (
            self.stats.total_tokens >= self.budget_tokens
            or self.stats.total_cost_usd >= self.budget_cost_usd
        )

    def _check_circuit(self) -> bool:
        if self.circuit == CIRCUIT_OPEN:
            if (time.time() - self.circuit_opened_at) >= self.circuit_cooldown_s:
                self.circuit = CIRCUIT_HALF_OPEN
                return True
            return False
        return True

    def call(
        self,
        prompt: str,
        model_id: str,
        parameters: dict[str, Any] | None = None,
        as_of: str | None = None,
        schema: dict[str, Any] | None = None,
        timeout_s: float = 30.0,
        adapter_override: Any = None,
    ) -> ModelCall:
        params = dict(parameters or {})
        params.setdefault("temperature", 0.0)
        active_adapter = adapter_override or self.adapter
        cutoff = str(getattr(active_adapter, "stated_training_cutoff", ""))
        as_of_s = as_of or ""

        with self._lock:
            if self._budget_exhausted():
                mc = ModelCall(
                    model_id=model_id,
                    parameters=params,
                    prompt=prompt,
                    as_of=as_of_s,
                    stated_training_cutoff=cutoff,
                    error="budget exhausted",
                )
                self.history.append(mc)
                return mc
            if not self._check_circuit():
                mc = ModelCall(
                    model_id=model_id,
                    parameters=params,
                    prompt=prompt,
                    as_of=as_of_s,
                    stated_training_cutoff=cutoff,
                    error="circuit breaker open",
                )
                self.history.append(mc)
                return mc

        cache_key = self._cache_key(
            model_id,
            params,
            prompt,
            provider=str(getattr(active_adapter, "provider", "")),
            schema=schema,
        )
        if self.cache is not None:
            cached = self.cache.get(cache_key)
            if cached is not None:
                with self._lock:
                    self.stats.cache_hits += 1
                    mc = ModelCall(
                        model_id=model_id,
                        parameters=params,
                        prompt=prompt,
                        as_of=as_of_s,
                        stated_training_cutoff=cutoff,
                        served_model=str(cached.get("served_model") or "")
                        if isinstance(cached, dict)
                        else "",
                        output=cached,
                        tokens=0,
                        cost_usd=0.0,
                        latency_s=0.0,
                        cache_hit=True,
                    )
                    mc.evidence_id = evidence_id(json.dumps(mc.output or {}, sort_keys=True))
                    self.history.append(mc)
                    return mc

        prov = str(getattr(active_adapter, "provider", "") or "").lower()
        active_limiter = self.rate_limiters_by_provider.get(prov) or self.rate_limiter
        if active_limiter is not None:
            active_limiter.acquire()
        start = time.time()
        try:
            output = active_adapter.complete(
                prompt, model_id, params, schema=schema, timeout_s=timeout_s
            )
        except ModelMismatchError:
            raise
        except Exception as exc:  # noqa: BLE001
            if active_limiter is not None and hasattr(exc, "response"):
                from hindsight.llm.adapters import parse_retry_after_seconds  # noqa: PLC0415

                ra_s = parse_retry_after_seconds(getattr(exc.response, "headers", None))
                if ra_s is not None and ra_s > 0.0:
                    active_limiter.record_retry_after(ra_s)
            latency = time.time() - start
            with self._lock:
                self.stats.errors += 1
                self.circuit_failures += 1
                if self.circuit_failures >= self.circuit_threshold:
                    self.circuit = CIRCUIT_OPEN
                    self.circuit_opened_at = time.time()
                mc = ModelCall(
                    model_id=model_id,
                    parameters=params,
                    prompt=prompt,
                    as_of=as_of_s,
                    stated_training_cutoff=cutoff,
                    error=str(exc),
                    latency_s=latency,
                )
                self.history.append(mc)
                return mc

        tokens = int(output.get("tokens", 0)) if isinstance(output, dict) else 0
        cost = float(output.get("cost_usd", 0.0)) if isinstance(output, dict) else 0.0
        raw_served = ""
        if isinstance(output, dict):
            raw_served = str(output.get("served_model") or "").removeprefix("models/").strip()
            if not raw_served and isinstance(output.get("raw"), dict):
                raw_served = (
                    str(output["raw"].get("modelVersion") or output["raw"].get("model") or "")
                    .removeprefix("models/")
                    .strip()
                )
        expected_clean = model_id.removeprefix("models/").strip()
        if (
            self.enforce_model_match
            and raw_served
            and expected_clean
            and raw_served != expected_clean
        ):
            msg = (
                f"Model integrity mismatch: configured={expected_clean!r} "
                f"but provider served={raw_served!r}"
            )
            with self._lock:
                self.stats.errors += 1
                mc = ModelCall(
                    model_id=model_id,
                    parameters=params,
                    prompt=prompt,
                    as_of=as_of_s,
                    stated_training_cutoff=cutoff,
                    served_model=raw_served,
                    error=msg,
                    latency_s=time.time() - start,
                )
                self.history.append(mc)
            raise ModelMismatchError(msg)

        latency = time.time() - start
        with self._lock:
            self.circuit = CIRCUIT_CLOSED
            self.circuit_failures = 0
            self.stats.total_calls += 1
            self.stats.total_tokens += tokens
            self.stats.total_cost_usd += cost
            mc = ModelCall(
                model_id=model_id,
                parameters=params,
                prompt=prompt,
                as_of=as_of_s,
                stated_training_cutoff=cutoff,
                served_model=raw_served,
                output=output,
                tokens=tokens,
                cost_usd=cost,
                latency_s=latency,
            )
            mc.evidence_id = evidence_id(json.dumps(mc.output or {}, sort_keys=True))
            if self.cache is not None:
                self.cache.set(cache_key, output, model_id=model_id)
            self.history.append(mc)
            return mc

    def structured(
        self,
        prompt: str,
        model_id: str,
        schema: dict[str, Any],
        as_of: str | None = None,
        parameters: dict[str, Any] | None = None,
        pydantic_model: type[T] | None = None,
        max_repairs: int = 2,
        **kwargs: Any,
    ) -> ModelCall:
        """Call model with JSON-schema validation and up to 2 repair retries."""
        current_prompt = prompt
        last_call = self.call(
            current_prompt,
            model_id,
            parameters=parameters,
            as_of=as_of,
            schema=schema,
            **kwargs,
        )
        if last_call.error or pydantic_model is None:
            return last_call

        for attempt in range(max_repairs + 1):
            raw_text = ""
            if isinstance(last_call.output, dict):
                raw_text = str(last_call.output.get("text") or "{}")
            try:
                pydantic_model.model_validate_json(raw_text)
                last_call.repair_attempts = attempt
                return last_call
            except ValidationError as exc:
                if attempt >= max_repairs:
                    last_call.error = f"schema validation failed after {max_repairs} repairs: {exc}"
                    last_call.repair_attempts = attempt
                    return last_call
                current_prompt = (
                    f"{prompt}\n\n"
                    f"Your previous JSON failed schema validation with error:\n{exc}\n"
                    f"Previous output:\n{raw_text}\n"
                    "Return ONLY valid JSON matching the exact schema."
                )
                last_call = self.call(
                    current_prompt,
                    model_id,
                    parameters=parameters,
                    as_of=as_of,
                    schema=schema,
                    **kwargs,
                )
                if last_call.error:
                    last_call.repair_attempts = attempt + 1
                    return last_call
        return last_call


__all__ = [
    "CIRCUIT_CLOSED",
    "CIRCUIT_HALF_OPEN",
    "CIRCUIT_OPEN",
    "GatewayStats",
    "ModelCall",
    "ModelGateway",
    "ModelMismatchError",
    "SharedRateLimiter",
]
