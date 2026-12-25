"""Unit tests for machine-checkable Judge checks and time-locked self-grading."""

from __future__ import annotations

import pathlib
from typing import Any

import pytest
from pydantic import ValidationError

from hindsight.agents.judge import FalsificationCheck, JudgeOutput
from hindsight.agents.retrospective import RetrospectiveAgent
from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.llm.adapters import FakeAdapter
from hindsight.llm.gateway import ModelGateway
from hindsight.memory.store import LessonStore
from hindsight.orchestrator.self_grade import (
    add_quarters,
    compute_roc_auc,
    grade_prediction_checks,
    summarize_self_grades,
)


def test_judge_output_check_validation() -> None:
    ok = JudgeOutput(
        decision="INVESTIGATE",
        confidence="high",
        checks=[
            FalsificationCheck(
                check="dechallenge_rechallenge",
                field="positive_dechallenge",
                op=">=",
                value=1.0,
                horizon_quarters=2,
            )
        ],
    )
    assert len(ok.checks) == 1

    with pytest.raises(ValidationError):
        FalsificationCheck(
            check="not_a_real_test",  # type: ignore[arg-type]
            field="prr",
            op=">=",
            value=2.0,
            horizon_quarters=1,
        )

    with pytest.raises(ValidationError):
        JudgeOutput(
            decision="MONITOR",
            confidence="low",
            checks=[
                FalsificationCheck(
                    check="duplicate_robust",
                    field="deduped_prr",
                    op=">=",
                    value=1.0,
                    horizon_quarters=1,
                )
                for _ in range(4)
            ],
        )


def test_add_quarters_and_roc_auc() -> None:
    assert add_quarters("2018-06-30", 2) == "2018-12-30"
    assert add_quarters("2018-12-31", 1) == "2019-03-31"
    assert compute_roc_auc([0.9, 0.8, 0.2, 0.1], [1, 1, 0, 0]) == 1.0
    assert compute_roc_auc([0.5, 0.5], [1, 0]) == 0.5
    assert compute_roc_auc([0.5, 0.7], [1, 1]) is None


def test_self_grading_time_lock_and_miss_lessons(tmp_path: pathlib.Path) -> None:
    gw = TimeLockGateway(str(tmp_path / "gw.db"))
    ls = LessonStore(str(tmp_path / "lessons.db"))
    retro = RetrospectiveAgent(ModelGateway(adapter=FakeAdapter()))

    # Two cases <= 2018-12-31 (positive_dechallenge = 1);
    # 5 extra future cases in 2019-06-01 must NOT leak into T+2 = 2018-12-30!
    demo: list[dict[str, Any]] = [
        {"primaryid": 1, "caseid": 1, "fda_dt": "2018-08-01"},
        {"primaryid": 2, "caseid": 2, "fda_dt": "2018-09-01"},
        {"primaryid": 3, "caseid": 3, "fda_dt": "2019-06-01"},
        {"primaryid": 4, "caseid": 4, "fda_dt": "2019-06-02"},
    ]
    drug: list[dict[str, Any]] = [
        {"primaryid": 1, "caseid": 1, "drugname": "DRUGA", "role_cod": "PS", "dechal": "Y"},
        {"primaryid": 2, "caseid": 2, "drugname": "DRUGA", "role_cod": "PS", "dechal": "N"},
        {"primaryid": 3, "caseid": 3, "drugname": "DRUGA", "role_cod": "PS", "dechal": "Y"},
        {"primaryid": 4, "caseid": 4, "drugname": "DRUGA", "role_cod": "PS", "dechal": "Y"},
    ]
    reac: list[dict[str, Any]] = [
        {"primaryid": i, "caseid": i, "pt": "Syncope"} for i in range(1, 5)
    ]
    bundle = {"demo": demo, "drug": drug, "reac": reac}

    preds = [
        {
            "drug": "DRUGA",
            "event": "syncope",
            "drug_class": "kinase_inhibitor",
            "as_of": "2018-06-30",
            "later_label_change": 1,
            "checks": [
                # HIT: 1 positive dechallenge <= 2018-12-30
                {
                    "check": "dechallenge_rechallenge",
                    "field": "dechal_positive",
                    "op": "==",
                    "value": 1.0,
                    "horizon_quarters": 2,
                    "agent": "judge",
                },
                # MISS: expects >= 3 positive dechallenges (only true if future 2019 leaked!)
                {
                    "check": "dechallenge_rechallenge",
                    "field": "dechal_positive",
                    "op": ">=",
                    "value": 3.0,
                    "horizon_quarters": 2,
                    "agent": "skeptic",
                },
                # NOT_EVALUABLE: horizon T+4 = 2019-06-30 > eval_as_of 2019-03-31
                {
                    "check": "dechallenge_rechallenge",
                    "field": "dechal_positive",
                    "op": ">=",
                    "value": 1.0,
                    "horizon_quarters": 4,
                    "agent": "judge",
                },
            ],
        },
        {
            "drug": "DRUGB",
            "event": "rash",
            "as_of": "2018-06-30",
            "later_label_change": 0,
            "checks": [
                {
                    "check": "dechallenge_rechallenge",
                    "field": "dechal_positive",
                    "op": ">=",
                    "value": 2.0,
                    "horizon_quarters": 2,
                    "agent": "judge",
                }
            ],
        },
    ]

    graded, written = grade_prediction_checks(
        predictions=preds,
        gateway=gw,
        eval_as_of="2019-03-31",
        faers_bundle=bundle,
        lag_days=0,
        lesson_store=ls,
        retro_agent=retro,
    )
    outcomes = [r["outcome"] for r in graded]
    assert outcomes == ["HIT", "MISS", "NOT_EVALUABLE", "MISS"]
    # Future 2019 cases were excluded at T+2 = 2018-12-30
    assert graded[0]["observed_value"] == 1.0
    assert graded[1]["observed_value"] == 1.0
    assert graded[2]["reason"] == "horizon_not_elapsed"

    summary = summarize_self_grades(graded)
    assert summary["overall"] == {"HIT": 1, "MISS": 2, "NOT_EVALUABLE": 1, "hit_rate": 0.3333}
    assert summary["by_agent"]["judge"]["HIT"] == 1
    assert summary["by_agent"]["skeptic"]["MISS"] == 1
    assert summary["by_test_type"]["dechallenge_rechallenge"]["hit_rate"] == 0.3333
    assert summary["auc_hit_rate_vs_label_change"] == 1.0

    # MISS lessons must be dated T+k (2018-12-30): invisible at 2018-06-30, visible at 2018-12-30
    assert len(written) == 2
    assert all(lesson.source_date == "2018-12-30" for lesson in written)
    assert ls.retrieve(as_of="2018-06-30", query="dechallenge_rechallenge") == []
    assert len(ls.retrieve(as_of="2018-12-30", query="dechallenge_rechallenge")) == 2
    gw.close()
    ls.close()
