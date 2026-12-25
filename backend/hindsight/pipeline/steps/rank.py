"""Pipeline step: deterministic statistical ranking for B0 / B1 (zero LLM calls)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from hindsight.core.ids import input_hash
from hindsight.gateway.audit import time_lock_receipt
from hindsight.pipeline.context import StepContext
from hindsight.pipeline.registry import step


class RankInput(BaseModel):
    drug: str
    as_of: str = ""
    arm: str = "B1"
    signals: list[dict[str, Any]] = Field(default_factory=list)
    alert_budget_k: int = 10


class RankOutput(BaseModel):
    drug: str
    dossiers: list[dict[str, Any]] = Field(default_factory=list)


@step(name="rank", version="1")
def run_rank(ctx: StepContext, inp: RankInput) -> RankOutput:
    """Rank signals deterministically for statistical baseline arms B0 (Evans) and B1 (IC025)."""
    d_up = inp.drug.upper()
    as_of = inp.as_of or ctx.as_of
    arm = inp.arm.upper()
    key = "evans_signal" if arm == "B0" else "ic_signal"
    selected = [s for s in inp.signals if s.get(key)][: inp.alert_budget_k]
    receipt = time_lock_receipt(ctx.gateway, ctx.run_id) if ctx.gateway is not None else {}
    dossiers: list[dict[str, Any]] = []
    for s in selected:
        dossiers.append(
            {
                "dossier_id": input_hash(ctx.run_id, d_up, s["event"], as_of, arm)[:16],
                "run_id": ctx.run_id,
                "drug": d_up,
                "event": s["event"],
                "as_of": as_of,
                "decision": "INVESTIGATE",
                "confidence": "medium",
                "priority_score": [
                    3,
                    2,
                    float(s.get("ic025") or 0.0),
                    int((s.get("counts") or {}).get("a", 0)),
                ],
                "stats": s,
                "evidence_ids": [s.get("evidence_id", "")],
                "time_lock_receipt": receipt,
            }
        )
    return RankOutput(drug=d_up, dossiers=dossiers)


__all__ = ["RankInput", "RankOutput", "run_rank"]
