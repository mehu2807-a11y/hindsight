"""Hypothesis property tests: the time lock never returns future-dated data."""

from __future__ import annotations

from datetime import date, timedelta

from hypothesis import given, settings
from hypothesis import strategies as st


@given(
    as_of=st.dates(min_value=date(2012, 1, 1), max_value=date(2020, 12, 31)),
    n_items=st.integers(min_value=0, max_value=50),
)
@settings(max_examples=200)
def test_pubmed_time_lock_no_future(as_of: date, n_items: int) -> None:
    from hindsight.gateway.time_lock import TimeLockGateway

    gw = TimeLockGateway(":memory:")
    records = []
    for i in range(n_items):
        # source_date scattered around as_of, some before, some after
        offset = (i % 7) - 3
        sd = (as_of + timedelta(days=offset)).isoformat()
        records.append({"source_date": sd, "_content": f"item {i}"})
    resp = gw.pubmed_records("run1", "step1", as_of.isoformat(), records)
    as_of_date = date.fromisoformat(as_of.isoformat())
    for it in resp.items:
        item_sd = it.get("source_date")
        if item_sd:
            assert date.fromisoformat(str(item_sd)[:10]) <= as_of_date, (
                f"future-dated item {item_sd} > as_of {as_of}"
            )


@given(
    T=st.dates(min_value=date(2012, 1, 1), max_value=date(2020, 12, 31)),
    lag=st.integers(min_value=0, max_value=90),
)
@settings(max_examples=200)
def test_as_of_cases_time_lock(T: date, lag: int) -> None:
    from hindsight.data.faers.dedupe import as_of_cases, parse_fda_dt

    cutoff = T - timedelta(days=lag)
    cases = []
    for i in range(20):
        # some fda_dt before cutoff, some after
        offset = (i % 5) - 2
        fda = (cutoff + timedelta(days=offset * 30)).strftime("%Y%m%d")
        cases.append({"caseid": i, "caseversion": 1, "primaryid": i, "fda_dt": fda})
    out = as_of_cases(cases, T, lag_days=lag)
    for c in out:
        fda_dt = parse_fda_dt(c.fda_dt)
        assert fda_dt is not None and fda_dt <= cutoff, (
            f"as_of_cases returned case {c.caseid} with fda_dt {fda_dt} > cutoff {cutoff}"
        )


__all__ = ["test_pubmed_time_lock_no_future", "test_as_of_cases_time_lock"]
