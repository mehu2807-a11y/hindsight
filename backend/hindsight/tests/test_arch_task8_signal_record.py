"""Task 8 tests: signal record JSON and Markdown export."""

from __future__ import annotations

import hashlib
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from hindsight.api import app as api_app_mod
from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.orchestrator.journal import StepJournal
from hindsight.provenance.signal_record import DRAFT_BANNER

REQUIRED_KEYS = {
    "signal_id",
    "drug",
    "event",
    "detection_date",
    "as_of",
    "source",
    "priority",
    "statistics",
    "evidence",
    "tests_run",
    "ai_recommendation",
    "human_decision",
    "rationale",
    "reviewer",
    "closure_reason",
    "config_sha256",
    "merkle_root",
}


def test_signal_record_draft_and_reviewed(
    tmp_path: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "sr.db"  # type: ignore[operator]
    gw_path = tmp_path / "gw.db"  # type: ignore[operator]
    journal = StepJournal(create_engine(f"sqlite:///{db_path}"))
    gw = TimeLockGateway(str(gw_path))
    monkeypatch.setattr(api_app_mod, "get_journal", lambda: journal)
    monkeypatch.setattr(api_app_mod, "get_gateway", lambda: gw)
    tok = "rev-token-secret-xyz"
    tok_hash = hashlib.sha256(tok.encode("utf-8")).hexdigest()
    monkeypatch.setenv("REVIEWER_TOKEN_HASHES", json.dumps({"reviewer_alpha": tok_hash}))

    journal.create_run(
        "run_sr_1",
        as_of="2018-06-30",
        budget_tokens=100000,
        budget_cost_usd=1.0,
        arm="B3F",
        lag_days=90,
        config_sha256="cfg_sha_test_123",
    )
    eid = gw.store_computed_evidence(
        "run_sr_1", "stats", "stats:DRUGX:nausea", "2018-06-30", {"prr": 3.2, "a": 12}
    )
    journal.finish_run("run_sr_1", "completed", {"merkle_root": "abc123merkle"})
    journal.save_dossier(
        {
            "dossier_id": "dos_sr_1",
            "run_id": "run_sr_1",
            "drug": "DRUGX",
            "event": "nausea",
            "as_of": "2018-06-30",
            "decision": "INVESTIGATE",
            "verdict_raw": "INVESTIGATE",
            "verdict_enforced": "MONITOR",
            "override_attempt": True,
            "enforced_cap": "MONITOR",
            "confidence": "medium",
            "priority_score": [2, 2, 1.4, 12],
            "stats": {
                "counts": {"a": 12, "b": 40, "c": 100, "d": 5000},
                "prr": 3.2,
                "ic025": 1.4,
            },
            "evidence_ids": [eid],
            "falsification_tests": [
                {"test_name": "duplicate_robust", "status": "EVALUABLE", "evidence_id": eid}
            ],
            "commitments": [],
            "judge": {
                "decision": "MONITOR",
                "confidence": "medium",
                "reasons": [{"reason": "Consistent reporting", "evidence_ids": [eid]}],
            },
        },
        run_id="run_sr_1",
    )
    # Also save an earlier detection for the same drug+event
    journal.save_dossier(
        {
            "dossier_id": "dos_sr_0",
            "run_id": "run_sr_1",
            "drug": "DRUGX",
            "event": "nausea",
            "as_of": "2017-12-31",
            "decision": "MONITOR",
            "confidence": "low",
        },
        run_id="run_sr_1",
    )

    client = TestClient(api_app_mod.app)

    # 1. Draft (no human decision)
    r_json = client.get("/dossiers/dos_sr_1/signal-record?format=json")
    assert r_json.status_code == 200
    rec = r_json.json()
    assert REQUIRED_KEYS.issubset(rec.keys())
    assert rec["review_status"] == DRAFT_BANNER
    assert rec["detection_date"] == "2017-12-31"
    assert rec["as_of"] == "2018-06-30"
    assert rec["config_sha256"] == "cfg_sha_test_123"
    assert rec["merkle_root"] == "abc123merkle"
    assert rec["human_decision"] is None
    assert rec["reviewer"] is None
    assert rec["rationale"] is None
    assert rec["closure_reason"] is None
    assert rec["evidence"][0]["evidence_id"] == eid

    r_md = client.get("/dossiers/dos_sr_1/signal-record?format=md")
    assert r_md.status_code == 200
    md_text = r_md.text
    assert DRAFT_BANNER in md_text
    assert "cfg_sha_test_123" in md_text
    assert "abc123merkle" in md_text
    assert "GVP" not in md_text
    assert "21 CFR Part 11" not in md_text
    assert "GVP" not in r_json.text
    assert "21 CFR Part 11" not in r_json.text

    # 2. After human decision is appended
    post = client.post(
        "/dossiers/dos_sr_1/decisions",
        headers={"X-Reviewer-Token": tok},
        json={
            "agree_or_override": "override",
            "final_decision": "DISMISS",
            "rationale": "Expected background GI rate in oncology cohort.",
        },
    )
    assert post.status_code == 201

    r_json2 = client.get("/dossiers/dos_sr_1/signal-record?format=json")
    assert r_json2.status_code == 200
    rec2 = r_json2.json()
    assert rec2["review_status"] == "REVIEWED"
    assert rec2["reviewer"] == "reviewer_alpha"
    assert rec2["human_decision"] == "DISMISS (override)"
    assert "Expected background GI rate" in rec2["rationale"]
    assert rec2["closure_reason"] == rec2["rationale"]

    r_md2 = client.get("/dossiers/dos_sr_1/signal-record?format=md")
    assert r_md2.status_code == 200
    assert DRAFT_BANNER not in r_md2.text
    assert "reviewer_alpha" in r_md2.text
    assert "DISMISS (override)" in r_md2.text
