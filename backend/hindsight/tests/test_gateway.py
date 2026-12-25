"""Time-lock gateway: no future-dated items returned."""

from __future__ import annotations

from hindsight.gateway.time_lock import TimeLockGateway


def test_no_future_dated() -> None:
    gw = TimeLockGateway(":memory:")
    records = [
        {"source_date": "2019-01-01", "_content": "a"},
        {"source_date": "2020-01-01", "_content": "future"},
        {"source_date": "2019-06-01", "_content": "b"},
    ]
    resp = gw.pubmed_records("run1", "step1", "2019-06-30", records)
    dates = [it.get("source_date") for it in resp.items]
    assert "2020-01-01" not in dates
    assert resp.dropped_future == 1


def test_unknown_label_when_none() -> None:
    gw = TimeLockGateway(":memory:")
    resp = gw.label_version("run1", "step1", "2019-01-01", None)
    assert resp.items == []
