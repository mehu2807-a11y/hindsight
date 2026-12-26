"""Exact workload funnel computation from stored runs and dossiers.

Every alert in ``alerts_found`` lands in exactly one mutually exclusive bucket:
  already_labeled + dismissed + monitored + sent_to_human + failed + not_reviewed_budget_cap
  == alerts_found

Neither ``failed`` nor ``not_reviewed_budget_cap`` is ever counted as work saved.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

FAILED_DECISIONS = frozenset({"SKEPTIC_FAILED", "ADVOCATE_FAILED", "JUDGE_FAILED"})
SENT_TO_HUMAN_DECISIONS = frozenset({"INVESTIGATE", "NEEDS_HUMAN"})


def _dismiss_reason_for_dossier(dossier: dict[str, Any]) -> str:
    if bool(dossier.get("override_attempt")):
        return "commitment_override"
    judge = dossier.get("judge")
    if isinstance(judge, dict):
        err_t = str(judge.get("error_type") or "").strip()
        if err_t:
            return f"judge_dismiss:{err_t}"
        reasons = judge.get("reasons")
        if isinstance(reasons, list) and reasons:
            first = reasons[0]
            if isinstance(first, dict) and str(first.get("reason") or "").strip():
                txt = str(first["reason"]).strip().lower()
                if "indication" in txt:
                    return "confounding_by_indication"
                if "duplicate" in txt:
                    return "duplicate_reports"
                if "stimulated" in txt or "notoriety" in txt:
                    return "stimulated_reporting"
                if "label" in txt or "known" in txt:
                    return "already_known_or_labeled"
    return "judge_dismiss"


def compute_run_funnel(
    run_record: dict[str, Any],
    *,
    dossiers_override: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compute a mutually exclusive workload funnel for one stored run."""
    run_id = str(run_record.get("run_id") or "")
    raw_res = run_record.get("result")
    res: dict[str, Any] = raw_res if isinstance(raw_res, dict) else {}
    dossiers: list[dict[str, Any]] = (
        list(dossiers_override)
        if dossiers_override is not None
        else [d for d in (res.get("dossiers") or []) if isinstance(d, dict)]
    )

    already_labeled = 0
    dismissed = 0
    monitored = 0
    sent_to_human = 0
    failed = 0
    dismissed_by_reason: Counter[str] = Counter()

    raw_stage_a = res.get("stage_a_dismissed_by_reason")
    if isinstance(raw_stage_a, dict):
        for k, v in raw_stage_a.items():
            cnt = max(0, int(v or 0))
            if cnt > 0:
                reason_key = f"stage_a:{k}"
                dismissed_by_reason[reason_key] += cnt
                dismissed += cnt

    for d in dossiers:
        dec = str(d.get("decision") or "").strip().upper()
        if dec == "ALREADY_LABELED":
            already_labeled += 1
        elif dec == "DISMISS":
            dismissed += 1
            dismissed_by_reason[_dismiss_reason_for_dossier(d)] += 1
        elif dec in SENT_TO_HUMAN_DECISIONS:
            sent_to_human += 1
        elif dec in FAILED_DECISIONS:
            failed += 1
        else:
            monitored += 1

    has_budget_cap = "not_reviewed_budget_cap" in res
    not_reviewed_budget_cap = max(0, int(res.get("not_reviewed_budget_cap") or 0))
    alerts_found = (
        already_labeled
        + dismissed
        + monitored
        + sent_to_human
        + failed
        + not_reviewed_budget_cap
    )
    recorded_alerts = res.get("alerts_found_total")
    sum_matches = (recorded_alerts is None) or (int(recorded_alerts) == alerts_found)

    work_saved = already_labeled + dismissed
    return {
        "run_id": run_id,
        "arm": str(run_record.get("arm") or res.get("arm") or ""),
        "as_of": str(run_record.get("as_of") or res.get("as_of") or ""),
        "status": str(run_record.get("status") or res.get("status") or ""),
        "alerts_found": alerts_found,
        "already_labeled": already_labeled,
        "dismissed": dismissed,
        "dismissed_by_reason": dict(sorted(dismissed_by_reason.items())),
        "monitored": monitored,
        "sent_to_human": sent_to_human,
        "failed": failed,
        "not_reviewed_budget_cap": not_reviewed_budget_cap,
        "work_saved_count": work_saved,
        "work_saved_note": (
            "work_saved_count counts only already_labeled + dismissed. "
            "failed and not_reviewed_budget_cap are NEVER counted as work saved."
        ),
        "budget_cap_recorded": has_budget_cap,
        "invariant_ok": sum_matches,
    }


def aggregate_funnels(funnels: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate workload funnels across multiple runs preserving the exact sum invariant."""
    dismissed_by_reason: Counter[str] = Counter()
    totals = {
        "already_labeled": 0,
        "dismissed": 0,
        "monitored": 0,
        "sent_to_human": 0,
        "failed": 0,
        "not_reviewed_budget_cap": 0,
        "alerts_found": 0,
        "work_saved_count": 0,
    }
    run_ids: list[str] = []
    for f in funnels:
        rid = str(f.get("run_id") or "")
        if rid:
            run_ids.append(rid)
        for key in totals:
            totals[key] += int(f.get(key) or 0)
        for rk, rv in (f.get("dismissed_by_reason") or {}).items():
            dismissed_by_reason[str(rk)] += int(rv or 0)
    recomputed = (
        totals["already_labeled"]
        + totals["dismissed"]
        + totals["monitored"]
        + totals["sent_to_human"]
        + totals["failed"]
        + totals["not_reviewed_budget_cap"]
    )
    return {
        "run_count": len(funnels),
        "run_ids": run_ids,
        **totals,
        "dismissed_by_reason": dict(sorted(dismissed_by_reason.items())),
        "work_saved_note": (
            "work_saved_count counts only already_labeled + dismissed. "
            "failed and not_reviewed_budget_cap are NEVER counted as work saved."
        ),
        "invariant_ok": recomputed == totals["alerts_found"],
        "runs": funnels,
    }


__all__ = ["aggregate_funnels", "compute_run_funnel"]
