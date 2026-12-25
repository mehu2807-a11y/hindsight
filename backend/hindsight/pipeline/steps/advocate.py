"""Pipeline step: Advocate agent producing evidence-backed rebuttals and counter-test requests."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from hindsight.agents.advocate import AdvocateAgent
from hindsight.llm.adapters import FakeAdapter
from hindsight.pipeline.context import StepContext
from hindsight.pipeline.registry import step
from hindsight.settings import settings


class AdvocateStepInput(BaseModel):
    drug: str
    event: str
    as_of: str = ""
    objections: list[dict[str, Any]] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    test_results: list[dict[str, Any]] = Field(default_factory=list)
    falsification_enabled: bool = False


class AdvocateStepOutput(BaseModel):
    rebuttals: list[dict[str, Any]] = Field(default_factory=list)
    overall_assessment: str = ""
    counter_tests: list[dict[str, Any]] = Field(default_factory=list)
    model_id: str = ""
    served_model: str = ""
    tokens: int = 0
    cost_usd: float = 0.0
    cache_hit: bool = False


@step(name="advocate", version="1")
def run_advocate(ctx: StepContext, inp: AdvocateStepInput) -> AdvocateStepOutput:
    """Respond to Skeptic objections and falsification test outputs with cited evidence."""
    if not inp.objections and not inp.test_results:
        return AdvocateStepOutput(overall_assessment="No Skeptic objections to rebut.")
    mg = ctx.ensure_model_gateway()
    mid, adapter = (
        (None, None)
        if isinstance(mg.adapter, FakeAdapter)
        else (settings.model_for_role("advocate")[1], ctx.adapters_by_role.get("advocate"))
    )
    agent = AdvocateAgent(mg, model_id=mid, adapter_override=adapter)
    try:
        out = agent.run(
            verifier=ctx.verifier,
            run_id=ctx.run_id,
            objections=inp.objections,
            evidence=inp.evidence_ids,
            test_results=inp.test_results,
            falsification_enabled=inp.falsification_enabled,
            as_of=inp.as_of or ctx.as_of,
        )
        d = out.model_dump()
        lc = agent.last_call
        return AdvocateStepOutput(
            rebuttals=list(d.get("rebuttals") or []),
            overall_assessment=str(d.get("overall_assessment") or ""),
            counter_tests=list(d.get("counter_tests") or []),
            model_id=lc.model_id if lc else "",
            served_model=lc.served_model if lc else "",
            tokens=lc.tokens if lc else 0,
            cost_usd=lc.cost_usd if lc else 0.0,
            cache_hit=lc.cache_hit if lc else False,
        )
    except Exception:
        return AdvocateStepOutput(overall_assessment="See verified stats and case profile.")


__all__ = ["AdvocateStepInput", "AdvocateStepOutput", "run_advocate"]
