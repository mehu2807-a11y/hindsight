"""Pipeline step: Stage A candidate rule and deterministic non-ADR artefact filtering."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from hindsight.data.umls.loader import get_umls_index
from hindsight.pipeline.context import StepContext
from hindsight.pipeline.registry import step
from hindsight.settings import settings
from hindsight.stats.filters import build_drug_top_indications, classify_stage_a_candidate


class StageAFilterInput(BaseModel):
    drug: str
    as_of: str = ""
    signals: list[dict[str, Any]] = Field(default_factory=list)
    candidate_rule: str = "union"
    a_min: int = 3
    ic025_threshold: float = 0.0
    prr_threshold: float = 2.0
    triage_pool_size: int = 50
    priority_order: str = "ic025_then_a"
    enable_filters: bool = True
    indication_overlap_max: float = 0.35
    filter_product_issues: bool = True
    filter_progression: bool = True
    filter_indication: bool = True
    drug_case_ids: list[int] = Field(default_factory=list)
    pair_case_ids: dict[str, list[int]] = Field(default_factory=dict)
    indications_by_case: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)


class StageAFilterOutput(BaseModel):
    drug: str
    kept_signals: list[dict[str, Any]] = Field(default_factory=list)
    filtered: list[dict[str, str]] = Field(default_factory=list)


def _passes_rule(sig: dict[str, Any], inp: StageAFilterInput) -> bool:
    a_c = int(sig.get("counts", {}).get("a", 0))
    if a_c < inp.a_min:
        return False
    ic_v = sig.get("ic025")
    prr_v = sig.get("prr")
    chi2_v = sig.get("chi2")
    is_ev = (
        prr_v is not None
        and float(prr_v) >= inp.prr_threshold
        and chi2_v is not None
        and float(chi2_v) >= 4.0
        and a_c >= max(3, inp.a_min)
    )
    is_ic = ic_v is not None and float(ic_v) > inp.ic025_threshold
    rule = inp.candidate_rule.lower()
    if rule == "evans":
        return is_ev
    if rule == "ic025":
        return is_ic
    if rule == "union":
        return is_ev or is_ic
    return True


@step(name="stage_a_filter", version="1")
def run_stage_a_filter(ctx: StepContext, inp: StageAFilterInput) -> StageAFilterOutput:
    """Apply Stage A statistical rule and product/progression/indication artefact filters."""
    d_up = inp.drug.upper()
    as_of = inp.as_of or ctx.as_of
    pool = [s for s in inp.signals if _passes_rule(s, inp)]
    filtered_summary: list[dict[str, str]] = []

    if inp.enable_filters and pool:
        indi_int = {int(k): v for k, v in inp.indications_by_case.items()}
        top_ind = build_drug_top_indications(set(inp.drug_case_ids), indi_int)
        umls = (
            ctx.umls_index
            if ctx.umls_index is not None
            else get_umls_index(settings.umls_data_dir)
        )
        kept: list[dict[str, Any]] = []
        for s in pool:
            ev_pt = str(s["event"]).lower()
            ev_syns = (
                umls.pt_synonyms(ev_pt, limit=12)
                if (umls.available and len(kept) < max(inp.triage_pool_size * 2, 60))
                else []
            )
            drop_reason, ind_frac = classify_stage_a_candidate(
                event=ev_pt,
                pair_case_ids=set(inp.pair_case_ids.get(ev_pt, [])),
                indications_by_case=indi_int,
                drug_top_indications=top_ind,
                event_synonyms=ev_syns,
                indication_overlap_max=inp.indication_overlap_max,
                filter_product_issues=inp.filter_product_issues,
                filter_progression=inp.filter_progression,
                filter_indication=inp.filter_indication,
            )
            s_copy = dict(s)
            s_copy["indication_overlap"] = ind_frac
            if drop_reason:
                filtered_summary.append({"event": ev_pt, "reason": drop_reason})
            else:
                kept.append(s_copy)
        if filtered_summary and ctx.gateway is not None:
            ctx.gateway._audit(
                ctx.run_id,
                f"stage_a_filter:{d_up}",
                "stage_a_filter",
                f"top_ind={[x[0] for x in top_ind[:3]]}",
                as_of,
                len(kept),
                len(filtered_summary),
                "; ".join(f"{f['event']}={f['reason']}" for f in filtered_summary[:8]),
            )
        if kept or not pool:
            pool = kept

    if inp.priority_order == "a_then_ic025":
        pool = sorted(
            pool,
            key=lambda x: (
                int(x.get("counts", {}).get("a", 0)),
                float(x.get("ic025") or -999.0),
            ),
            reverse=True,
        )
    return StageAFilterOutput(drug=d_up, kept_signals=pool, filtered=filtered_summary)


__all__ = ["StageAFilterInput", "StageAFilterOutput", "run_stage_a_filter"]
