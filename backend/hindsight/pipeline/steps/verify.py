"""Pipeline step: independent verifier summary over final dossier verdict claims."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from hindsight.pipeline.context import StepContext
from hindsight.pipeline.registry import step


class VerifyStepInput(BaseModel):
    drug: str
    event: str
    as_of: str = ""
    verdict: dict[str, Any] = Field(default_factory=dict)
    stats: dict[str, Any] = Field(default_factory=dict)
    features: dict[str, Any] = Field(default_factory=dict)


class VerifyStepOutput(BaseModel):
    verified: bool = True
    rejection_count: int = 0
    total_checked: int = 0
    dropped_reasons: list[str] = Field(default_factory=list)


@step(name="verify", version="1")
def run_verify(ctx: StepContext, inp: VerifyStepInput) -> VerifyStepOutput:
    """Re-verify verdict reasons against stored gateway evidence."""
    verifier = ctx.verifier
    if verifier is None:
        return VerifyStepOutput()
    verifier.stats_store = inp.stats
    verifier.profiler_store = inp.features
    claims = [
        {
            "claim": str(r.get("reason") or ""),
            "reason": str(r.get("reason") or ""),
            "evidence_ids": list(r.get("evidence_ids") or []),
            "require_evidence": True,
        }
        for r in (inp.verdict.get("reasons") or [])
        if isinstance(r, dict) and r.get("reason")
    ]
    res = verifier.verify_claims(ctx.run_id, inp.as_of or ctx.as_of, claims)
    dropped = [str(d.get("reason") or "") for d in res.dropped_claims]
    return VerifyStepOutput(
        verified=res.passed,
        rejection_count=res.rejection_count,
        total_checked=res.total_checked,
        dropped_reasons=dropped,
    )


__all__ = ["VerifyStepInput", "VerifyStepOutput", "run_verify"]
