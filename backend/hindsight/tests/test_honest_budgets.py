"""Tests for TASK 3: per-arm budgets, replay status/errors tracking, and partial manifest ban."""

from __future__ import annotations

import json
import pathlib
import sys

from sqlalchemy import create_engine

from hindsight.eval.runner import run_evaluation
from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.llm.adapters import FakeAdapter
from hindsight.llm.gateway import ModelGateway
from hindsight.orchestrator.journal import StepJournal
from hindsight.orchestrator.workflows import EvalConfig, Workflow

ROOT = pathlib.Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import claims_check  # noqa: E402


def test_runner_records_partial_status_and_reason(tmp_path: pathlib.Path) -> None:
    gw = TimeLockGateway(str(tmp_path / "gw.db"))
    j_uri = f"sqlite:///{(tmp_path / 'j.db').as_posix()}"
    journal = StepJournal(create_engine(j_uri))
    # Tiny token budget forces partial_result after triage consumes 50 tokens
    mg = ModelGateway(
        adapter=FakeAdapter(outputs={"triage": {"prioritized": ["syncope"]}}),
        budget_tokens=1,
    )
    wf = Workflow(gateway=gw, model_gateway=mg, journal=journal)
    res = run_evaluation(
        wf,
        EvalConfig(protocol_id="p_test", arm="B3", dev_or_test="dev", alert_budget_k=2, lag_days=0),
        cohort_drugs=[
            {
                "ingredient": "TESTDRUG",
                "approval_date": "2018-01-01",
                "replay_dates": ["2018-06-30"],
            }
        ],
        faers_bundle={
            "demo": [
                {"primaryid": 1, "caseid": 1, "fda_dt": "2018-01-10"},
                {"primaryid": 2, "caseid": 2, "fda_dt": "2018-01-15"},
            ],
            "drug": [
                {"primaryid": 1, "caseid": 1, "drugname": "TESTDRUG", "role_cod": "PS"},
                {"primaryid": 2, "caseid": 2, "drugname": "OTHERDRUG", "role_cod": "PS"},
            ],
            "reac": [
                {"primaryid": 1, "caseid": 1, "pt": "Syncope"},
                {"primaryid": 2, "caseid": 2, "pt": "Nausea"},
            ],
        },
        out_dir=tmp_path / "out",
        replay_overrides={"budget_tokens": 1, "candidate_rule": "all", "a_min": 1},
    )
    gw.close()
    assert res["status"] == "partial"
    assert res["partial_replay_count"] == 1
    assert res["arm_valid"] is False
    assert "token_budget_exhausted" in str(res["partial_replays"][0]["partial_reason"])
    assert len(res["replay_statuses"]) == 1


def test_claims_check_rejects_partial_manifest(tmp_path: pathlib.Path) -> None:
    mpath = tmp_path / "manifest.json"
    mpath.write_text(
        json.dumps({"status": "partial", "arms": {"B3": {"sensitivity": 0.5}}}),
        encoding="utf-8",
    )
    errs = claims_check.check_claims(manifest_path=mpath, docs=[])
    assert any("partial" in e for e in errs)
