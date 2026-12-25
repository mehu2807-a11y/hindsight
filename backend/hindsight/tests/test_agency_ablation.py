"""Unit tests for agency ablation arms (B3F_ALL, B3F_RAND) and paired bootstrap comparison."""

from __future__ import annotations

import pathlib
from typing import Any

from sqlalchemy import create_engine

from hindsight.eval.ablation import compare_agency_ablation
from hindsight.eval.arms import ALL_ARMS, ARM_B3F_ALL, ARM_B3F_RAND
from hindsight.eval.metrics import evaluate_arm_results
from hindsight.eval.reference import Positive
from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.llm.adapters import FakeAdapter
from hindsight.llm.gateway import ModelGateway
from hindsight.orchestrator.journal import StepJournal
from hindsight.orchestrator.workflows import ALL_FALSIFICATION_TESTS, ReplayConfig, Workflow


def _fixture_bundle() -> dict[str, Any]:
    demo = [
        {"primaryid": 1, "caseid": 1, "fda_dt": "2018-01-10", "rpsr_cod": "HP"},
        {"primaryid": 2, "caseid": 2, "fda_dt": "2018-01-15", "rpsr_cod": "HP"},
        {"primaryid": 3, "caseid": 3, "fda_dt": "2018-01-20", "rpsr_cod": "C"},
        {"primaryid": 4, "caseid": 4, "fda_dt": "2018-02-01", "rpsr_cod": "HP"},
        {"primaryid": 5, "caseid": 5, "fda_dt": "2018-02-05", "rpsr_cod": "C"},
        {"primaryid": 6, "caseid": 6, "fda_dt": "2018-02-10", "rpsr_cod": "HP"},
    ]
    drug = [
        {"primaryid": 1, "caseid": 1, "drugname": "TESTDRUG", "role_cod": "PS", "dechal": "Y"},
        {"primaryid": 2, "caseid": 2, "drugname": "TESTDRUG", "role_cod": "PS", "dechal": "Y"},
        {"primaryid": 3, "caseid": 3, "drugname": "TESTDRUG", "role_cod": "PS", "dechal": "N"},
        {"primaryid": 4, "caseid": 4, "drugname": "OTHERDRUG", "role_cod": "PS"},
        {"primaryid": 5, "caseid": 5, "drugname": "OTHERDRUG", "role_cod": "PS"},
        {"primaryid": 6, "caseid": 6, "drugname": "OTHERDRUG", "role_cod": "PS"},
    ]
    reac = [
        {"primaryid": 1, "caseid": 1, "pt": "Syncope"},
        {"primaryid": 2, "caseid": 2, "pt": "Syncope"},
        {"primaryid": 3, "caseid": 3, "pt": "Syncope"},
        {"primaryid": 4, "caseid": 4, "pt": "Nausea"},
        {"primaryid": 5, "caseid": 5, "pt": "Nausea"},
        {"primaryid": 6, "caseid": 6, "pt": "Nausea"},
    ]
    indi = [
        {"primaryid": 1, "caseid": 1, "indi_pt": "Hypertension"},
        {"primaryid": 2, "caseid": 2, "indi_pt": "Hypertension"},
        {"primaryid": 3, "caseid": 3, "indi_pt": "Hypertension"},
    ]
    ther = [
        {
            "primaryid": 1,
            "caseid": 1,
            "start_dt": "2017-12-01",
            "event_dt": "2017-12-10",
            "dur": 9,
        }
    ]
    return {"demo": demo, "drug": drug, "reac": reac, "indi": indi, "ther": ther}


def _fake_adapter() -> FakeAdapter:
    return FakeAdapter(
        outputs={
            "triage": {"prioritized": ["syncope"]},
            "FalsificationTests": {
                "decision": "INVESTIGATE",
                "confidence": "high",
                "reasons": [],
                "ic025": 0.5,
                "a": 3,
                "p_label_change_24m": 0.7,
                "cited_test_evidence_ids": [],
            },
            "List typed objections": {"objections": [], "test_request": []},
            "Optional counter_tests": {
                "rebuttals": [],
                "overall_assessment": "ok",
                "counter_tests": [],
            },
        }
    )


def test_arms_registered() -> None:
    assert ARM_B3F_ALL in ALL_ARMS
    assert ARM_B3F_RAND in ALL_ARMS


def test_b3f_all_runs_all_seven_tests(tmp_path: pathlib.Path) -> None:
    wf = Workflow(
        gateway=TimeLockGateway(str(tmp_path / "g.db")),
        model_gateway=ModelGateway(adapter=_fake_adapter()),
        journal=StepJournal(create_engine(f"sqlite:///{(tmp_path / 'j.db').as_posix()}")),
    )
    res = wf.replay(
        ReplayConfig(
            drug_set=["TESTDRUG"],
            T="2018-06-30",
            arm="B3F_ALL",
            lag_days=0,
            candidate_rule="all",
            a_min=1,
            enable_stage_a_filters=False,
        ),
        faers_bundle=_fixture_bundle(),
    )
    assert res["dossier_count"] >= 1
    dos = res["dossiers"][0]
    test_names = {t.get("test_name") for t in dos["falsification_tests"]}
    assert test_names == set(ALL_FALSIFICATION_TESTS)
    assert dos["tests_executed_count"] == len(ALL_FALSIFICATION_TESTS)
    assert res["total_tests_executed"] == len(ALL_FALSIFICATION_TESTS)


def test_b3f_rand_is_seeded_and_respects_budget(tmp_path: pathlib.Path) -> None:
    def _run(tag: str, seed: int) -> list[str]:
        j_uri = f"sqlite:///{(tmp_path / f'j_{tag}.db').as_posix()}"
        wf = Workflow(
            gateway=TimeLockGateway(str(tmp_path / f"g_{tag}.db")),
            model_gateway=ModelGateway(adapter=_fake_adapter()),
            journal=StepJournal(create_engine(j_uri)),
        )
        res = wf.replay(
            ReplayConfig(
                drug_set=["TESTDRUG"],
                T="2018-06-30",
                arm="B3F_RAND",
                lag_days=0,
                candidate_rule="all",
                a_min=1,
                enable_stage_a_filters=False,
                rand_test_budget=3,
                rand_seed=seed,
            ),
            faers_bundle=_fixture_bundle(),
        )
        return [str(t.get("test_name")) for t in res["dossiers"][0]["falsification_tests"]]

    first = _run("a", 7)
    second = _run("b", 7)
    assert len(first) == 3
    assert first == second
    assert len(set(first)) == 3
    assert set(first).issubset(ALL_FALSIFICATION_TESTS)


def test_compare_agency_ablation_paired_bootstrap() -> None:
    positives = [
        Positive(drug="DRUGA", pt_set=["syncope"], section="Warnings", label_date="2019-06-01"),
        Positive(drug="DRUGB", pt_set=["rash"], section="Adverse", label_date="2019-06-01"),
    ]

    def _rec(drug: str, event: str, dec: str, cost: float, tests: int) -> dict[str, Any]:
        return {
            "drug": drug,
            "as_of": "2018-06-30",
            "wall_clock_s": 0.5,
            "model_stats": {"total_cost_usd": cost, "total_calls": 4},
            "verifier_rejections": 0,
            "dossiers": [
                {
                    "drug": drug,
                    "event": event,
                    "decision": dec,
                    "tests_executed_count": tests,
                    "priority_score": [3, 3, 1.0, 5],
                }
            ],
        }

    m_b3f = evaluate_arm_results(
        "B3F",
        [
            _rec("DRUGA", "syncope", "INVESTIGATE", 0.02, 2),
            _rec("DRUGB", "rash", "INVESTIGATE", 0.02, 2),
        ],
        positives,
    )
    m_all = evaluate_arm_results(
        "B3F_ALL",
        [
            _rec("DRUGA", "syncope", "INVESTIGATE", 0.05, 7),
            _rec("DRUGB", "headache", "INVESTIGATE", 0.05, 7),
        ],
        positives,
    )
    m_rand = evaluate_arm_results(
        "B3F_RAND",
        [
            _rec("DRUGA", "headache", "INVESTIGATE", 0.02, 2),
            _rec("DRUGB", "headache", "INVESTIGATE", 0.02, 2),
        ],
        positives,
    )
    out = compare_agency_ablation(
        {"B3F": m_b3f, "B3F_ALL": m_all, "B3F_RAND": m_rand},
        n_resamples=200,
    )
    assert out is not None
    assert out["arms"]["B3F"]["false_alarms"] == 0
    assert out["arms"]["B3F_ALL"]["false_alarms"] == 1
    assert out["arms"]["B3F_ALL"]["tests_per_dossier"] == 7.0
    assert out["paired_bootstrap"]["B3F_vs_B3F_ALL"]["tests_per_dossier_diff_ref_minus_cand"][
        "mean_diff"
    ] == -5.0
    assert out["paired_bootstrap"]["B3F_vs_B3F_RAND"]["sensitivity_diff_ref_minus_cand"][
        "mean_diff"
    ] == 1.0
