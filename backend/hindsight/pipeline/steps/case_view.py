"""Pipeline step: time-locked FAERS case_view (dedupe + lag cutoff)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from hindsight.pipeline.context import StepContext
from hindsight.pipeline.registry import step


class CaseViewInput(BaseModel):
    as_of: str = ""
    lag_days: int = 90
    demo_rows: list[dict[str, Any]] = Field(default_factory=list)
    deleted_caseids: list[int] = Field(default_factory=list)


class CaseViewOutput(BaseModel):
    as_of: str
    lag_days: int
    cases: list[dict[str, Any]] = Field(default_factory=list)
    dropped_future: int = 0
    evidence_ids: list[str] = Field(default_factory=list)


@step(name="case_view", version="1")
def run_case_view(ctx: StepContext, inp: CaseViewInput) -> CaseViewOutput:
    """Resolve deduplicated as-of FAERS cases strictly through AsOfView or TimeLockGateway."""
    as_of = inp.as_of or ctx.as_of
    lag = int(inp.lag_days if inp.as_of else ctx.lag_days)
    if ctx.view is not None and not inp.demo_rows:
        items = ctx.view.cases()
        return CaseViewOutput(
            as_of=as_of,
            lag_days=lag,
            cases=list(items),
            dropped_future=0,
            evidence_ids=[],
        )
    gw = ctx.ensure_gateway()
    resp = gw.faers_cases(
        ctx.run_id,
        "case_view",
        as_of,
        inp.demo_rows,
        lag_days=lag,
        deleted_caseids=set(inp.deleted_caseids),
    )
    return CaseViewOutput(
        as_of=as_of,
        lag_days=lag,
        cases=list(resp.items),
        dropped_future=resp.dropped_future,
        evidence_ids=list(resp.evidence_ids),
    )


__all__ = ["CaseViewInput", "CaseViewOutput", "run_case_view"]
