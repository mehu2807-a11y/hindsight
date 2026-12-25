"""Pipeline step: mechanistic plausibility assessment grounded in drug/label/literature text."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from hindsight.agents.mechanism import MechanismAgent
from hindsight.llm.adapters import FakeAdapter
from hindsight.pipeline.context import StepContext
from hindsight.pipeline.registry import step
from hindsight.settings import settings


class MechanismStepInput(BaseModel):
    drug: str
    display_drug: str = ""
    event: str
    as_of: str = ""
    drug_class: str = ""
    mechanism_hint: str = ""
    evidence: list[dict[str, Any]] = Field(default_factory=list)


class MechanismStepOutput(BaseModel):
    plausibility: str = "unknown"
    rationale: str = ""
    quote: str = ""
    evidence_ids: list[str] = Field(default_factory=list)


@step(name="mechanism", version="1")
def run_mechanism(ctx: StepContext, inp: MechanismStepInput) -> MechanismStepOutput:
    """Assess mechanistic plausibility from gateway-verified evidence."""
    as_of = inp.as_of or ctx.as_of
    d_vis = inp.display_drug or inp.drug.upper()
    mg = ctx.ensure_model_gateway()
    mid, adapter = (
        (None, None)
        if isinstance(mg.adapter, FakeAdapter)
        else (settings.model_for_role("mechanism")[1], ctx.adapters_by_role.get("mechanism"))
    )
    agent = MechanismAgent(mg, model_id=mid, adapter_override=adapter)
    try:
        out = agent.run(
            verifier=ctx.verifier,
            run_id=ctx.run_id,
            drug=d_vis,
            drug_class=inp.drug_class,
            mechanism=inp.mechanism_hint,
            event=inp.event.lower(),
            evidence=inp.evidence,
            as_of=as_of,
        )
        d = out.model_dump()
        return MechanismStepOutput(
            plausibility=str(d.get("plausibility", "unknown")),
            rationale=str(d.get("rationale", "")),
            quote=str(d.get("quote", "")),
            evidence_ids=[str(x) for x in (d.get("evidence_ids") or [])],
        )
    except Exception:
        return MechanismStepOutput(rationale="Insufficient mechanistic evidence.")


__all__ = ["MechanismStepInput", "MechanismStepOutput", "run_mechanism"]
