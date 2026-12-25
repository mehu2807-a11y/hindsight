"""Tests for multi-date evidence reuse via evidence_seen(evidence_id, as_of)."""

from __future__ import annotations

from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.verifier.check import Verifier


def test_same_evidence_valid_across_multiple_as_of_dates() -> None:
    gw = TimeLockGateway(":memory:")
    rec = {
        "source_id": "pmid:12345",
        "source_date": "2017-02-01",
        "title": "Case report",
        "abstract": "Observed event after therapy.",
        "_content": "PMID:12345 Observed event after therapy.",
    }
    r1 = gw.pubmed_records("run_t1", "lit", "2018-03-31", [dict(rec)])
    r2 = gw.pubmed_records("run_t2", "lit", "2019-06-30", [dict(rec)])
    assert r1.evidence_ids == r2.evidence_ids
    eid = r1.evidence_ids[0]

    v = Verifier(gw)
    v1 = v.verify_claims(
        "run_t1",
        "2018-03-31",
        [{"claim": "reported", "evidence_ids": [eid], "quote": "Observed event"}],
    )
    v2 = v.verify_claims(
        "run_t2",
        "2019-06-30",
        [{"claim": "reported", "evidence_ids": [eid], "quote": "Observed event"}],
    )
    assert v1.passed
    assert v2.passed

    # Unseen date MUST NOT pass as_of equality
    v_unseen = v.verify_claims(
        "run_t3",
        "2017-06-30",
        [{"claim": "reported", "evidence_ids": [eid], "quote": "Observed event"}],
    )
    assert not v_unseen.passed
    gw.close()
