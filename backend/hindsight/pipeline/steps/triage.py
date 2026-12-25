"""Pipeline step: triage candidate signals down to alert_budget_k (with deterministic fallback)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from hindsight.agents.triage import TriageAgent
from hindsight.llm.adapters import FakeAdapter
from hindsight.pipeline.context import StepContext
from hindsight.pipeline.registry import step
from hindsight.settings import settings


class TriageInput(BaseModel):
    drug: str
    as_of: str = ""
    signals: list[dict[str, Any]] = Field(default_factory=list)
    alert_budget_k: int = 10


class TriageOutput(BaseModel):
    drug: str
    signals: list[dict[str, Any]] = Field(default_factory=list)
    model_id: str = ""
    served_model: str = ""
    tokens: int = 0
    cost_usd: float = 0.0
    cache_hit: bool = False


@step(name="triage", version="1")
def run_triage(ctx: StepContext, inp: TriageInput) -> TriageOutput:
    """Select top signals for deep investigation using TriageAgent with safe fallback."""
    mg = ctx.ensure_model_gateway()
    model_id: str | None = None
    adapter = None
    if not isinstance(mg.adapter, FakeAdapter):
        _, model_id, _ = settings.model_for_role("triage")
        adapter = ctx.adapters_by_role.get("triage")
    agent = TriageAgent(mg, model_id=model_id, adapter_override=adapter)
    out = agent.run_with_fallback(
        signals=inp.signals,
        budget_k=inp.alert_budget_k,
        as_of=inp.as_of or ctx.as_of,
        verifier=ctx.verifier,
        run_id=ctx.run_id,
    )
    lc = agent.last_call
    return TriageOutput(
        drug=inp.drug.upper(),
        signals=list(out.model_dump().get("signals") or []),
        model_id=lc.model_id if lc else "",
        served_model=lc.served_model if lc else "",
        tokens=lc.tokens if lc else 0,
        cost_usd=lc.cost_usd if lc else 0.0,
        cache_hit=lc.cache_hit if lc else False,
    )


__all__ = ["TriageInput", "TriageOutput", "run_triage"]
