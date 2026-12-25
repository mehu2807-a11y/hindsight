"""Time utilities for the time lock: quarter ends, parsing, as_of handling."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterator


def parse_date(value: str) -> dt.date:
    return dt.date.fromisoformat(value)


def format_date(d: dt.date | dt.datetime) -> str:
    if isinstance(d, dt.datetime):
        d = d.date()
    return d.isoformat()


def last_day_of_month(year: int, month: int) -> int:
    if month == 12:
        next_first = dt.date(year + 1, 1, 1)
    else:
        next_first = dt.date(year, month + 1, 1)
    prev = next_first - dt.timedelta(days=1)
    return prev.day


def quarter_end_date(year: int, month: int) -> dt.date:
    return dt.date(year, month, last_day_of_month(year, month))


def is_quarter_end(d: dt.date) -> bool:
    if d.month not in (3, 6, 9, 12):
        return False
    return d.day == last_day_of_month(d.year, d.month)


def quarter_ends(start: dt.date, end: dt.date) -> list[dt.date]:
    """All quarter ends (Mar 31, Jun 30, Sep 30, Dec 31) in [start, end]."""
    return list(iter_quarters(start, end))


def add_quarters(d: dt.date, n: int) -> dt.date:
    total_months = d.year * 12 + (d.month - 1) + n * 3
    y = total_months // 12
    m = total_months % 12 + 1
    day = min(d.day, last_day_of_month(y, m))
    return dt.date(y, m, day)


def next_quarter_end(d: dt.date) -> dt.date:
    """Return d if it is already a quarter end, otherwise the next quarter end after d."""
    if is_quarter_end(d):
        return d
    for qm in (3, 6, 9, 12):
        q_date = quarter_end_date(d.year, qm)
        if q_date >= d:
            return q_date
    return quarter_end_date(d.year + 1, 3)


def date_to_quarter(d: dt.date) -> str:
    """Format a date as YYYYQ1..YYYYQ4."""
    q = (d.month - 1) // 3 + 1
    return f"{d.year}Q{q}"


def iter_quarters(start: dt.date, end: dt.date) -> Iterator[dt.date]:
    """Yield quarter-end dates from start to end inclusive."""
    cur = next_quarter_end(start)
    while cur <= end:
        yield cur
        if cur.month == 12:
            cur = quarter_end_date(cur.year + 1, 3)
        else:
            cur = quarter_end_date(cur.year, cur.month + 3)


__all__ = [
    "parse_date",
    "format_date",
    "last_day_of_month",
    "quarter_end_date",
    "is_quarter_end",
    "quarter_ends",
    "add_quarters",
    "next_quarter_end",
    "date_to_quarter",
    "iter_quarters",
]
