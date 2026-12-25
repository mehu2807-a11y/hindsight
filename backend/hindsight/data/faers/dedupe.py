"""As-of de-duplication: as_of_cases(T) returns the highest-caseversion version
whose fda_dt <= T - lag_days, tie-broken by highest primaryid, excluding deleted cases."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from typing import Any

from hindsight.core.models import Case


def parse_fda_dt(value: str | None) -> dt.date | None:
    if not value:
        return None
    v = value.strip()
    for fmt in ("%Y%m%d", "%m/%d/%Y", "%Y-%m-%d", "%d%b%Y"):
        try:
            return dt.datetime.strptime(v, fmt).date()
        except ValueError:
            continue
    return None


def _as_int(value: Any, default: int = 0) -> int:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def as_of_cases(
    cases: Iterable[dict[str, Any]],
    T: dt.date,
    lag_days: int = 0,
    deleted_caseids: set[int] | None = None,
) -> list[Case]:
    """Return, for each caseid, the single version with highest caseversion whose
    fda_dt <= T - lag_days. Tie-break by highest primaryid. Exclude deleted cases."""
    cutoff = T - dt.timedelta(days=lag_days)
    deleted = deleted_caseids or set()

    best: dict[int, dict[str, Any]] = {}
    for row in cases:
        caseid = _as_int(row.get("caseid"), -1)
        if caseid < 0 or caseid in deleted:
            continue
        fda_dt = parse_fda_dt(row.get("fda_dt"))
        if fda_dt is None or fda_dt > cutoff:
            continue
        caseversion = _as_int(row.get("caseversion"), 0)
        primaryid = _as_int(row.get("primaryid"), 0)
        current = best.get(caseid)
        if current is None:
            best[caseid] = row
            continue
        cur_cv = _as_int(current.get("caseversion"), 0)
        cur_pid = _as_int(current.get("primaryid"), 0)
        if caseversion > cur_cv or (caseversion == cur_cv and primaryid > cur_pid):
            best[caseid] = row

    out: list[Case] = []
    for row in best.values():
        out.append(
            Case(
                caseid=_as_int(row.get("caseid")),
                caseversion=_as_int(row.get("caseversion"), 0),
                primaryid=_as_int(row.get("primaryid"), 0),
                fda_dt=row.get("fda_dt"),
                event_dt=row.get("event_dt"),
                sex=row.get("sex"),
                age=row.get("age"),
                occp_cod=row.get("occp_cod"),
                occr_country=row.get("occr_country"),
                rept_cod=row.get("rept_cod"),
                init_fda_dt=row.get("init_fda_dt"),
                i_f_code=row.get("i_f_code"),
            )
        )
    return out


__all__ = ["as_of_cases", "parse_fda_dt"]
