"""Reference set: human-approved SrLC positives. Eval package only."""

from __future__ import annotations

import json
import pathlib
from dataclasses import dataclass
from typing import Any

import pyarrow.parquet as pq


@dataclass
class Positive:
    drug: str
    pt_set: list[str]
    section: str
    label_date: str


def load_reference_set(path: str | pathlib.Path) -> list[Positive]:
    """Load human-verified positives from Parquet or JSON."""
    if isinstance(path, str) and path.startswith("["):
        data: list[dict[str, Any]] = json.loads(path)
    else:
        p = pathlib.Path(path)
        if not p.exists():
            return []
        if p.suffix == ".parquet":
            data = pq.read_table(p).to_pylist()
        else:
            data = json.loads(p.read_text(encoding="utf-8"))
    return [
        Positive(
            drug=str(d.get("drug", "")).upper(),
            pt_set=[str(x).lower() for x in (d.get("pt_set") or [])],
            section=str(d.get("section", "")),
            label_date=str(d.get("label_date", "")),
        )
        for d in data
    ]


def post_cutoff_positives(positives: list[Positive], cutoff_date: str) -> list[Positive]:
    """Select SrLC label changes dated strictly after the latest model stated training cutoff."""
    return [p for p in positives if p.label_date and p.label_date > cutoff_date]


def cutoff_split_tag(label_date: str, cutoff_date: str) -> str:
    """Tag a label-change date as pre_cutoff, post_cutoff, or unknown."""
    ld = (label_date or "")[:10]
    cd = (cutoff_date or "")[:10]
    if not ld or not cd:
        return "unknown"
    return "post_cutoff" if ld > cd else "pre_cutoff"


def split_pre_post_cutoff(
    positives: list[Positive], cutoff_date: str
) -> tuple[list[Positive], list[Positive]]:
    """Partition positives into (pre_cutoff, post_cutoff) using the served Judge cutoff."""
    pre: list[Positive] = []
    post: list[Positive] = []
    for p in positives:
        tag = cutoff_split_tag(p.label_date, cutoff_date)
        if tag == "post_cutoff":
            post.append(p)
        elif tag == "pre_cutoff":
            pre.append(p)
    return (pre, post)


def tag_positives_by_cutoff(
    positives: list[Positive], cutoff_date: str
) -> list[dict[str, Any]]:
    """Return positives tagged with pre_cutoff/post_cutoff against the Judge cutoff date."""
    return [
        {
            "drug": p.drug,
            "pt_set": list(p.pt_set),
            "section": p.section,
            "label_date": p.label_date,
            "cutoff_split": cutoff_split_tag(p.label_date, cutoff_date),
            "judge_cutoff_date": cutoff_date[:10],
        }
        for p in positives
    ]


__all__ = [
    "Positive",
    "load_reference_set",
    "post_cutoff_positives",
    "cutoff_split_tag",
    "split_pre_post_cutoff",
    "tag_positives_by_cutoff",
]
