"""Tests for TASK 4: deterministic eval run_id and mid-eval resume without repeated steps."""

from __future__ import annotations

import pathlib
from typing import Any

from sqlalchemy import create_engine

from hindsight.eval.reference import Positive
from hindsight.eval.runner import derive_eval_run_id, run_evaluation
from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.llm.adapters import FakeAdapter
from hindsight.llm.gateway import ModelGateway
from hindsight.orchestrator.journal import StepJournal
from hindsight.orchestrator.workflows import EvalConfig, Workflow


def _fixture_bundle() -> dict[str, Any]:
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


def test_derive_eval_run_id_is_deterministic_and_sensitive() -> None:
    r1 = derive_eval_run_id(
        protocol_id="hindsight_v1",
        arm="B3",
        drug="LENALIDOMIDE",
        as_of="2019-06-30",
        config_sha256="abc123",
        model_ids=["gemini-4-hydrogen", "gemini-3.1-flash-lite"],
    )
    r2 = derive_eval_run_id(
        protocol_id="hindsight_v1",
        arm="b3",
        drug="lenalidomide",
        as_of="2019-06-30",
        config_sha256="abc123",
        model_ids=["gemini-3.1-flash-lite", "gemini-4-hydrogen"],
    )
    assert r1 == r2
    assert r1 != derive_eval_run_id(
        protocol_id="hindsight_v1",
        arm="B3",
        drug="LENALIDOMIDE",
        as_of="2019-06-30",
        config_sha256="different",
        model_ids=["gemini-3.1-flash-lite", "gemini-4-hydrogen"],
    )


def test_interrupted_eval_resumes_without_repeating_completed_steps(
    tmp_path: pathlib.Path,
) -> None:
    j_uri = f"sqlite:///{(tmp_path / 'j.db').as_posix()}"
    gw_path = str(tmp_path / "gw.db")
    cfg = EvalConfig(protocol_id="p_res", arm="B3", dev_or_test="dev", alert_budget_k=2, lag_days=0)
    pos = [
        Positive(
            drug="TESTDRUG",
            pt_set=["syncope"],
            section="Warnings",
            label_date="2019-09-01",
        )
    ]
    cohort_1 = [
        {"ingredient": "TESTDRUG", "approval_date": "2018-01-01", "replay_dates": ["2018-06-30"]}
    ]
    cohort_2 = [
        {"ingredient": "TESTDRUG", "approval_date": "2018-01-01", "replay_dates": ["2018-06-30"]},
        {"ingredient": "TESTDRUG", "approval_date": "2018-01-01", "replay_dates": ["2018-09-30"]},
    ]
    outputs = {
        "triage": {"prioritized": ["syncope"]},
        "List typed objections": {"objections": [], "test_request": []},
        "Optional counter_tests": {
            "rebuttals": [],
            "overall_assessment": "ok",
            "counter_tests": [],
        },
        "Return decision": {
            "decision": "INVESTIGATE",
            "confidence": "high",
            "reasons": [],
            "ic025": 0.5,
            "a": 1,
            "p_label_change_24m": 0.7,
        },
    }

    # First partial run stops after date 1
    ad1 = FakeAdapter(outputs=outputs)
    gw1 = TimeLockGateway(gw_path)
    wf1 = Workflow(
        gateway=gw1,
        model_gateway=ModelGateway(adapter=ad1),
        journal=StepJournal(create_engine(j_uri)),
    )
    run_evaluation(
        wf1,
        cfg,
        cohort_drugs=cohort_1,
        faers_bundle=_fixture_bundle(),
        reference_positives=pos,
        out_dir=tmp_path / "out1",
        replay_overrides={"candidate_rule": "all", "a_min": 1, "enable_stage_a_filters": False},
        config_sha256="cfg_sha_fixed",
        model_ids=["fake-deterministic"],
    )
    calls_first_date = len(ad1.calls)
    assert calls_first_date > 0
    gw1.close()

    # Restart full 2-date eval against the SAME journal: date 1 steps MUST NOT repeat!
    ad2 = FakeAdapter(outputs=outputs)
    gw2 = TimeLockGateway(gw_path)
    wf2 = Workflow(
        gateway=gw2,
        model_gateway=ModelGateway(adapter=ad2),
        journal=StepJournal(create_engine(j_uri)),
    )
    res_resumed = run_evaluation(
        wf2,
        cfg,
        cohort_drugs=cohort_2,
        faers_bundle=_fixture_bundle(),
        reference_positives=pos,
        out_dir=tmp_path / "out2",
        replay_overrides={"candidate_rule": "all", "a_min": 1, "enable_stage_a_filters": False},
        config_sha256="cfg_sha_fixed",
        model_ids=["fake-deterministic"],
    )
    calls_on_restart = len(ad2.calls)
    gw2.close()

    # Fresh uninterrupted 2-date eval for metric identity comparison
    ad3 = FakeAdapter(outputs=outputs)
    gw3 = TimeLockGateway(str(tmp_path / "gw3.db"))
    wf3 = Workflow(
        gateway=gw3,
        model_gateway=ModelGateway(adapter=ad3),
        journal=StepJournal(create_engine(f"sqlite:///{(tmp_path / 'j3.db').as_posix()}")),
    )
    res_clean = run_evaluation(
        wf3,
        cfg,
        cohort_drugs=cohort_2,
        faers_bundle=_fixture_bundle(),
        reference_positives=pos,
        out_dir=tmp_path / "out3",
        replay_overrides={"candidate_rule": "all", "a_min": 1, "enable_stage_a_filters": False},
        config_sha256="cfg_sha_fixed",
        model_ids=["fake-deterministic"],
    )
    gw3.close()

    # Date 1 completed steps were skipped; restart did strictly less work than uninterrupted 2-date
    assert calls_on_restart < len(ad3.calls)
    assert res_resumed["sensitivity"] == res_clean["sensitivity"]
    assert res_resumed["n_dossiers"] == res_clean["n_dossiers"]
    assert res_resumed["run_ids"][0] == res_clean["run_ids"][0]
    assert res_resumed["run_ids"][1] == res_clean["run_ids"][1]
