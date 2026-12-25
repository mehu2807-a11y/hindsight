"""Quarterly time series of 'a' counts per (drug, event) and Poisson CUSUM spike flags."""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from typing import Any

from hindsight.core.time import date_to_quarter
from hindsight.data.faers.dedupe import parse_fda_dt


def quarterly_counts(records: list[dict[str, Any]]) -> dict[tuple[str, str], list[dict[str, Any]]]:
    """records: list of {quarter, drug, event, a}. Returns {(drug, event): [{quarter, a}]}."""
    out: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in records:
        out[(str(r["drug"]), str(r["event"]))].append(
            {"quarter": str(r["quarter"]), "a": int(r.get("a", 0))}
        )
    for key in out:
        out[key].sort(key=lambda x: str(x["quarter"]))
    return dict(out)


def series_from_cases(
    cases: list[dict[str, Any]],
    as_of: str,
) -> list[dict[str, Any]]:
    """Aggregate quarterly counts of 'a' up to as_of from case rows carrying fda_dt."""
    cutoff = dt.date.fromisoformat(as_of)
    counts: dict[str, int] = defaultdict(int)
    for c in cases:
        d = parse_fda_dt(c.get("fda_dt"))
        if d is None or d > cutoff:
            continue
        counts[date_to_quarter(d)] += 1
    return [{"quarter": q, "a": counts[q]} for q in sorted(counts)]


def poisson_cusum_spike(counts: list[int], threshold: float = 3.0) -> bool:
    """One-sided Poisson CUSUM spike detector for stimulated-reporting detection."""
    if len(counts) < 3:
        return False
    baseline = counts[:-1]
    mean = sum(baseline) / len(baseline)
    if mean <= 0:
        return max(counts) >= max(3, int(threshold))
    k = mean + 0.5 * (mean**0.5)
    h = max(threshold, 2.5 * (mean**0.5))
    stat = 0.0
    for x in counts:
        stat = max(0.0, stat + (x - k))
        if stat > h:
            return True
    return False


__all__ = ["quarterly_counts", "series_from_cases", "poisson_cusum_spike"]
