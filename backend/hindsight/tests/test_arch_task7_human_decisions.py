"""Arch Task 7 tests: append-only human decisions, hashed reviewer tokens, immutable AI dossier."""

from __future__ import annotations

import hashlib
import json
import pathlib
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from hindsight.api import app as api_app
from hindsight.orchestrator.journal import StepJournal


def _sha256(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def test_human_decisions_auth_rationale_append_only_and_immutable_ai(
    tmp_path: pathlib.Path, monkeypatch: Any
) -> None:
    engine = create_engine(f"sqlite:///{(tmp_path / 'hd.db').as_posix()}")
    journal = StepJournal(engine)
    journal.save_dossier(
        {
            "dossier_id": "d_001",
            "run_id": "r_001",
            "drug": "DRUGA",
            "event": "syncope",
            "as_of": "2018-06-30",
            "decision": "INVESTIGATE",
            "confidence": "medium",
        },
        run_id="r_001",
    )
    tok_map = {"rev_alice": _sha256("alice-secret"), "rev_bob": _sha256("bob-secret")}
    monkeypatch.setenv("REVIEWER_TOKEN_HASHES", json.dumps(tok_map))
    monkeypatch.setattr(api_app, "get_journal", lambda: journal)

    client = TestClient(api_app.app)
    # 1. No token -> 401
    r_no_tok = client.post(
        "/dossiers/d_001/decisions",
        json={"agree_or_override": "agree", "final_decision": "INVESTIGATE", "rationale": "ok"},
    )
    assert r_no_tok.status_code == 401

    # 2. Empty rationale -> 422
    r_no_rat = client.post(
        "/dossiers/d_001/decisions",
        headers={"X-Reviewer-Token": "alice-secret"},
        json={"agree_or_override": "agree", "final_decision": "INVESTIGATE", "rationale": "   "},
    )
    assert r_no_rat.status_code == 422

    # 3. Valid decision derives reviewer_id strictly from token (ignores forged body field)
    r1 = client.post(
        "/dossiers/d_001/decisions",
        headers={"X-Reviewer-Token": "alice-secret"},
        json={
            "reviewer_id": "spoofed_admin",
            "agree_or_override": "agree",
            "final_decision": "INVESTIGATE",
            "rationale": "Consistent with clinical presentation.",
        },
    )
    assert r1.status_code == 201
    b1 = r1.json()
    assert b1["reviewer_id"] == "rev_alice"
    assert b1["supersedes_id"] is None

    # 4. Change appends a new row superseding row 1; AI decision untouched
    r2 = client.post(
        "/dossiers/d_001/decisions",
        headers={"X-Reviewer-Token": "bob-secret"},
        json={
            "agree_or_override": "override",
            "final_decision": "MONITOR",
            "rationale": "Conflicting indication overlap.",
        },
    )
    assert r2.status_code == 201
    b2 = r2.json()
    assert b2["reviewer_id"] == "rev_bob"
    assert b2["supersedes_id"] == b1["id"]

    hist = client.get("/dossiers/d_001/decisions")
    assert hist.status_code == 200
    assert hist.json()["count"] == 2
    # Original AI dossier is never modified!
    stored = journal.get_dossier("d_001")
    assert stored is not None and stored["decision"] == "INVESTIGATE"
    engine.dispose()
