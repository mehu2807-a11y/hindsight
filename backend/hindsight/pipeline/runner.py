"""Thin (<90-line) DAG-driven SQL-walled replay entry point over AsOfView + step registry."""

from __future__ import annotations

from typing import Any

from hindsight.core.ids import run_id as new_run_id
from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.llm.adapters import FakeAdapter
from hindsight.llm.gateway import ModelGateway
from hindsight.pipeline.context import StepContext
from hindsight.pipeline.dag import load_pipeline_dag
from hindsight.pipeline.registry import get_step
from hindsight.pipeline.steps import register_all_steps
from hindsight.provenance.merkle import compute_merkle_root
from hindsight.provenance.receipts import build_receipt, step_content_key
from hindsight.timelock.view import AsOfView


def replay_dag(
    *,
    view: AsOfView,
    drug_set: list[str],
    arm: str = "B1",
    alert_budget_k: int = 10,
    config_sha256: str = "",
    gateway: TimeLockGateway | None = None,
    model_gateway: ModelGateway | None = None,
    run_id: str = "",
    a_min: int = 1,
) -> dict[str, Any]:
    """Execute a declared YAML pipeline DAG strictly over a SQL-enforced AsOfView."""
    register_all_steps()
    dag = load_pipeline_dag(arm)
    rid = run_id or new_run_id()
    gw = gateway or TimeLockGateway(":memory:")
    mg = model_gateway or ModelGateway(adapter=FakeAdapter())
    ctx = StepContext(
        run_id=rid,
        as_of=view.as_of,
        lag_days=view.lag_days,
        arm=dag.arm,
        config_sha256=config_sha256,
        gateway=gw,
        view=view,
        model_gateway=mg,
    )
    receipts: list[dict[str, Any]] = []

    def _exec(name: str, payload: dict[str, Any]) -> Any:
        spec = get_step(name)
        skey = step_content_key(
            step_name=name,
            step_version=spec.version,
            inp=payload,
            config_sha256=config_sha256,
        )
        out = spec.execute(ctx, payload)
        rcp = build_receipt(
            step_name=name,
            step_version=spec.version,
            step_key=skey,
            as_of=view.as_of,
            config_sha256=config_sha256,
        )
        receipts.append(rcp.model_dump())
        return out

    cv = _exec("case_view", {"as_of": view.as_of, "lag_days": view.lag_days})
    pids = [int(c["primaryid"]) for c in cv.cases if c.get("primaryid") is not None]
    mn = _exec(
        "miner",
        {
            "as_of": view.as_of,
            "drug_set": drug_set,
            "cases": cv.cases,
            "drug_rows": view.drug(pids),
            "reac_rows": view.reactions(pids),
            "a_min": a_min,
        },
    )
    dossiers: list[dict[str, Any]] = []
    if dag.has_node("rank"):
        for d in drug_set:
            d_up = d.upper()
            sigs = mn.signals_by_drug.get(d_up, [])
            rk = _exec(
                "rank",
                {
                    "drug": d_up,
                    "as_of": view.as_of,
                    "arm": dag.arm,
                    "signals": sigs,
                    "alert_budget_k": alert_budget_k,
                },
            )
            dossiers.extend(rk.dossiers)
    leaf_hashes = [str(r["receipt_hash"]) for r in receipts]
    return {
        "run_id": rid,
        "arm": dag.arm,
        "as_of": view.as_of,
        "dropped_future_second_line": view.dropped_future_second_line,
        "dossiers": dossiers,
        "receipts": receipts,
        "merkle_root": compute_merkle_root(leaf_hashes),
        "llm_calls": mg.stats.total_calls,
    }


__all__ = ["replay_dag"]
