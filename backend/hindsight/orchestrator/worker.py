"""Worker: claims steps from the journal, executes registered handlers, and resumes leases."""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import structlog
from pydantic import BaseModel
from sqlalchemy import create_engine

from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.llm.adapters import FakeAdapter, build_adapter
from hindsight.llm.gateway import ModelGateway
from hindsight.orchestrator.journal import StepJournal, StepRecord, tracer
from hindsight.pipeline.context import StepContext
from hindsight.pipeline.registry import get_step
from hindsight.pipeline.steps import register_all_steps
from hindsight.provenance.receipts import build_receipt
from hindsight.settings import settings
from hindsight.verifier.check import Verifier

logger = structlog.get_logger("hindsight.orchestrator.worker")


@dataclass
class StepResult:
    """Explicit wrapper when a step handler reports LLM/verifier metadata alongside its data."""

    data: Any
    model_id: str = ""
    served_model: str = ""
    tokens: int = 0
    cost_usd: float = 0.0
    cache_hit: bool = False
    verifier_passed: bool = True
    verifier_failures: list[str] = field(default_factory=list)
    failed: bool = False
    error: str = ""
    model_ms: int = 0
    tool_ms: int = 0


def _serialize_output(payload_obj: Any) -> str:
    if isinstance(payload_obj, BaseModel):
        return json.dumps(payload_obj.model_dump(), sort_keys=True, default=str)
    if isinstance(payload_obj, (dict, list)):
        return json.dumps(payload_obj, sort_keys=True, default=str)
    return str(payload_obj)


class Worker:
    def __init__(self, journal: StepJournal, run_id: str, lease_seconds: float = 300.0):
        self.journal = journal
        self.run_id = run_id
        self.lease_seconds = lease_seconds

    def run_step(
        self,
        step_name: str,
        input_hash: str,
        handler: Callable[[], Any],
        *,
        step_version: str = "1",
        input_json: str = "{}",
    ) -> Any:
        existing = self.journal.get_step_output(self.run_id, step_name, input_hash)
        if existing is not None:
            try:
                return json.loads(existing)
            except json.JSONDecodeError:
                return existing

        step_id = self.journal.claim_step(
            self.run_id,
            step_name,
            input_hash,
            self.lease_seconds,
            step_version=step_version,
            input_json=input_json,
        )
        if step_id is None:
            reclaimed = self.journal.resume_claimed(
                self.run_id,
                lease_seconds=self.lease_seconds,
                step_name=step_name,
                input_hash=input_hash,
            )
            if not reclaimed:
                existing2 = self.journal.get_step_output(self.run_id, step_name, input_hash)
                if existing2 is not None:
                    try:
                        return json.loads(existing2)
                    except json.JSONDecodeError:
                        return existing2
                return None
            step_id = reclaimed[0]

        return self._execute_claimed(step_id, step_name, handler)

    def _execute_claimed(self, step_id: int, step_name: str, handler: Callable[[], Any]) -> Any:
        start = time.time()
        with tracer.start_as_current_span(f"step.{step_name}"):
            try:
                output = handler()
                elapsed_ms = int((time.time() - start) * 1000)
                if isinstance(output, StepResult):
                    payload_obj = output.data
                    if output.failed:
                        err_msg = output.error or "step_failed"
                        self.journal.fail_step(step_id, err_msg)
                        logger.warning(
                            "step_failed",
                            run_id=self.run_id,
                            step=step_name,
                            error=err_msg,
                            timing_ms=elapsed_ms,
                        )
                        return payload_obj
                    model_id = output.model_id
                    served_model = output.served_model
                    tokens = output.tokens
                    cost = output.cost_usd
                    cache_hit = output.cache_hit
                    verifier_passed = output.verifier_passed
                    verifier_failures = output.verifier_failures
                    model_ms = int(output.model_ms or 0)
                    tool_ms = int(output.tool_ms or max(0, elapsed_ms - model_ms))
                else:
                    payload_obj = output
                    model_id = ""
                    served_model = ""
                    tokens = 0
                    cost = float(getattr(output, "cost_usd", 0.0) or 0.0)
                    cache_hit = False
                    verifier_passed = True
                    verifier_failures = []
                    model_ms = 0
                    tool_ms = elapsed_ms

                serialized = _serialize_output(payload_obj)
                run_meta = self.journal.get_run(self.run_id) or {}
                receipt = build_receipt(
                    step_name=step_name,
                    step_version="1",
                    step_key=f"{self.run_id}:{step_name}:{step_id}",
                    as_of=str(run_meta.get("as_of") or ""),
                    config_sha256=str(run_meta.get("config_sha256") or ""),
                    model_requested=model_id,
                    model_served=served_model,
                    tokens=tokens,
                    cost_usd=cost,
                    cache_hit=cache_hit,
                    enforce_model_match=False,
                )
                self.journal.complete_step(
                    step_id=step_id,
                    output=serialized,
                    cost=cost,
                    timing_ms=elapsed_ms,
                    queue_ms=0,
                    model_ms=model_ms,
                    tool_ms=tool_ms,
                    receipt_hash=receipt.receipt_hash,
                    model_id=model_id,
                    served_model=served_model,
                    tokens=tokens,
                    cache_hit=cache_hit,
                    verifier_passed=verifier_passed,
                    verifier_failures=verifier_failures,
                )
                logger.info(
                    "step_completed", run_id=self.run_id, step=step_name, timing_ms=elapsed_ms
                )
                return payload_obj
            except Exception as exc:  # noqa: BLE001
                self.journal.fail_step(step_id, str(exc))
                logger.warning("step_failed", run_id=self.run_id, step=step_name, error=str(exc))
                raise


def _step_base_name(step_name: str) -> str:
    return step_name.split(":", 1)[0].strip()


def _provider_api_key(provider: str) -> str:
    p = provider.strip().lower()
    if p == "anthropic":
        return settings.anthropic_api_key
    if p == "openai":
        return settings.openai_api_key
    if p in ("google", "gemini", "vertex"):
        return settings.google_api_key
    return ""


def _build_worker_model_gateway(
    run_info: dict[str, Any],
    *,
    replay_mode: bool,
) -> ModelGateway:
    """Rebuild real provider adapter from persisted run metadata; never silently fake."""
    run_mode = str(run_info.get("mode") or "").strip().lower()
    if run_mode == "fake":
        return ModelGateway(adapter=FakeAdapter())

    role_models = run_info.get("role_models") or {}
    if run_mode == "live" or role_models:
        if not isinstance(role_models, dict) or not role_models:
            raise RuntimeError("missing_run_config:role_models required for live worker recovery")
        primary = (
            role_models.get("judge")
            or next(iter(role_models.values()), None)
        )
        if not isinstance(primary, dict) or not primary.get("provider"):
            raise RuntimeError("missing_run_config:primary_provider_missing")
        provider = str(primary["provider"]).strip().lower()
        api_key = _provider_api_key(provider)
        if not api_key:
            raise RuntimeError(f"missing_api_key:{provider}")
        adapter = build_adapter(
            provider, api_key=api_key, google_api_mode=settings.google_api_mode
        )
        return ModelGateway(
            adapter=adapter,
            budget_tokens=int(run_info.get("budget_tokens") or settings.budget_tokens),
            budget_cost_usd=float(run_info.get("budget_cost_usd") or settings.budget_cost_usd),
        )

    if replay_mode:
        return ModelGateway(adapter=FakeAdapter())
    raise RuntimeError("missing_run_config:mode_and_role_models_required")


def execute_journal_step(
    journal: StepJournal,
    step: StepRecord,
    *,
    gateway_db: str = ":memory:",
    replay_mode: bool = True,
) -> bool:
    """Resolve and execute a claimed StepRecord via the step registry. Never writes placeholders."""
    register_all_steps()
    base_name = _step_base_name(step.step_name)
    try:
        spec = get_step(base_name)
    except KeyError as exc:
        journal.fail_step(step.id, f"unregistered_step: {exc}")
        logger.warning(
            "worker_unregistered_step",
            step_id=step.id,
            run_id=step.run_id,
            step_name=step.step_name,
        )
        return False

    run_info = journal.get_run(step.run_id)
    if run_info is None:
        journal.fail_step(step.id, f"missing_run_details: run_id={step.run_id!r} not found")
        return False
    as_of = str(run_info.get("as_of") or "").strip()
    arm = str(run_info.get("arm") or "").strip()
    if not as_of or not arm:
        journal.fail_step(
            step.id,
            f"missing_run_details: as_of={as_of!r} arm={arm!r}",
        )
        return False
    try:
        mg = _build_worker_model_gateway(run_info, replay_mode=replay_mode)
    except RuntimeError as exc:
        journal.fail_step(step.id, str(exc))
        logger.warning(
            "worker_adapter_build_failed",
            step_id=step.id,
            run_id=step.run_id,
            error=str(exc),
        )
        return False

    gw = TimeLockGateway(gateway_db)
    verifier = Verifier(gw)
    lag_days_val = run_info.get("lag_days")
    ctx = StepContext(
        run_id=step.run_id,
        as_of=as_of,
        arm=arm,
        lag_days=int(lag_days_val) if lag_days_val is not None else 0,
        gateway=gw,
        model_gateway=mg,
        verifier=verifier,
        journal=journal,
    )
    start = time.time()
    try:
        result = spec.execute(ctx, step.input_json)
        elapsed_ms = int((time.time() - start) * 1000)
        if isinstance(result, StepResult):
            if result.failed:
                err_msg = result.error or "step_failed"
                journal.fail_step(step.id, err_msg)
                logger.warning(
                    "worker_step_failed",
                    step_id=step.id,
                    run_id=step.run_id,
                    step_name=step.step_name,
                    error=err_msg,
                )
                return False
            serialized = _serialize_output(result.data)
            journal.complete_step(
                step_id=step.id,
                output=serialized,
                cost=result.cost_usd,
                timing_ms=elapsed_ms,
                model_id=result.model_id,
                served_model=result.served_model,
                tokens=result.tokens,
                cache_hit=result.cache_hit,
                verifier_passed=result.verifier_passed,
                verifier_failures=result.verifier_failures,
            )
        else:
            serialized = _serialize_output(result)
            journal.complete_step(
                step_id=step.id,
                output=serialized,
                cost=0.0,
                timing_ms=elapsed_ms,
            )
        logger.info(
            "worker_step_completed",
            step_id=step.id,
            run_id=step.run_id,
            step_name=step.step_name,
            timing_ms=elapsed_ms,
            attempt=step.attempt,
        )
        return True
    except Exception as exc:  # noqa: BLE001
        journal.fail_step(step.id, str(exc))
        logger.warning(
            "worker_step_failed",
            step_id=step.id,
            run_id=step.run_id,
            step_name=step.step_name,
            error=str(exc),
        )
        return False
    finally:
        gw.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Hindsight durable step-journal worker")
    parser.add_argument("--run-id", default="", help="Optional run_id filter")
    parser.add_argument("--database-url", default=settings.database_url)
    parser.add_argument("--gateway-db", default=":memory:")
    parser.add_argument("--lease-seconds", type=float, default=60.0)
    parser.add_argument("--replay-mode", action="store_true", default=settings.replay_mode)
    parser.add_argument(
        "--once", action="store_true", help="Drain available pending/expired steps and exit"
    )
    args = parser.parse_args()

    register_all_steps()
    engine = create_engine(args.database_url)
    journal = StepJournal(engine)
    logger.info("worker_started", run_id=args.run_id or "*", once=args.once)
    while True:
        step = journal.claim_next_pending(
            run_id=args.run_id or None, lease_seconds=args.lease_seconds
        )
        if step is None:
            if args.once:
                break
            time.sleep(0.5)
            continue
        logger.info(
            "worker_claimed_step",
            step_id=step.id,
            run_id=step.run_id,
            step_name=step.step_name,
            attempt=step.attempt,
        )
        execute_journal_step(
            journal,
            step,
            gateway_db=args.gateway_db,
            replay_mode=args.replay_mode,
        )
    engine.dispose()


if __name__ == "__main__":
    main()


__all__ = ["StepResult", "Worker", "execute_journal_step", "main"]
