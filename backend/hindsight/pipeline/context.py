"""Typed StepContext passed into every registered pipeline step."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from hindsight.data.umls.loader import UmlsIndex
from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.llm.gateway import ModelGateway
from hindsight.memory.store import LessonStore
from hindsight.orchestrator.budgets import Budget
from hindsight.orchestrator.journal import StepJournal
from hindsight.verifier.check import Verifier


@dataclass
class StepContext:
    """Runtime capabilities provided to a registered step; built from frozen config."""

    run_id: str
    as_of: str
    lag_days: int = 90
    arm: str = "B3"
    config_sha256: str = ""
    gateway: TimeLockGateway | None = None
    view: Any = None
    model_gateway: ModelGateway | None = None
    verifier: Verifier | None = None
    budget: Budget | None = None
    journal: StepJournal | None = None
    umls_index: UmlsIndex | None = None
    lesson_store: LessonStore | None = None
    adapters_by_role: dict[str, Any] = field(default_factory=dict)
    judge_secondary_adapter: Any = None
    label_fetcher: Any = None
    pubmed_fetcher: Any = None
    extra: dict[str, Any] = field(default_factory=dict)

    def ensure_gateway(self) -> TimeLockGateway:
        if self.gateway is None:
            raise RuntimeError("StepContext.gateway is not configured")
        return self.gateway

    def ensure_model_gateway(self) -> ModelGateway:
        if self.model_gateway is None:
            raise RuntimeError("StepContext.model_gateway is not configured")
        return self.model_gateway


__all__ = ["StepContext"]
