"""Pipeline step: execute requested/all/random time-locked falsification tests."""

from __future__ import annotations

import random
from typing import Any

from pydantic import BaseModel, Field

from hindsight.pipeline.context import StepContext
from hindsight.pipeline.registry import step

ALL_FALSIFICATION_TESTS: tuple[str, ...] = (
    "indication_matched_prr",
    "exclude_cosuspect",
    "reporter_stratified",
    "dechallenge_rechallenge",
    "time_to_onset",
    "duplicate_robust",
    "stimulated_reporting",
)


class FalsifyStepInput(BaseModel):
    drug: str
    event: str
    as_of: str = ""
    lag_days: int = 90
    mode: str = "agent"  # agent, all, rand
    requests: list[dict[str, Any]] = Field(default_factory=list)
    rand_test_budget: int = 3
    rand_seed: int = 42
    max_requests: int = 3
    cases: list[dict[str, Any]] = Field(default_factory=list)
    drug_rows: list[dict[str, Any]] = Field(default_factory=list)
    reac_rows: list[dict[str, Any]] = Field(default_factory=list)
    indi_rows: list[dict[str, Any]] = Field(default_factory=list)
    ther_rows: list[dict[str, Any]] = Field(default_factory=list)
    target_aliases: list[str] = Field(default_factory=list)
    features: dict[str, Any] = Field(default_factory=dict)
    pubmed_records: list[dict[str, Any]] = Field(default_factory=list)


class FalsifyStepOutput(BaseModel):
    drug: str
    event: str
    test_results: list[dict[str, Any]] = Field(default_factory=list)


def _select_requests(inp: FalsifyStepInput, as_of: str) -> list[dict[str, Any]]:
    if inp.mode == "all":
        return [{"test_name": t, "params": {}} for t in ALL_FALSIFICATION_TESTS]
    if inp.mode == "rand":
        rng = random.Random(f"{inp.rand_seed}:{as_of}:{inp.drug.upper()}:{inp.event.lower()}")
        k = min(len(ALL_FALSIFICATION_TESTS), max(0, inp.rand_test_budget))
        return [
            {"test_name": t, "params": {}}
            for t in rng.sample(list(ALL_FALSIFICATION_TESTS), k=k)
        ]
    return [r for r in inp.requests if isinstance(r, dict)][: max(0, inp.max_requests)]


@step(name="falsify", version="1")
def run_falsify(ctx: StepContext, inp: FalsifyStepInput) -> FalsifyStepOutput:
    """Run selected time-locked falsification tests strictly through the gateway."""
    as_of = inp.as_of or ctx.as_of
    d_up = inp.drug.upper()
    ev_low = inp.event.lower()
    aliases = {d_up, *(a.upper() for a in inp.target_aliases)}
    gw = ctx.ensure_gateway()
    chosen = _select_requests(inp, as_of)
    results: list[dict[str, Any]] = []

    for idx, req in enumerate(chosen, start=1):
        tname = str(req.get("test_name") or "").strip()
        params = dict(req.get("params") or {})
        step_lbl = f"falsify_{inp.mode}_{idx}:{d_up}:{ev_low}"
        try:
            if tname == "indication_matched_prr":
                ind_val = str(params.get("indication") or "")
                if not ind_val:
                    for ir in inp.indi_rows:
                        ipt = str(ir.get("indi_pt") or "").strip()
                        if ipt:
                            ind_val = ipt
                            break
                resp = gw.indication_matched_prr(
                    ctx.run_id, step_lbl, as_of, drug=d_up, event=ev_low,
                    indication=ind_val, cases=inp.cases, drug_rows=inp.drug_rows,
                    reac_rows=inp.reac_rows, indi_rows=inp.indi_rows,
                    target_aliases=aliases, lag_days=inp.lag_days,
                )
            elif tname == "exclude_cosuspect":
                co_val = str(params.get("cosuspect_drug") or "")
                if not co_val:
                    top_co = inp.features.get("top_co_suspects") or []
                    if top_co and isinstance(top_co[0], dict):
                        co_val = str(top_co[0].get("drug") or "")
                resp = gw.exclude_cosuspect(
                    ctx.run_id, step_lbl, as_of, drug=d_up, event=ev_low,
                    cosuspect_drug=co_val, cases=inp.cases, drug_rows=inp.drug_rows,
                    reac_rows=inp.reac_rows, target_aliases=aliases, lag_days=inp.lag_days,
                )
            elif tname == "reporter_stratified":
                resp = gw.reporter_stratified(
                    ctx.run_id, step_lbl, as_of, drug=d_up, event=ev_low,
                    cases=inp.cases, drug_rows=inp.drug_rows, reac_rows=inp.reac_rows,
                    target_aliases=aliases, lag_days=inp.lag_days,
                )
            elif tname == "dechallenge_rechallenge":
                resp = gw.dechallenge_rechallenge(
                    ctx.run_id, step_lbl, as_of, drug=d_up, event=ev_low,
                    cases=inp.cases, drug_rows=inp.drug_rows, reac_rows=inp.reac_rows,
                    target_aliases=aliases, lag_days=inp.lag_days,
                )
            elif tname == "time_to_onset":
                resp = gw.time_to_onset(
                    ctx.run_id, step_lbl, as_of, drug=d_up, event=ev_low,
                    cases=inp.cases, drug_rows=inp.drug_rows, reac_rows=inp.reac_rows,
                    ther_rows=inp.ther_rows, target_aliases=aliases, lag_days=inp.lag_days,
                )
            elif tname == "duplicate_robust":
                resp = gw.duplicate_robust(
                    ctx.run_id, step_lbl, as_of, drug=d_up, event=ev_low,
                    cases=inp.cases, drug_rows=inp.drug_rows, reac_rows=inp.reac_rows,
                    target_aliases=aliases, lag_days=inp.lag_days,
                )
            elif tname == "stimulated_reporting":
                resp = gw.stimulated_reporting(
                    ctx.run_id, step_lbl, as_of, drug=d_up, event=ev_low,
                    quarterly_counts=list(inp.features.get("quarterly_counts") or []),
                    pubmed_records=inp.pubmed_records,
                )
            else:
                continue
            if resp.items:
                results.append(resp.items[0])
        except Exception:
            continue

    return FalsifyStepOutput(drug=d_up, event=ev_low, test_results=results)


__all__ = ["ALL_FALSIFICATION_TESTS", "FalsifyStepInput", "FalsifyStepOutput", "run_falsify"]
