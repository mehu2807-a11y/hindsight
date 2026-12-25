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


__all__ = ["Positive", "load_reference_set", "post_cutoff_positives"]
