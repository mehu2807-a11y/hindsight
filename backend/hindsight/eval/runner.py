"""Evaluation runner: runs replays over cohort drugs & dates for all arms and leak controls."""

from __future__ import annotations

import csv
import datetime as dt
import json
import os
import pathlib
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from hindsight.core.ids import input_hash
from hindsight.data.cohort.definitions import replay_dates
from hindsight.eval.leak_probe import probe_known
from hindsight.eval.metrics import evaluate_arm_results
from hindsight.llm.adapters import documented_cutoff_for_model
from hindsight.orchestrator.workflows import EvalConfig, ReplayConfig, Workflow


def derive_eval_run_id(
    *,
    protocol_id: str,
    arm: str,
    drug: str,
    as_of: str,
    config_sha256: str = "",
    model_ids: list[str] | tuple[str, ...] = (),
) -> str:
    """Deterministic run_id so interrupted evaluations resume cleanly from the step journal."""
    norm_models = ",".join(sorted({str(m).strip() for m in model_ids if str(m).strip()}))
    digest = input_hash(
        protocol_id,
        arm.strip().upper(),
        drug.strip().upper(),
        as_of.strip()[:10],
        config_sha256.strip(),
        norm_models,
    )
    return f"eval_{digest[:24]}"


def _write_items_csv(
    csv_path: pathlib.Path,
    replay_records: list[dict[str, Any]],
    positives: list[Any],
    k: int,
) -> None:
    pos_dates: dict[tuple[str, str], str] = {}
    for pos in positives:
        drug = str(getattr(pos, "drug", "") or pos.get("drug", "")).upper()
        lbl_dt = str(getattr(pos, "label_date", "") or pos.get("label_date", ""))[:10]
        for pt in getattr(pos, "pt_set", []) or pos.get("pt_set", []):
            key = (drug, str(pt).lower())
            if lbl_dt and (key not in pos_dates or lbl_dt < pos_dates[key]):
                pos_dates[key] = lbl_dt

    fieldnames = [
        "drug",
        "event",
        "as_of",
        "rank",
        "decision",
        "confidence",
        "ic025",
        "prr",
        "a",
        "label_date",
        "labeled_after_as_of",
        "evidence_count",
    ]
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for rec in replay_records:
            as_of = str(rec.get("as_of", ""))[:10]
            try:
                as_of_dt: dt.date | None = dt.date.fromisoformat(as_of)
            except ValueError:
                as_of_dt = None
            for rank, dos in enumerate(rec.get("dossiers", [])[:k], start=1):
                d_up = str(dos.get("drug", "")).upper()
                ev_low = str(dos.get("event", "")).lower()
                lbl_s = pos_dates.get((d_up, ev_low), "")
                is_pos = False
                if lbl_s and as_of_dt is not None:
                    is_pos = as_of_dt < dt.date.fromisoformat(lbl_s)
                st = dos.get("stats") or {}
                writer.writerow(
                    {
                        "drug": d_up,
                        "event": ev_low,
                        "as_of": as_of,
                        "rank": rank,
                        "decision": str(dos.get("decision", "")),
                        "confidence": str(dos.get("confidence", "")),
                        "ic025": st.get("ic025", ""),
                        "prr": st.get("prr", ""),
                        "a": (st.get("counts") or {}).get("a", ""),
                        "label_date": lbl_s,
                        "labeled_after_as_of": int(is_pos),
                        "evidence_count": len(dos.get("evidence_ids") or []),
                    }
                )


def _build_replay_tasks(
    drugs: list[dict[str, Any]], max_dates: int
) -> list[tuple[str, str, str, str]]:
    tasks: list[tuple[str, str, str, str]] = []
    for idx, drug_info in enumerate(drugs, start=1):
        d_name = str(drug_info.get("ingredient") or drug_info.get("drug") or "").upper()
        masked_id = str(drug_info.get("drug_id") or f"Drug-{idx:02d}")
        d_cls = str(drug_info.get("drug_class") or "")
        app_dt = str(drug_info.get("approval_date") or "2016-01-01")
        dates = drug_info.get("replay_dates") or replay_dates(app_dt, end="2019-12-31")
        if max_dates > 0:
            dates = list(dates)[:max_dates]
        for T in dates:
            tasks.append((d_name, masked_id, d_cls, T))
    return tasks


def _format_replay_record(
    d_name: str, as_of: str, wall_s: float, res: dict[str, Any]
) -> dict[str, Any]:
    ms_res = res.get("model_stats", {}) or {}
    rec_errors = list(res.get("errors") or [])
    ms_err_cnt = int(ms_res.get("errors") or 0)
    if ms_err_cnt > 0 and not rec_errors:
        rec_errors = [f"model_stats.errors={ms_err_cnt}"]
    return {
        "run_id": str(res.get("run_id") or ""),
        "drug": d_name,
        "as_of": as_of,
        "status": str(res.get("status") or "completed"),
        "partial_reason": res.get("partial_reason"),
        "errors": rec_errors,
        "wall_clock_s": wall_s,
        "dossiers": res.get("dossiers", []),
        "model_stats": ms_res,
        "verifier_rejections": res.get("verifier_rejections", 0),
        "served_judge_model": str(res.get("served_judge_model") or ""),
        "role_attempts": dict(res.get("role_attempts") or {}),
        "role_failures": dict(res.get("role_failures") or {}),
        "step_timing_by_role_ms": dict(res.get("step_timing_by_role_ms") or {}),
    }


def _execute_replay_tasks(
    tasks: list[tuple[str, str, str, str]],
    run_one: Callable[[tuple[str, str, str, str]], dict[str, Any]],
    max_workers: int,
) -> list[dict[str, Any]]:
    workers = max(1, int(max_workers or 1))
    if workers <= 1 or len(tasks) <= 1:
        records = [run_one(t) for t in tasks]
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            records = list(pool.map(run_one, tasks))
    # Sort deterministically so parallel output is identical to sequential execution
    records.sort(key=lambda r: (str(r.get("drug", "")), str(r.get("as_of", ""))))
    return records


def run_evaluation(
    workflow: Workflow,
    config: EvalConfig,
    cohort_drugs: list[dict[str, Any]] | None = None,
    faers_bundle: dict[str, Any] | None = None,
    faers_bundles_by_date: dict[str, dict[str, Any]] | None = None,
    reference_positives: list[Any] | None = None,
    labels_by_drug: dict[str, dict[str, Any]] | None = None,
    pubmed_by_pair: dict[tuple[str, str], list[dict[str, Any]]] | None = None,
    label_fetcher: Callable[[str, str], dict[str, Any] | None] | None = None,
    pubmed_fetcher: Callable[[str, str, str], list[dict[str, Any]]] | None = None,
    drug_aliases: dict[str, set[str]] | None = None,
    max_dates: int = 0,
    out_dir: str | pathlib.Path = "results",
    return_replay_records: bool = False,
    replay_overrides: dict[str, Any] | None = None,
    judge_model_id: str | None = None,
    judge_cutoff_date: str | None = None,
    config_sha256: str = "",
    model_ids: list[str] | None = None,
    max_workers: int = 1,
) -> dict[str, Any]:
    """Run replays over every cohort drug and replay date for one arm, then compute metrics."""
    if config.dev_or_test == "test" and not os.environ.get("PROTOCOL_FROZEN_COMMIT"):
        raise RuntimeError(
            "Refusing test-set evaluation: PROTOCOL_FROZEN_COMMIT env var is not set."
        )

    drugs = cohort_drugs or []
    positives = reference_positives or []
    probe_status: dict[tuple[str, str], bool] = {}

    if config.arm.upper() not in ("B0", "B1"):
        for pos in positives:
            d = str(getattr(pos, "drug", "") or pos.get("drug", "")).upper()
            for pt in getattr(pos, "pt_set", []) or pos.get("pt_set", []):
                pt_low = str(pt).lower()
                if pt_low and (d, pt_low) not in probe_status:
                    probe_status[(d, pt_low)] = probe_known(workflow.model_gateway, d, pt_low)

    overrides = dict(replay_overrides or {})
    tasks = _build_replay_tasks(drugs, max_dates=max_dates)

    def _run_one(task: tuple[str, str, str, str]) -> dict[str, Any]:
        d_name, masked_id, d_cls, T = task
        t0 = time.time()
        active_bundle = (
            (faers_bundles_by_date or {}).get(T)
            if faers_bundles_by_date is not None
            else faers_bundle
        )
        det_run_id = derive_eval_run_id(
            protocol_id=config.protocol_id,
            arm=config.arm,
            drug=d_name,
            as_of=T,
            config_sha256=config_sha256,
            model_ids=model_ids or [],
        )
        res = workflow.replay(
            ReplayConfig(
                drug_set=[d_name],
                T=T,
                alert_budget_k=config.alert_budget_k,
                lag_days=config.lag_days,
                arm=config.arm,
                run_id=det_run_id,
                masked_id_map={d_name: masked_id},
                drug_classes={d_name: d_cls} if d_cls else {},
                **overrides,
            ),
            faers_bundle=active_bundle,
            labels_by_drug=labels_by_drug,
            pubmed_by_pair=pubmed_by_pair,
            label_fetcher=label_fetcher,
            pubmed_fetcher=pubmed_fetcher,
            drug_aliases=drug_aliases,
        )
        return _format_replay_record(d_name, T, time.time() - t0, res)

    replay_records = _execute_replay_tasks(tasks, _run_one, max_workers=max_workers)

    resolved_judge_model = judge_model_id or ""
    if not resolved_judge_model and replay_records:
        for rec in replay_records:
            sm = str(rec.get("served_judge_model") or "").strip()
            if sm:
                resolved_judge_model = sm
                break
    resolved_cutoff = judge_cutoff_date or (
        documented_cutoff_for_model(resolved_judge_model) if resolved_judge_model else None
    )
    metrics_dict = evaluate_arm_results(
        arm=config.arm,
        replay_records=replay_records,
        positives=positives,
        probe_known_map=probe_status,
        k=config.alert_budget_k,
        judge_cutoff_date=resolved_cutoff,
    )
    metrics_dict["run_ids"] = [
        str(r.get("run_id") or "") for r in replay_records if r.get("run_id")
    ]
    partial_replays = [
        {
            "run_id": r.get("run_id"),
            "drug": r.get("drug"),
            "as_of": r.get("as_of"),
            "status": r.get("status"),
            "partial_reason": r.get("partial_reason"),
            "errors": r.get("errors", []),
        }
        for r in replay_records
        if str(r.get("status") or "completed") != "completed" or r.get("partial_reason")
    ]
    metrics_dict["partial_replay_count"] = len(partial_replays)
    metrics_dict["partial_replays"] = partial_replays
    metrics_dict["replay_statuses"] = [
        {
            "run_id": r.get("run_id"),
            "drug": r.get("drug"),
            "as_of": r.get("as_of"),
            "status": r.get("status"),
            "partial_reason": r.get("partial_reason"),
            "errors": r.get("errors", []),
        }
        for r in replay_records
    ]
    if partial_replays:
        metrics_dict["status"] = "partial"
        metrics_dict["arm_valid"] = False
        metrics_dict["invalid_reason"] = (
            f"{len(partial_replays)}_partial_replays"
        )
    else:
        metrics_dict["status"] = "completed"
    arm_dir = pathlib.Path(out_dir) / config.protocol_id / config.arm
    arm_dir.mkdir(parents=True, exist_ok=True)
    (arm_dir / "metrics.json").write_text(json.dumps(metrics_dict, indent=2), encoding="utf-8")
    _write_items_csv(arm_dir / "items.csv", replay_records, positives, k=config.alert_budget_k)
    if return_replay_records:
        metrics_dict["_replay_records"] = replay_records
    return metrics_dict


__all__ = ["derive_eval_run_id", "run_evaluation"]
