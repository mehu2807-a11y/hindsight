"""Time-locked self-grading of Judge falsification checks at T+k quarters."""

from __future__ import annotations

import calendar
import datetime as dt
import math
from typing import Any

from hindsight.agents.retrospective import RetrospectiveAgent
from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.memory.store import Lesson, LessonStore


def add_quarters(as_of: str, quarters: int) -> str:
    """Advance an ISO date by k quarters (3*k months), clamping day to month end."""
    base = dt.date.fromisoformat(as_of[:10])
    total_months = (base.month - 1) + (3 * int(quarters))
    year = base.year + total_months // 12
    month = (total_months % 12) + 1
    last_day = calendar.monthrange(year, month)[1]
    day = min(base.day, last_day)
    return dt.date(year, month, day).isoformat()


def _extract_field(obj: dict[str, Any], field_path: str) -> Any:
    cur: Any = obj
    for part in field_path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def _eval_op(observed: float, op: str, expected: float) -> bool:
    if op == ">=":
        return observed >= expected
    if op == ">":
        return observed > expected
    if op == "<=":
        return observed <= expected
    if op == "<":
        return observed < expected
    if op == "==":
        return abs(observed - expected) <= 1e-9
    if op == "!=":
        return abs(observed - expected) > 1e-9
    raise ValueError(f"Unsupported comparison operator: {op}")


def compute_roc_auc(scores: list[float], labels: list[int]) -> float | None:
    """Exact pure-Python ROC-AUC via Mann-Whitney U with average ranks for ties."""
    if len(scores) != len(labels) or not scores:
        return None
    n_pos = sum(1 for y in labels if y == 1)
    n_neg = sum(1 for y in labels if y == 0)
    if n_pos == 0 or n_neg == 0:
        return None
    paired = sorted(zip(scores, labels, strict=True), key=lambda x: x[0])
    rank_sum_pos = 0.0
    i = 0
    n = len(paired)
    while i < n:
        j = i
        while j + 1 < n and paired[j + 1][0] == paired[i][0]:
            j += 1
        avg_rank = 0.5 * ((i + 1) + (j + 1))
        for k in range(i, j + 1):
            if paired[k][1] == 1:
                rank_sum_pos += avg_rank
        i = j + 1
    u_stat = rank_sum_pos - (n_pos * (n_pos + 1)) / 2.0
    return u_stat / (n_pos * n_neg)


def _run_gateway_test(
    *,
    gateway: TimeLockGateway,
    run_id: str,
    step_lbl: str,
    check_name: str,
    target_date: str,
    drug_up: str,
    ev_name: str,
    target_aliases: set[str],
    bundle: dict[str, Any],
    lag_days: int,
    params: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    prms = params or {}
    demo_rows = list(bundle.get("demo", []))
    deleted_ids = set(bundle.get("deleted_caseids", []))
    cases = gateway.faers_cases(
        run_id,
        f"{step_lbl}:cases",
        target_date,
        demo_rows,
        lag_days=lag_days,
        deleted_caseids=deleted_ids,
    ).items
    drug_rows = list(bundle.get("drug", []))
    reac_rows = list(bundle.get("reac", []))
    indi_rows = list(bundle.get("indi", []))
    ther_rows = list(bundle.get("ther", []))

    if check_name == "indication_matched_prr":
        ind_val = str(prms.get("indication") or "")
        if not ind_val:
            for ir in indi_rows:
                ipt = str(ir.get("indi_pt") or "").strip()
                if ipt:
                    ind_val = ipt
                    break
        resp = gateway.indication_matched_prr(
            run_id,
            step_lbl,
            target_date,
            drug=drug_up,
            event=ev_name,
            indication=ind_val,
            cases=cases,
            drug_rows=drug_rows,
            reac_rows=reac_rows,
            indi_rows=indi_rows,
            target_aliases=target_aliases,
            lag_days=lag_days,
        )
    elif check_name == "exclude_cosuspect":
        resp = gateway.exclude_cosuspect(
            run_id,
            step_lbl,
            target_date,
            drug=drug_up,
            event=ev_name,
            cosuspect_drug=str(prms.get("cosuspect_drug") or ""),
            cases=cases,
            drug_rows=drug_rows,
            reac_rows=reac_rows,
            target_aliases=target_aliases,
            lag_days=lag_days,
        )
    elif check_name == "reporter_stratified":
        resp = gateway.reporter_stratified(
            run_id,
            step_lbl,
            target_date,
            drug=drug_up,
            event=ev_name,
            cases=cases,
            drug_rows=drug_rows,
            reac_rows=reac_rows,
            target_aliases=target_aliases,
            lag_days=lag_days,
        )
    elif check_name == "dechallenge_rechallenge":
        resp = gateway.dechallenge_rechallenge(
            run_id,
            step_lbl,
            target_date,
            drug=drug_up,
            event=ev_name,
            cases=cases,
            drug_rows=drug_rows,
            reac_rows=reac_rows,
            target_aliases=target_aliases,
            lag_days=lag_days,
        )
    elif check_name == "time_to_onset":
        resp = gateway.time_to_onset(
            run_id,
            step_lbl,
            target_date,
            drug=drug_up,
            event=ev_name,
            cases=cases,
            drug_rows=drug_rows,
            reac_rows=reac_rows,
            ther_rows=ther_rows,
            target_aliases=target_aliases,
            lag_days=lag_days,
        )
    elif check_name == "duplicate_robust":
        resp = gateway.duplicate_robust(
            run_id,
            step_lbl,
            target_date,
            drug=drug_up,
            event=ev_name,
            cases=cases,
            drug_rows=drug_rows,
            reac_rows=reac_rows,
            target_aliases=target_aliases,
            lag_days=lag_days,
        )
    elif check_name == "stimulated_reporting":
        q_counts = list(bundle.get("quarterly_counts") or [])
        pm_recs = list(bundle.get("pubmed_records") or [])
        resp = gateway.stimulated_reporting(
            run_id,
            step_lbl,
            target_date,
            drug=drug_up,
            event=ev_name,
            quarterly_counts=q_counts,
            pubmed_records=pm_recs,
        )
    else:
        return None
    return resp.items[0] if resp.items else None


def grade_prediction_checks(
    *,
    predictions: list[dict[str, Any]],
    gateway: TimeLockGateway,
    eval_as_of: str,
    faers_bundle: dict[str, Any] | None = None,
    faers_bundles_by_date: dict[str, dict[str, Any]] | None = None,
    lag_days: int = 90,
    run_id: str = "self_grade",
    lesson_store: LessonStore | None = None,
    retro_agent: RetrospectiveAgent | None = None,
) -> tuple[list[dict[str, Any]], list[Lesson]]:
    """Grade each prediction check at T+k using only data <= T+k (<= eval_as_of)."""
    eval_cut = eval_as_of[:10]
    graded: list[dict[str, Any]] = []
    for p_idx, pred in enumerate(predictions):
        d_up = str(pred.get("drug") or "").upper()
        ev_low = str(pred.get("event") or "").lower()
        origin = str(pred.get("as_of") or "")[:10]
        d_cls = str(pred.get("drug_class") or "")
        aliases = {d_up, *(str(a).upper() for a in (pred.get("drug_aliases") or []))}
        later_lbl = pred.get("later_label_change")
        checks = list(pred.get("checks") or [])[:3]
        for c_idx, chk in enumerate(checks):
            chk_name = str(chk.get("check") or "").strip()
            field = str(chk.get("field") or "").strip()
            op = str(chk.get("op") or "").strip()
            expected = float(chk.get("value", 0.0))
            hq = int(chk.get("horizon_quarters", 1))
            agent = str(chk.get("agent") or pred.get("agent") or "judge")
            target_dt = add_quarters(origin, hq) if origin else ""
            base_row: dict[str, Any] = {
                "drug": d_up,
                "event": ev_low,
                "drug_class": d_cls,
                "origin_as_of": origin,
                "target_date": target_dt,
                "horizon_quarters": hq,
                "agent": agent,
                "check": chk_name,
                "field": field,
                "op": op,
                "expected_value": expected,
                "observed_value": None,
                "evidence_id": "",
                "later_label_change": later_lbl,
            }
            if not target_dt or target_dt > eval_cut:
                graded.append(
                    {
                        **base_row,
                        "outcome": "NOT_EVALUABLE",
                        "reason": "horizon_not_elapsed",
                    }
                )
                continue
            bundle = (
                (faers_bundles_by_date or {}).get(target_dt)
                if faers_bundles_by_date is not None
                else faers_bundle
            ) or {}
            res = _run_gateway_test(
                gateway=gateway,
                run_id=run_id,
                step_lbl=f"self_grade:{p_idx}:{c_idx}:{chk_name}",
                check_name=chk_name,
                target_date=target_dt,
                drug_up=d_up,
                ev_name=ev_low,
                target_aliases=aliases,
                bundle=bundle,
                lag_days=lag_days,
                params=chk.get("params") if isinstance(chk.get("params"), dict) else None,
            )
            if not res:
                graded.append(
                    {**base_row, "outcome": "NOT_EVALUABLE", "reason": "no_test_result"}
                )
                continue
            obs = _extract_field(res, field)
            eid = str(res.get("evidence_id") or "")
            if obs is None or isinstance(obs, bool):
                graded.append(
                    {
                        **base_row,
                        "evidence_id": eid,
                        "outcome": "NOT_EVALUABLE",
                        "reason": "missing_field",
                    }
                )
                continue
            try:
                obs_f = float(obs)
            except (TypeError, ValueError):
                graded.append(
                    {
                        **base_row,
                        "evidence_id": eid,
                        "outcome": "NOT_EVALUABLE",
                        "reason": "non_numeric_field",
                    }
                )
                continue
            if not math.isfinite(obs_f):
                graded.append(
                    {
                        **base_row,
                        "evidence_id": eid,
                        "outcome": "NOT_EVALUABLE",
                        "reason": "non_finite_field",
                    }
                )
                continue
            outcome = "HIT" if _eval_op(obs_f, op, expected) else "MISS"
            graded.append(
                {
                    **base_row,
                    "observed_value": round(obs_f, 6),
                    "evidence_id": eid,
                    "outcome": outcome,
                    "reason": "",
                }
            )

    lessons_written: list[Lesson] = []
    if lesson_store is not None:
        misses = [r for r in graded if r.get("outcome") == "MISS"]
        if misses:
            if retro_agent is not None:
                lessons_written = retro_agent.record_self_grade_misses(
                    lesson_store=lesson_store, miss_rows=misses
                )
            else:
                by_dt: dict[str, list[dict[str, Any]]] = {}
                for row in misses:
                    td = str(row["target_date"])
                    by_dt.setdefault(td, []).append(
                        {
                            "text": (
                                f"Self-grade MISS on {row['check']}.{row['field']}: "
                                f"predicted {row['op']} {row['expected_value']}, "
                                f"observed {row['observed_value']} at {td}."
                            )[:280],
                            "drug_class": str(row.get("drug_class") or ""),
                            "tags": [str(row["check"]), "self_grade_miss"],
                            "evidence_ids": [str(row["evidence_id"])]
                            if row.get("evidence_id")
                            else [],
                        }
                    )
                for td in sorted(by_dt):
                    lessons_written.extend(
                        lesson_store.add_lessons(by_dt[td], source_date=td, max_per_batch=5)
                    )
    return (graded, lessons_written)


def _bucket_stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    hits = sum(1 for r in rows if r.get("outcome") == "HIT")
    misses = sum(1 for r in rows if r.get("outcome") == "MISS")
    ne = sum(1 for r in rows if r.get("outcome") == "NOT_EVALUABLE")
    denom = hits + misses
    return {
        "HIT": hits,
        "MISS": misses,
        "NOT_EVALUABLE": ne,
        "hit_rate": round(hits / denom, 4) if denom else None,
    }


def summarize_self_grades(
    graded_rows: list[dict[str, Any]],
    outcome_by_pair: dict[tuple[str, str], int] | None = None,
) -> dict[str, Any]:
    """Aggregate HIT/MISS/NOT_EVALUABLE, hit rate by agent & test type, and dev ROC-AUC."""
    by_agent_rows: dict[str, list[dict[str, Any]]] = {}
    by_test_rows: dict[str, list[dict[str, Any]]] = {}
    pair_hits: dict[tuple[str, str], list[int]] = {}
    pair_labels: dict[tuple[str, str], int] = {}

    for row in graded_rows:
        by_agent_rows.setdefault(str(row.get("agent") or "judge"), []).append(row)
        by_test_rows.setdefault(str(row.get("check") or "unknown"), []).append(row)
        pair = (str(row.get("drug") or "").upper(), str(row.get("event") or "").lower())
        outcome = str(row.get("outcome") or "")
        if outcome in ("HIT", "MISS"):
            pair_hits.setdefault(pair, []).append(1 if outcome == "HIT" else 0)
        if outcome_by_pair and pair in outcome_by_pair:
            pair_labels[pair] = int(outcome_by_pair[pair])
        elif row.get("later_label_change") is not None:
            pair_labels[pair] = int(bool(row["later_label_change"]))

    auc_scores: list[float] = []
    auc_labels: list[int] = []
    for pair, hit_list in sorted(pair_hits.items()):
        if pair in pair_labels and hit_list:
            auc_scores.append(sum(hit_list) / len(hit_list))
            auc_labels.append(pair_labels[pair])
    auc = compute_roc_auc(auc_scores, auc_labels)

    return {
        "overall": _bucket_stats(graded_rows),
        "by_agent": {k: _bucket_stats(v) for k, v in sorted(by_agent_rows.items())},
        "by_test_type": {k: _bucket_stats(v) for k, v in sorted(by_test_rows.items())},
        "auc_hit_rate_vs_label_change": round(auc, 4) if auc is not None else None,
        "auc_n_pairs": len(auc_scores),
    }


__all__ = [
    "add_quarters",
    "compute_roc_auc",
    "grade_prediction_checks",
    "summarize_self_grades",
]
