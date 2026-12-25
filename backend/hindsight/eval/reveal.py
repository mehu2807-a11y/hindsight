"""Post-run evaluation reveal guard & human review queue helpers for the read-only API."""

from __future__ import annotations

import calendar
import datetime as dt
import pathlib
from typing import Any

from hindsight.data.srlc.extract import (
    CANDIDATE_QUEUE_FILENAME,
    build_reference_set_parquet,
    candidate_queue_path,
    export_candidate_queue,
    load_candidate_queue,
)
from hindsight.data.umls.loader import get_umls_index
from hindsight.eval.reference import load_reference_set
from hindsight.settings import settings


def _add_months(d: dt.date, months: int) -> dt.date:
    total = (d.month - 1) + months
    year = d.year + total // 12
    month = (total % 12) + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return dt.date(year, month, day)


def can_reveal_run(
    *,
    is_sealed: bool,
    as_of: str,
    data_end_date: str,
    horizon_months: int = 24,
) -> tuple[bool, str]:
    """Allow reveal ONLY for sealed runs with T + 24 months <= data_end_date."""
    if not is_sealed:
        return (False, "run_not_sealed")
    if not as_of or not data_end_date:
        return (False, "missing_dates")
    try:
        t_dt = dt.date.fromisoformat(as_of.strip()[:10])
        end_dt = dt.date.fromisoformat(data_end_date.strip()[:10])
    except ValueError:
        return (False, "invalid_date_format")
    window_end = _add_months(t_dt, horizon_months)
    if window_end > end_dt:
        return (False, f"outcome_window_open_until_{window_end.isoformat()}")
    return (True, "allowed")


def reveal_label_changes_checked(
    ref_pq: pathlib.Path,
    drug_norm: str,
    *,
    is_sealed: bool = False,
    as_of: str = "",
    data_end_date: str = "",
) -> tuple[list[dict[str, Any]], str]:
    """Guard ground-truth reveal in one place: sealed run + closed 24-month outcome window."""
    allowed, reason = can_reveal_run(
        is_sealed=is_sealed,
        as_of=as_of,
        data_end_date=data_end_date,
    )
    if not allowed:
        return ([], reason)
    if not ref_pq.exists():
        return ([], "reference_set_missing")
    out: list[dict[str, Any]] = []
    for pos in load_reference_set(ref_pq):
        if pos.drug == drug_norm:
            out.append({"label_date": pos.label_date, "section": pos.section, "pt_set": pos.pt_set})
    return (out, "allowed")


def reveal_label_changes(
    ref_pq: pathlib.Path,
    drug_norm: str,
    *,
    is_sealed: bool = False,
    as_of: str = "",
    data_end_date: str = "",
) -> list[dict[str, Any]]:
    rows, _ = reveal_label_changes_checked(
        ref_pq,
        drug_norm,
        is_sealed=is_sealed,
        as_of=as_of,
        data_end_date=data_end_date,
    )
    return rows


def _candidate_to_dict(idx: int, e: Any) -> dict[str, Any]:
    r1 = str(e.reviewer_1_status or "").strip().lower()
    r2 = str(e.reviewer_2_status or "").strip().lower()
    disagreement = bool(r1 and r2 and r1 != r2)
    return {
        "index": idx,
        "drug": e.drug,
        "term": e.event_term,
        "event_term": e.event_term,
        "section": e.section,
        "label_date": e.label_date,
        "source_id": e.source_id,
        "source_sentence": e.source_sentence or e.underlined_text,
        "source_url": e.source_url,
        "supplement": e.supplement,
        "split": e.split,
        "already_on_prior_label": e.already_on_prior_label or "unknown",
        "window": e.window,
        "underlined_text": e.underlined_text or e.source_sentence,
        "status": e.status,
        "reviewer_1": e.reviewer_1,
        "reviewer_1_status": e.reviewer_1_status,
        "reviewer_2": e.reviewer_2,
        "reviewer_2_status": e.reviewer_2_status,
        "disagreement": disagreement,
    }


def get_review_candidates(queue_csv: pathlib.Path) -> list[dict[str, Any]]:
    entries = load_candidate_queue(queue_csv)
    return [_candidate_to_dict(idx, e) for idx, e in enumerate(entries)]


def get_review_disagreements(queue_csv: pathlib.Path) -> list[dict[str, Any]]:
    return [c for c in get_review_candidates(queue_csv) if c.get("disagreement")]


def decide_review_candidate(
    queue_csv: pathlib.Path,
    ref_pq: pathlib.Path,
    index: int,
    status: str,
    event_term: str | None = None,
    reviewer_slot: int | None = None,
    reviewer_id: str | None = None,
) -> int | None:
    entries = load_candidate_queue(queue_csv)
    if index < 0 or index >= len(entries):
        return None
    entry = entries[index]
    if event_term is not None and event_term.strip():
        entry.event_term = event_term.strip()
    norm_status = status.strip().lower()
    if reviewer_slot == 1:
        entry.reviewer_1 = (reviewer_id or entry.reviewer_1 or "reviewer_1").strip()
        entry.reviewer_1_status = norm_status if norm_status != "pending" else ""
    elif reviewer_slot == 2:
        entry.reviewer_2 = (reviewer_id or entry.reviewer_2 or "reviewer_2").strip()
        entry.reviewer_2_status = norm_status if norm_status != "pending" else ""

    if reviewer_slot in (1, 2):
        r1 = entry.reviewer_1_status.strip().lower()
        r2 = entry.reviewer_2_status.strip().lower()
        if r1 and r2:
            entry.status = r1 if r1 == r2 else "pending"
        elif r1 or r2:
            entry.status = r1 or r2
        else:
            entry.status = "pending"
    else:
        entry.status = norm_status

    export_candidate_queue(entries, queue_csv)
    umls_idx = get_umls_index(settings.umls_data_dir)
    return build_reference_set_parquet(queue_csv, ref_pq, umls_index=umls_idx)


__all__ = [
    "CANDIDATE_QUEUE_FILENAME",
    "can_reveal_run",
    "candidate_queue_path",
    "reveal_label_changes",
    "reveal_label_changes_checked",
    "get_review_candidates",
    "get_review_disagreements",
    "decide_review_candidate",
]
