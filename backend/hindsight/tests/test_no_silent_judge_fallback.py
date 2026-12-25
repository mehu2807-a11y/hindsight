"""Tests for TASK 2: no silent Judge fallback, ModelMismatchError propagation, failure rate."""

from __future__ import annotations

import pathlib
from typing import Any

import pytest
from sqlalchemy import create_engine

from hindsight.eval.metrics import evaluate_arm_results
from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.llm.adapters import FakeAdapter
from hindsight.llm.gateway import ModelGateway, ModelMismatchError
from hindsight.orchestrator.journal import StepJournal
from hindsight.orchestrator.workflows import ReplayConfig, Workflow


def _bundle() -> dict[str, Any]:
    return {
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
    }


class _FailingJudgeAdapter(FakeAdapter):
    def __init__(self, exc: Exception) -> None:
        super().__init__(
            outputs={
                "triage": {"prioritized": ["syncope"]},
                "List typed objections": {"objections": [], "test_request": []},
                "Optional counter_tests": {
                    "rebuttals": [],
                    "overall_assessment": "ok",
                    "counter_tests": [],
                },
            }
        )
        self._exc = exc

    def complete(
        self,
        prompt: str,
        model_id: str,
        parameters: dict[str, Any],
        schema: dict[str, Any] | None = None,
        timeout_s: float = 30.0,
    ) -> dict[str, Any]:
        if "return decision" in prompt.lower():
            raise self._exc
        return super().complete(prompt, model_id, parameters, schema=schema, timeout_s=timeout_s)


def test_judge_failure_returns_judge_failed_not_investigate(tmp_path: pathlib.Path) -> None:
    j_uri = f"sqlite:///{(tmp_path / 'j.db').as_posix()}"
    wf = Workflow(
        gateway=TimeLockGateway(str(tmp_path / "g.db")),
        model_gateway=ModelGateway(adapter=_FailingJudgeAdapter(RuntimeError("boom"))),
        journal=StepJournal(create_engine(j_uri)),
    )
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
        faers_bundle=_bundle(),
    )
    dos = res["dossiers"][0]
    assert dos["decision"] == "JUDGE_FAILED"
    assert dos["judge"]["error_type"] != ""
    assert res["judge_failed_count"] == 1


def test_model_mismatch_is_not_swallowed_in_judge_step(tmp_path: pathlib.Path) -> None:
    j_uri = f"sqlite:///{(tmp_path / 'j2.db').as_posix()}"
    wf = Workflow(
        gateway=TimeLockGateway(str(tmp_path / "g2.db")),
        model_gateway=ModelGateway(
            adapter=_FailingJudgeAdapter(ModelMismatchError("configured=a served=b"))
        ),
        journal=StepJournal(create_engine(j_uri)),
    )
    with pytest.raises(ModelMismatchError, match="configured=a served=b"):
        wf.replay(
            ReplayConfig(
                drug_set=["TESTDRUG"],
                T="2018-06-30",
                arm="B3",
                lag_days=0,
                candidate_rule="all",
                a_min=1,
                enable_stage_a_filters=False,
            ),
            faers_bundle=_bundle(),
        )


def test_metrics_marks_arm_invalid_above_two_percent_judge_failures() -> None:
    replays = [
        {
            "drug": "DRUGA",
            "as_of": "2019-06-30",
            "wall_clock_s": 0.1,
            "model_stats": {"total_cost_usd": 0.0, "total_calls": 1},
            "dossiers": [
                {"drug": "DRUGA", "event": "syncope", "decision": "JUDGE_FAILED"},
                {"drug": "DRUGA", "event": "rash", "decision": "MONITOR"},
            ],
        }
    ]
    m = evaluate_arm_results("B3", replays, [])
    assert m["judge_failed_count"] == 1
    assert m["judge_failure_rate"] == 0.5
    assert m["arm_valid"] is False
    assert m["precision_at_k_lower_bound"] == 0.0
    assert m["false_alarms"] == 0
