"""Pipeline step: assemble and persist a verified dossier with time-lock receipt."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from hindsight.agents.judge import priority_key
from hindsight.agents.writer import DossierWriterAgent
from hindsight.core.ids import input_hash
from hindsight.gateway.audit import time_lock_receipt
from hindsight.llm.adapters import FakeAdapter
from hindsight.pipeline.context import StepContext
from hindsight.pipeline.registry import step
from hindsight.settings import settings


class WriteStepInput(BaseModel):
    drug: str
    event: str
    as_of: str = ""
    arm: str = "B3"
    stats: dict[str, Any] = Field(default_factory=dict)
    features: dict[str, Any] = Field(default_factory=dict)
    label: dict[str, Any] = Field(default_factory=dict)
    literature: dict[str, Any] = Field(default_factory=dict)
    mechanism: dict[str, Any] = Field(default_factory=dict)
    skeptic: dict[str, Any] = Field(default_factory=dict)
    advocate: dict[str, Any] = Field(default_factory=dict)
    judge: dict[str, Any] = Field(default_factory=dict)
    falsification_tests: list[dict[str, Any]] = Field(default_factory=list)
    lessons_used: list[str] = Field(default_factory=list)
    verifier_summary: dict[str, Any] = Field(default_factory=dict)
    evidence_ids: list[str] = Field(default_factory=list)


class WriteStepOutput(BaseModel):
    dossier: dict[str, Any] = Field(default_factory=dict)


@step(name="write", version="1")
def run_write(ctx: StepContext, inp: WriteStepInput) -> WriteStepOutput:
    """Build deterministic verified dossier JSON and store it in the StepJournal."""
    as_of = inp.as_of or ctx.as_of
    d_up = inp.drug.upper()
    ev_low = inp.event.lower()
    mg = ctx.ensure_model_gateway()
    mid, adapter = (
        (None, None)
        if isinstance(mg.adapter, FakeAdapter)
        else (settings.model_for_role("writer")[1], ctx.adapters_by_role.get("writer"))
    )
    writer = DossierWriterAgent(mg, model_id=mid, adapter_override=adapter)
    tl_receipt = time_lock_receipt(ctx.gateway, ctx.run_id) if ctx.gateway is not None else {}
    dossier_id = input_hash(ctx.run_id, d_up, ev_low, as_of, inp.arm)[:16]
    verified_sections = {
        "drug": d_up,
        "event": ev_low,
        "as_of": as_of,
        "arm": inp.arm,
        "stats": inp.stats,
        "quarterly_counts": inp.features.get("quarterly_counts", []),
        "features": inp.features,
        "label": inp.label,
        "literature": inp.literature,
        "mechanism": inp.mechanism,
        "skeptic": inp.skeptic,
        "advocate": inp.advocate,
        "judge": inp.judge,
        "verifier_summary": inp.verifier_summary,
        "time_lock_receipt": tl_receipt,
    }
    dossier_obj = writer.build_deterministic_dossier(
        dossier_id=dossier_id,
        drug=d_up,
        event=ev_low,
        as_of=as_of,
        verified=verified_sections,
        evidence_ids=inp.evidence_ids,
    ).model_dump()
    dossier_obj["run_id"] = ctx.run_id
    dossier_obj["decision"] = inp.judge.get("decision", "MONITOR")
    dossier_obj["confidence"] = inp.judge.get("confidence", "low")
    dossier_obj["p_label_change_24m"] = float(inp.judge.get("p_label_change_24m") or 0.0)
    dossier_obj["priority_score"] = list(priority_key(inp.judge))
    dossier_obj.update(
        {
            "stats": inp.stats,
            "quarterly_counts": inp.features.get("quarterly_counts", []),
            "features": inp.features,
            "label": inp.label,
            "literature": inp.literature,
            "mechanism": inp.mechanism,
            "skeptic": inp.skeptic,
            "advocate": inp.advocate,
            "falsification_tests": inp.falsification_tests,
            "tests_executed_count": len(inp.falsification_tests),
            "lessons_used": inp.lessons_used,
            "judge": inp.judge,
        }
    )
    if ctx.journal is not None:
        ctx.journal.save_dossier(dossier_obj, run_id=ctx.run_id)
    return WriteStepOutput(dossier=dossier_obj)


__all__ = ["WriteStepInput", "WriteStepOutput", "run_write"]
