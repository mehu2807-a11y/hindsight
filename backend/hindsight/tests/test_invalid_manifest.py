"""Tests for TASK 2: invalid manifest status, claims_check rejection, replay errors."""

from __future__ import annotations

import json
import pathlib
import sys
from typing import Any

from sqlalchemy import create_engine

from hindsight.eval.runner import run_evaluation
from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.llm.adapters import FakeAdapter
from hindsight.llm.gateway import ModelGateway
from hindsight.orchestrator.journal import StepJournal
from hindsight.orchestrator.workflows import EvalConfig, ReplayConfig, Workflow

ROOT = pathlib.Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import claims_check  # noqa: E402


def test_claims_check_rejects_invalid_manifest_and_invalid_arm(tmp_path: pathlib.Path) -> None:
    mpath = tmp_path / "manifest.json"
    mpath.write_text(
        json.dumps(
            {
                "status": "invalid",
                "arms": {"B3": {"sensitivity": 0.4, "arm_valid": False}},
            }
        ),
        encoding="utf-8",
    )
    errs = claims_check.check_claims(manifest_path=mpath, docs=[])
    assert any("invalid" in e for e in errs)
    assert any("arm_valid=false" in e for e in errs)

    # Even if status were mistakenly left "complete", arm_valid=false is blocked.
    mpath2 = tmp_path / "manifest_sneaky.json"
    mpath2.write_text(
        json.dumps(
            {
                "status": "complete",
                "arms": {"B3": {"sensitivity": 0.4, "arm_valid": False}},
            }
        ),
        encoding="utf-8",
    )
    errs2 = claims_check.check_claims(manifest_path=mpath2, docs=[])
    assert any("B3" in e and "arm_valid=false" in e for e in errs2)


def test_replay_errors_populated_from_model_stats_errors(tmp_path: pathlib.Path) -> None:
    class _FailingAdapter(FakeAdapter):
        def complete(
            self,
            prompt: str,
            model_id: str,
            parameters: dict[str, Any],
            schema: dict[str, Any] | None = None,
            timeout_s: float = 30.0,
        ) -> dict[str, Any]:
            if "return decision" in prompt.lower():
                raise RuntimeError("boom 500")
            return super().complete(
                prompt, model_id, parameters, schema=schema, timeout_s=timeout_s
            )

    adapter = _FailingAdapter(
        outputs={
            "triage": {"signals": []},
            "mechanism": {
                "plausibility": "possible",
                "rationale": "ok",
                "quote": "",
                "evidence_ids": [],
            },
            "List typed objections": {"objections": [], "test_request": []},
            "Optional counter_tests": {
                "rebuttals": [],
                "overall_assessment": "ok",
                "counter_tests": [],
            },
        }
    )
    gw = TimeLockGateway(str(tmp_path / "gw.db"))
    j_uri = f"sqlite:///{(tmp_path / 'j.db').as_posix()}"
    journal = StepJournal(create_engine(j_uri))
    wf = Workflow(gateway=gw, model_gateway=ModelGateway(adapter=adapter), journal=journal)
    res = wf.replay(
        ReplayConfig(
            drug_set=["TESTDRUG"],
            T="2018-06-30",
            arm="B3",
            lag_days=0,
            candidate_rule="all",
            a_min=1,
            enable_stage_a_filters=False,
        ),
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
    )
    assert res["model_stats"]["errors"] >= 1
    assert len(res["errors"]) >= 1
    assert any("boom 500" in e for e in res["errors"])
    gw.close()


def test_runner_fills_errors_when_only_model_stats_errors_present(tmp_path: pathlib.Path) -> None:
    class _StubWorkflow:
        model_gateway = ModelGateway(adapter=FakeAdapter())

        def replay(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
            return {
                "run_id": "r_stub",
                "status": "completed",
                "partial_reason": None,
                "errors": [],
                "dossiers": [],
                "model_stats": {"total_calls": 1, "total_cost_usd": 0.0, "errors": 2},
                "verifier_rejections": 0,
                "served_judge_model": "",
                "role_attempts": {"judge": 1},
                "role_failures": {"judge": 1},
            }

    res = run_evaluation(
        _StubWorkflow(),  # type: ignore[arg-type]
        EvalConfig(protocol_id="p_err", arm="B3", dev_or_test="dev"),
        cohort_drugs=[
            {
                "ingredient": "DRUGA",
                "approval_date": "2018-01-01",
                "replay_dates": ["2018-06-30"],
            }
        ],
        out_dir=tmp_path / "out",
    )
    assert res["arm_valid"] is False
    assert res["replay_statuses"][0]["errors"] == ["model_stats.errors=2"]


def test_make_eval_sets_invalid_status_when_arm_invalid() -> None:
    src = (ROOT / "scripts" / "make_eval.py").read_text(encoding="utf-8")
    assert 'manifest_status = "invalid"' in src
    assert 'any_invalid = any(not bool(m.get("arm_valid", True))' in src
