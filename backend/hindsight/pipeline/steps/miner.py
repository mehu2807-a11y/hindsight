"""Pipeline step: deterministic disproportionality signal miner (PRR, ROR, chi2, IC025)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from hindsight.data.umls.loader import get_umls_index
from hindsight.pipeline.context import StepContext
from hindsight.pipeline.registry import step
from hindsight.settings import settings
from hindsight.stats.batch import compute_cohort_signals_with_context


class MinerInput(BaseModel):
    as_of: str = ""
    drug_set: list[str] = Field(default_factory=list)
    cases: list[dict[str, Any]] = Field(default_factory=list)
    drug_rows: list[dict[str, Any]] = Field(default_factory=list)
    reac_rows: list[dict[str, Any]] = Field(default_factory=list)
    drug_roles: list[str] = Field(default_factory=lambda: ["PS", "SS"])
    drug_aliases: dict[str, list[str]] = Field(default_factory=dict)
    a_min: int = 3
    precomputed_marginals: dict[str, Any] | None = None


class MinerOutput(BaseModel):
    as_of: str
    signals_by_drug: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)
    total_as_of_cases: int = 0
    drug_marginals: dict[str, int] = Field(default_factory=dict)
    event_marginals: dict[str, int] = Field(default_factory=dict)


@step(name="miner", version="1")
def run_miner(ctx: StepContext, inp: MinerInput) -> MinerOutput:
    """Compute cohort disproportionality statistics and persist evidence IDs."""
    as_of = inp.as_of or ctx.as_of
    gw = ctx.ensure_gateway()
    umls = ctx.umls_index if ctx.umls_index is not None else get_umls_index(settings.umls_data_dir)
    resolved_aliases = umls.build_drug_aliases([{"ingredient": d} for d in inp.drug_set])
    for dk, syns in inp.drug_aliases.items():
        resolved_aliases.setdefault(dk.upper(), {dk.upper()}).update(s.upper() for s in syns)

    batch_ctx = compute_cohort_signals_with_context(
        as_of=as_of,
        cases=inp.cases,
        drug_rows=inp.drug_rows,
        reac_rows=inp.reac_rows,
        cohort_drugs=inp.drug_set,
        roles=tuple(inp.drug_roles),
        aliases=resolved_aliases,
        min_a=max(1, int(inp.a_min)),
        precomputed_marginals=inp.precomputed_marginals,
    )
    sigs: dict[str, list[dict[str, Any]]] = batch_ctx["signals_by_drug"]
    for d_up, sig_list in sigs.items():
        for sig in sig_list:
            eid = gw.store_computed_evidence(
                ctx.run_id, "signal_miner", f"stats:{d_up}:{sig['event']}", as_of, sig
            )
            sig["evidence_id"] = eid
            sig["evidence_ids"] = [eid]

    return MinerOutput(
        as_of=as_of,
        signals_by_drug=sigs,
        total_as_of_cases=int(batch_ctx["total_as_of_cases"]),
        drug_marginals=dict(batch_ctx["drug_marginals"]),
        event_marginals=dict(batch_ctx["event_marginals"]),
    )


__all__ = ["MinerInput", "MinerOutput", "run_miner"]
