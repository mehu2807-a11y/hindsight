"""Journal claim/complete, lease-expiry resume-after-kill, claims-check, and synthetic ban tests."""

from __future__ import annotations

import json
import pathlib
import sys
import time

from sqlalchemy import create_engine

from hindsight.orchestrator.journal import StepJournal

_SCRIPTS_ROOT = pathlib.Path(__file__).resolve().parents[3]
if str(_SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_ROOT))

from scripts import claims_check, demo_kill  # noqa: E402


def test_claim_and_complete() -> None:
    engine = create_engine("sqlite:///:memory:")
    j = StepJournal(engine)
    j.create_run("run1", "2019-01-01", 1000, 10.0)
    h = "abc"
    sid = j.claim_step("run1", "triage", h)
    assert sid is not None
    sid2 = j.claim_step("run1", "triage", h)
    assert sid2 is None
    j.complete_step(sid, '{"ok": true}', 0.01, 100, model_id="fake", tokens=25)
    assert j.step_status("run1", "triage", h) == "completed"


def test_resume_expired_lease() -> None:
    engine = create_engine("sqlite:///:memory:")
    j = StepJournal(engine)
    j.create_run("run1", "2019-01-01", 1000, 10.0)
    j.claim_step("run1", "triage", "abc", lease_seconds=0.0001)
    j.claim_step("run1", "label", "def", lease_seconds=0.0001)
    time.sleep(0.01)
    resumed = j.resume_claimed("run1", lease_seconds=300, step_name="triage", input_hash="abc")
    assert len(resumed) == 1
    assert j.step_status("run1", "label", "def") == "claimed"

    # Verify SQL dossier filtering and total count
    j.save_dossier(
        {"dossier_id": "d1", "drug": "DRUGA", "event": "rash", "decision": "INVESTIGATE"}, "run1"
    )
    j.save_dossier(
        {"dossier_id": "d2", "drug": "DRUGB", "event": "nausea", "decision": "MONITOR"}, "run1"
    )
    rows, total = j.list_dossiers(drug="DRUGA", decision="INVESTIGATE")
    assert total == 1
    assert rows[0]["dossier_id"] == "d1"


def test_demo_kill_resumes_and_avoids_duplicate_llm_calls() -> None:
    summary = demo_kill.run_demo_kill()
    assert summary["step1_status"] == "completed"
    assert summary["step2_status"] == "completed"
    assert summary["step2_attempts"] >= 2
    assert summary["upstream_llm_calls"] == 1
    assert summary["cache_hits"] == 1


def test_claims_check_and_synthetic_ban(tmp_path: pathlib.Path) -> None:
    bad_dir = tmp_path / "results"
    bad_dir.mkdir()
    (bad_dir / "leak.json").write_text('{"source": "synthetic_faers"}', encoding="utf-8")
    errs = claims_check.check_synthetic_ban([bad_dir])
    assert len(errs) == 1

    mpath = tmp_path / "manifest.json"
    mpath.write_text(json.dumps({"arms": {"B3": {"sensitivity": 0.65}}}), encoding="utf-8")
    doc = tmp_path / "README.md"
    doc.write_text("Sensitivity is [manifest:arms.B3.sensitivity=0.65].", encoding="utf-8")
    assert claims_check.check_claims(mpath, [doc]) == []

    doc.write_text("Sensitivity is [manifest:arms.B3.sensitivity=0.99].", encoding="utf-8")
    assert len(claims_check.check_claims(mpath, [doc])) == 1
