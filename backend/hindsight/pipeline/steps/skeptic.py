"""Pipeline step: Skeptic agent generating typed objections and falsification test requests."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from hindsight.agents.skeptic import SkepticAgent
from hindsight.llm.adapters import FakeAdapter
from hindsight.pipeline.context import StepContext
from hindsight.pipeline.registry import step
from hindsight.settings import settings


class SkepticStepInput(BaseModel):
    drug: str
    event: str
    as_of: str = ""
    disabled: bool = False
    falsification_enabled: bool = False
    stats: dict[str, Any] = Field(default_factory=dict)
    features: dict[str, Any] = Field(default_factory=dict)
    label: dict[str, Any] = Field(default_factory=dict)
    literature: dict[str, Any] = Field(default_factory=dict)
    lessons: list[str] = Field(default_factory=list)


class SkepticStepOutput(BaseModel):
    objections: list[dict[str, Any]] = Field(default_factory=list)
    test_request: list[dict[str, Any]] = Field(default_factory=list)
    model_id: str = ""
    served_model: str = ""
    tokens: int = 0
    cost_usd: float = 0.0
    cache_hit: bool = False


@step(name="skeptic", version="2")
def run_skeptic(ctx: StepContext, inp: SkepticStepInput) -> SkepticStepOutput:
    """Challenge the candidate signal with typed objections and optional test requests."""
    if inp.disabled:
        return SkepticStepOutput()
    mg = ctx.ensure_model_gateway()
    mid, adapter = (
        (None, None)
        if isinstance(mg.adapter, FakeAdapter)
        else (settings.model_for_role("skeptic")[1], ctx.adapters_by_role.get("skeptic"))
    )
    agent = SkepticAgent(mg, model_id=mid, adapter_override=adapter)
    try:
        out = agent.run(
            verifier=ctx.verifier,
            run_id=ctx.run_id,
            stats=inp.stats,
            features=inp.features,
            label=inp.label,
            literature=inp.literature,
            falsification_enabled=inp.falsification_enabled,
            lessons=inp.lessons,
            as_of=inp.as_of or ctx.as_of,
        )
        d = out.model_dump()
        lc = agent.last_call
        return SkepticStepOutput(
            objections=list(d.get("objections") or []),
            test_request=list(d.get("test_request") or []),
            model_id=lc.model_id if lc else "",
            served_model=lc.served_model if lc else "",
            tokens=lc.tokens if lc else 0,
            cost_usd=lc.cost_usd if lc else 0.0,
            cache_hit=lc.cache_hit if lc else False,
        )
    except Exception:
        return SkepticStepOutput()


__all__ = ["SkepticStepInput", "SkepticStepOutput", "run_skeptic"]
