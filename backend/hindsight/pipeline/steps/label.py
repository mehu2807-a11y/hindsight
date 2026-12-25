"""Pipeline step: time-locked FDA label lookup and deterministic 4-section matching."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from hindsight.agents.label import LabelAgent
from hindsight.data.cohort.definitions import mask_drug_text
from hindsight.llm.adapters import FakeAdapter
from hindsight.pipeline.context import StepContext
from hindsight.pipeline.registry import step
from hindsight.settings import settings


class LabelStepInput(BaseModel):
    drug: str
    display_drug: str = ""
    event: str
    as_of: str = ""
    masked: bool = False
    label_record: dict[str, Any] | None = None
    event_synonyms: list[str] = Field(default_factory=list)


class LabelStepOutput(BaseModel):
    status: str = "UNKNOWN"
    section: str = ""
    quote: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    injections_neutralized: list[str] = Field(default_factory=list)
    raw_label_record: dict[str, Any] | None = None


@step(name="label", version="1")
def run_label(ctx: StepContext, inp: LabelStepInput) -> LabelStepOutput:
    """Fetch label version <= T through AsOfView/gateway and match across the 4 safety sections."""
    as_of = inp.as_of or ctx.as_of
    d_up = inp.drug.upper()
    ev_low = inp.event.lower()
    raw = inp.label_record
    if raw is None and ctx.view is not None:
        raw = ctx.view.label(d_up)
    if raw is None and ctx.label_fetcher is not None:
        raw = ctx.label_fetcher(d_up, as_of)

    gw = ctx.ensure_gateway()
    gw_resp = gw.label_version(ctx.run_id, f"label:{d_up}:{ev_low}", as_of, raw)
    label_rec = gw_resp.items[0] if gw_resp.items else None
    if inp.masked and label_rec is not None:
        label_rec = {
            **label_rec,
            "_content": mask_drug_text(
                str(label_rec.get("_content", "")), d_up, inp.display_drug or d_up
            ),
        }

    mg = ctx.ensure_model_gateway()
    mid, adapter = (
        (None, None)
        if isinstance(mg.adapter, FakeAdapter)
        else (settings.model_for_role("label")[1], ctx.adapters_by_role.get("label"))
    )
    agent = LabelAgent(mg, model_id=mid, adapter_override=adapter)
    try:
        out = agent.investigate(
            label_record=label_rec,
            event=ev_low,
            as_of=as_of,
            synonyms=inp.event_synonyms,
            verifier=ctx.verifier,
            run_id=ctx.run_id,
        )
        d = out.model_dump()
        return LabelStepOutput(
            status=str(d.get("status", "UNKNOWN")),
            section=str(d.get("section", "")),
            quote=str(d.get("quote", "")),
            evidence_ids=[str(x) for x in (d.get("evidence_ids") or [])],
            injections_neutralized=[str(x) for x in (d.get("injections_neutralized") or [])],
            raw_label_record=label_rec,
        )
    except Exception:
        return LabelStepOutput(raw_label_record=label_rec)


__all__ = ["LabelStepInput", "LabelStepOutput", "run_label"]
