"""Unit tests for dual-model Judge abstention (NEEDS_HUMAN) and risk-coverage curve."""

from __future__ import annotations

import pathlib
from typing import Any

from sqlalchemy import create_engine

from hindsight.eval.abstention import risk_coverage_curve
from hindsight.eval.arms import ALL_ARMS, ARM_B3F_ABSTAIN
from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.llm.adapters import FakeAdapter
from hindsight.llm.gateway import ModelGateway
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


def _adapter_for(decision: str, served_model: str, prob: float) -> FakeAdapter:
    return FakeAdapter(
        outputs={
            "triage": {"prioritized": ["syncope"]},
            "List typed objections": {"objections": [], "test_request": []},
            "Optional counter_tests": {
                "rebuttals": [],
                "overall_assessment": "ok",
                "counter_tests": [],
            },
            "Return decision": {
                "decision": decision,
                "confidence": "high",
                "reasons": [],
                "ic025": 0.5,
                "a": 1,
                "p_label_change_24m": prob,
                "cited_test_evidence_ids": [],
            },
        },
        model_id=served_model,
        served_model=served_model,
    )


def test_b3f_abstain_outputs_needs_human_on_disagreement(tmp_path: pathlib.Path) -> None:
    assert ARM_B3F_ABSTAIN in ALL_ARMS
    j_uri = f"sqlite:///{(tmp_path / 'j.db').as_posix()}"
    wf = Workflow(
        gateway=TimeLockGateway(str(tmp_path / "g.db")),
        model_gateway=ModelGateway(
            adapter=_adapter_for("INVESTIGATE", "gemini-4-hydrogen", 0.8),
            enforce_model_match=False,
        ),
        journal=StepJournal(create_engine(j_uri)),
        judge_secondary_adapter=_adapter_for("MONITOR", "gemini-3.5-flash-lite", 0.3),
    )
    res = wf.replay(
        ReplayConfig(
            drug_set=["TESTDRUG"],
            T="2018-06-30",
            arm="B3F_ABSTAIN",
            lag_days=0,
            candidate_rule="all",
            a_min=1,
            enable_stage_a_filters=False,
        ),
        faers_bundle=_bundle(),
    )
    dos = res["dossiers"][0]
    assert dos["decision"] == "NEEDS_HUMAN"
    assert dos["judge"]["abstained"] is True
    dual = dos["judge"]["dual_judge"]
    assert dual["primary_decision"] == "INVESTIGATE"
    assert dual["secondary_decision"] == "MONITOR"
    assert dual["disagreement"] is True
    assert dual["secondary_served_model"] == "gemini-3.5-flash-lite"


def test_b3f_abstain_preserves_agreement(tmp_path: pathlib.Path) -> None:
    j_uri = f"sqlite:///{(tmp_path / 'j2.db').as_posix()}"
    wf = Workflow(
        gateway=TimeLockGateway(str(tmp_path / "g2.db")),
        model_gateway=ModelGateway(
            adapter=_adapter_for("INVESTIGATE", "gemini-4-hydrogen", 0.8),
            enforce_model_match=False,
        ),
        journal=StepJournal(create_engine(j_uri)),
        judge_secondary_adapter=_adapter_for("INVESTIGATE", "gemini-3.5-flash-lite", 0.7),
    )
    res = wf.replay(
        ReplayConfig(
            drug_set=["TESTDRUG"],
            T="2018-06-30",
            arm="B3F_ABSTAIN",
            lag_days=0,
            candidate_rule="all",
            a_min=1,
            enable_stage_a_filters=False,
        ),
        faers_bundle=_bundle(),
    )
    dos = res["dossiers"][0]
    assert dos["decision"] == "INVESTIGATE"
    assert dos["judge"]["abstained"] is False
    assert dos["judge"]["dual_judge"]["disagreement"] is False


def test_risk_coverage_curve_and_aurc() -> None:
    items = [
        {"decision": "INVESTIGATE", "label": 1, "score": 0.95, "abstained": False},
        {"decision": "MONITOR", "label": 0, "score": 0.90, "abstained": False},
        {"decision": "INVESTIGATE", "label": 1, "score": 0.80, "abstained": False},
        {
            "decision": "NEEDS_HUMAN",
            "primary_decision": "INVESTIGATE",
            "label": 0,
            "score": 0.40,
            "abstained": True,
        },
        {
            "decision": "NEEDS_HUMAN",
            "primary_decision": "DISMISS",
            "label": 1,
            "score": 0.20,
            "abstained": True,
        },
    ]
    out = risk_coverage_curve(items, n_points=5)
    assert out["n_total"] == 5
    assert out["n_abstained"] == 2
    assert out["abstention_rate"] == 0.4
    assert out["coverage"] == 0.6
    assert out["selective_risk"] == 0.0
    assert out["curve"][0]["risk"] == 0.0
    assert out["curve"][-1]["risk"] == 0.4
    assert out["aurc"] is not None and out["aurc"] < 0.2
