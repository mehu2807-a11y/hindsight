"""Post-run evaluation reveal & human review queue helpers for the read-only API."""

from __future__ import annotations

import pathlib
from typing import Any

from hindsight.data.srlc.extract import (
    build_reference_set_parquet,
    export_candidate_queue,
    load_candidate_queue,
)
from hindsight.data.umls.loader import get_umls_index
from hindsight.eval.reference import load_reference_set
from hindsight.settings import settings


def reveal_label_changes(ref_pq: pathlib.Path, drug_norm: str) -> list[dict[str, Any]]:
    if not ref_pq.exists():
        return []
    out: list[dict[str, Any]] = []
    for pos in load_reference_set(ref_pq):
        if pos.drug == drug_norm:
            out.append({"label_date": pos.label_date, "section": pos.section, "pt_set": pos.pt_set})
    return out


def get_review_candidates(queue_csv: pathlib.Path) -> list[dict[str, Any]]:
    entries = load_candidate_queue(queue_csv)
    return [
        {
            "index": idx,
            "drug": e.drug,
            "event_term": e.event_term,
            "section": e.section,
            "label_date": e.label_date,
            "source_id": e.source_id,
            "underlined_text": e.underlined_text,
            "status": e.status,
        }
        for idx, e in enumerate(entries)
    ]


def decide_review_candidate(
    queue_csv: pathlib.Path,
    ref_pq: pathlib.Path,
    index: int,
    status: str,
    event_term: str | None = None,
) -> int | None:
    entries = load_candidate_queue(queue_csv)
    if index < 0 or index >= len(entries):
        return None
    if event_term is not None and event_term.strip():
        entries[index].event_term = event_term.strip()
    entries[index].status = status
    export_candidate_queue(entries, queue_csv)
    umls_idx = get_umls_index(settings.umls_data_dir)
    return build_reference_set_parquet(queue_csv, ref_pq, umls_index=umls_idx)


__all__ = ["reveal_label_changes", "get_review_candidates", "decide_review_candidate"]
