"""Pipeline step: time-locked PubMed literature search and quote extraction."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from hindsight.agents.literature import LiteratureAgent
from hindsight.data.cohort.definitions import mask_drug_text
from hindsight.llm.adapters import FakeAdapter
from hindsight.pipeline.context import StepContext
from hindsight.pipeline.registry import step
from hindsight.settings import settings


class LiteratureStepInput(BaseModel):
    drug: str
    display_drug: str = ""
    event: str
    as_of: str = ""
    masked: bool = False
    disabled: bool = False
    records: list[dict[str, Any]] = Field(default_factory=list)
    drug_synonyms: list[str] = Field(default_factory=list)
    event_synonyms: list[str] = Field(default_factory=list)


class LiteratureStepOutput(BaseModel):
    queries: list[str] = Field(default_factory=list)
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    summary: str = ""
    injections_neutralized: list[str] = Field(default_factory=list)
    items: list[dict[str, Any]] = Field(default_factory=list)


@step(name="literature", version="1")
def run_literature(ctx: StepContext, inp: LiteratureStepInput) -> LiteratureStepOutput:
    """Filter PubMed records <= T through AsOfView/gateway and summarize supporting evidence."""
    if inp.disabled:
        return LiteratureStepOutput(summary="Literature disabled in ablation A2.")
    as_of = inp.as_of or ctx.as_of
    d_up = inp.drug.upper()
    d_vis = inp.display_drug or d_up
    ev_low = inp.event.lower()
    raw = list(inp.records)
    if not raw and ctx.view is not None:
        raw = list(ctx.view.pubmed(d_up, ev_low))
    if not raw and ctx.pubmed_fetcher is not None:
        raw = list(ctx.pubmed_fetcher(d_up, ev_low, as_of))

    gw = ctx.ensure_gateway()
    gw_resp = gw.pubmed_records(ctx.run_id, f"literature:{d_up}:{ev_low}", as_of, raw)
    lit_items = list(gw_resp.items)
    if inp.masked:
        lit_items = [
            {
                **it,
                "title": mask_drug_text(str(it.get("title", "")), d_up, d_vis),
                "abstract": mask_drug_text(str(it.get("abstract", "")), d_up, d_vis),
            }
            for it in lit_items
        ]
    mg = ctx.ensure_model_gateway()
    mid, adapter = (
        (None, None)
        if isinstance(mg.adapter, FakeAdapter)
        else (settings.model_for_role("literature")[1], ctx.adapters_by_role.get("literature"))
    )
    agent = LiteratureAgent(mg, model_id=mid, adapter_override=adapter)
    q_list = agent.build_queries(
        d_vis, ev_low, drug_synonyms=inp.drug_synonyms, event_synonyms=inp.event_synonyms
    )
    out = agent.investigate(
        drug=d_vis,
        event=ev_low,
        as_of=as_of,
        abstracts=lit_items,
        queries=q_list,
        verifier=ctx.verifier,
        run_id=ctx.run_id,
    )
    d = out.model_dump()
    return LiteratureStepOutput(
        queries=[str(x) for x in (d.get("queries") or [])],
        evidence=list(d.get("evidence") or []),
        summary=str(d.get("summary") or ""),
        injections_neutralized=[str(x) for x in (d.get("injections_neutralized") or [])],
        items=lit_items,
    )


__all__ = ["LiteratureStepInput", "LiteratureStepOutput", "run_literature"]
