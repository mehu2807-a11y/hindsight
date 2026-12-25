"""Hand-computed unit tests for all 7 falsification tests, B3F loop, and Verifier rules."""

from __future__ import annotations

import math
import pathlib
import re
from typing import Any

from sqlalchemy import create_engine

from hindsight.gateway.falsification import fit_weibull_mle
from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.llm.adapters import FakeAdapter
from hindsight.llm.cache import ResponseCache
from hindsight.llm.gateway import ModelGateway
from hindsight.orchestrator.journal import StepJournal
from hindsight.orchestrator.workflows import ReplayConfig, Workflow
from hindsight.verifier.check import Verifier


def _case(
    pid: int, fda: str, ev: str, occp: str, age: str, sex: str, country: str
) -> dict[str, Any]:
    return {
        "primaryid": pid,
        "caseid": pid,
        "fda_dt": fda,
        "event_dt": ev,
        "occp_cod": occp,
        "age": age,
        "sex": sex,
        "occr_country": country,
    }


def _fixture() -> tuple[list[dict[str, Any]], ...]:
    cases = [
        # DRUGX + rash: 3 cases (101 HP, 102 HP w/ CO_DRUG, 103 CN dup of 101)
        _case(101, "20180110", "20180105", "MD", "50", "F", "US"),
        _case(102, "20180112", "20180111", "PH", "55", "M", "US"),
        _case(103, "20180115", "20180105", "CN", "50", "F", "US"),
        # DRUGX + other: 1 case
        _case(104, "20180120", "20180118", "MD", "40", "M", "UK"),
        # OTHER drug + rash: 1 case (same indication)
        _case(201, "20180122", "20180120", "MD", "60", "F", "US"),
        # OTHER drug + other: 5 cases (4 same ind, 1 diff ind)
        _case(202, "20180201", "20180130", "MD", "61", "F", "US"),
        _case(203, "20180202", "20180131", "MD", "62", "M", "US"),
        _case(204, "20180203", "20180201", "MD", "63", "F", "DE"),
        _case(205, "20180204", "20180202", "CN", "64", "M", "DE"),
        _case(206, "20180205", "20180203", "MD", "65", "M", "US"),
        # Future case (MUST be dropped by gateway at 2018-06-30)
        _case(999, "20200101", "20191230", "MD", "30", "F", "US"),
    ]
    drugs: list[dict[str, Any]] = [
        {
            "primaryid": 101,
            "drug_seq": 1,
            "role_cod": "PS",
            "prod_ai": "DRUGX",
            "dechal": "Y",
            "rechal": "Y",
        },
        {
            "primaryid": 102,
            "drug_seq": 1,
            "role_cod": "PS",
            "prod_ai": "DRUGX",
            "dechal": "Y",
            "rechal": "N",
        },
        {"primaryid": 102, "drug_seq": 2, "role_cod": "SS", "prod_ai": "CO_DRUG"},
        {
            "primaryid": 103,
            "drug_seq": 1,
            "role_cod": "PS",
            "prod_ai": "DRUGX",
            "dechal": "N",
            "rechal": "U",
        },
        {"primaryid": 104, "drug_seq": 1, "role_cod": "PS", "prod_ai": "DRUGX"},
        {"primaryid": 201, "drug_seq": 1, "role_cod": "PS", "prod_ai": "COMP"},
        {"primaryid": 202, "drug_seq": 1, "role_cod": "PS", "prod_ai": "COMP"},
        {"primaryid": 203, "drug_seq": 1, "role_cod": "PS", "prod_ai": "COMP"},
        {"primaryid": 204, "drug_seq": 1, "role_cod": "PS", "prod_ai": "COMP"},
        {"primaryid": 205, "drug_seq": 1, "role_cod": "PS", "prod_ai": "COMP"},
        {"primaryid": 206, "drug_seq": 1, "role_cod": "PS", "prod_ai": "COMP"},
        {"primaryid": 999, "drug_seq": 1, "role_cod": "PS", "prod_ai": "DRUGX"},
    ]
    reacs: list[dict[str, Any]] = [
        {"primaryid": 101, "pt": "rash"},
        {"primaryid": 102, "pt": "rash"},
        {"primaryid": 103, "pt": "rash"},
        {"primaryid": 104, "pt": "headache"},
        {"primaryid": 201, "pt": "rash"},
        {"primaryid": 202, "pt": "headache"},
        {"primaryid": 203, "pt": "headache"},
        {"primaryid": 204, "pt": "headache"},
        {"primaryid": 205, "pt": "headache"},
        {"primaryid": 206, "pt": "headache"},
        {"primaryid": 999, "pt": "rash"},
    ]
    indis: list[dict[str, Any]] = [
        {"primaryid": pid, "indi_pt": "myeloma"}
        for pid in (101, 102, 103, 104, 201, 202, 203, 204, 205)
    ] + [{"primaryid": 206, "indi_pt": "asthma"}]
    thers: list[dict[str, Any]] = [
        {"primaryid": 101, "dsg_drug_seq": 1, "start_dt": "20180104"},  # 1 day
        {"primaryid": 102, "dsg_drug_seq": 1, "start_dt": "20180109"},  # 2 days
        {"primaryid": 103, "dsg_drug_seq": 1, "start_dt": "20171226"},  # 10 days
    ]
    return cases, drugs, reacs, indis, thers


def test_all_seven_falsification_tests_hand_computed() -> None:
    gw = TimeLockGateway(":memory:")
    cases, drugs, reacs, indis, thers = _fixture()
    aliases = {"DRUGX"}
    t = "2018-06-30"

    r1 = gw.indication_matched_prr(
        "r1",
        "s1",
        t,
        drug="DRUGX",
        event="rash",
        indication="myeloma",
        cases=cases,
        drug_rows=drugs,
        reac_rows=reacs,
        indi_rows=indis,
        target_aliases=aliases,
    )
    assert r1.dropped_future == 1
    assert r1.evidence_ids
    d1 = r1.items[0]
    assert (d1["a"], d1["b"], d1["c"], d1["d"]) == (3, 1, 1, 4)
    assert math.isclose(d1["prr"], 3.75, rel_tol=1e-6)
    assert d1["survived"] is True

    r2 = gw.exclude_cosuspect(
        "r1",
        "s2",
        t,
        drug="DRUGX",
        event="rash",
        cosuspect_drug="CO_DRUG",
        cases=cases,
        drug_rows=drugs,
        reac_rows=reacs,
        target_aliases=aliases,
    )
    d2 = r2.items[0]
    assert d2["dropped_cases"] == 1
    assert (d2["a"], d2["b"], d2["c"], d2["d"]) == (2, 1, 1, 5)
    assert math.isclose(d2["prr"], 4.0, rel_tol=1e-6)

    r3 = gw.reporter_stratified(
        "r1",
        "s3",
        t,
        drug="DRUGX",
        event="rash",
        cases=cases,
        drug_rows=drugs,
        reac_rows=reacs,
        target_aliases=aliases,
    )
    d3 = r3.items[0]
    assert d3["hp_a"] == 2 and d3["consumer_a"] == 1
    assert math.isclose(d3["hp_prr"], 10.0 / 3.0, rel_tol=1e-4)

    r4 = gw.dechallenge_rechallenge(
        "r1",
        "s4",
        t,
        drug="DRUGX",
        event="rash",
        cases=cases,
        drug_rows=drugs,
        reac_rows=reacs,
        target_aliases=aliases,
    )
    d4 = r4.items[0]
    assert (d4["dechal_positive"], d4["dechal_negative"]) == (2, 1)
    assert math.isclose(d4["dechal_positive_share"], 2.0 / 3.0, rel_tol=1e-4)
    assert (d4["rechal_positive"], d4["rechal_negative"]) == (1, 1)
    assert math.isclose(d4["rechal_positive_share"], 0.5, rel_tol=1e-4)

    r5 = gw.time_to_onset(
        "r1",
        "s5",
        t,
        drug="DRUGX",
        event="rash",
        cases=cases,
        drug_rows=drugs,
        reac_rows=reacs,
        ther_rows=thers,
        target_aliases=aliases,
    )
    d5 = r5.items[0]
    assert d5["n_valid"] == 3 and d5["median_days"] == 2.0
    k_exp, _ = fit_weibull_mle([1.0, 2.0, 10.0])
    assert d5["weibull_shape"] == k_exp and d5["weibull_shape"] is not None

    r6 = gw.duplicate_robust(
        "r1",
        "s6",
        t,
        drug="DRUGX",
        event="rash",
        cases=cases,
        drug_rows=drugs,
        reac_rows=reacs,
        target_aliases=aliases,
    )
    d6 = r6.items[0]
    assert d6["duplicates_collapsed"] == 1
    assert (d6["a"], d6["b"], d6["c"], d6["d"]) == (2, 1, 1, 5)
    assert math.isclose(d6["prr"], 4.0, rel_tol=1e-6)

    r7 = gw.stimulated_reporting(
        "r1",
        "s7",
        t,
        drug="DRUGX",
        event="rash",
        quarterly_counts=[
            {"quarter": "2017Q3", "a": 1},
            {"quarter": "2017Q4", "a": 1},
            {"quarter": "2018Q1", "a": 4},
            {"quarter": "2018Q2", "a": 4},
            {"quarter": "2019Q1", "a": 99},
        ],
        pubmed_records=[
            {"pmid": "1", "source_date": "2018-01-15", "edat": "2018-01-15"},
            {"pmid": "2", "source_date": "2020-01-01", "edat": "2020-01-01"},
        ],
    )
    assert r7.dropped_future == 1
    d7 = r7.items[0]
    assert math.isclose(d7["post_to_pre_ratio"], 4.0, rel_tol=1e-6)
    assert d7["stimulated_flag"] is True

    v = Verifier(gw)
    bad = v.verify_claims("r1", t, [{"claim": "falsification test passed", "evidence_ids": []}])
    assert not bad.passed
    good = v.verify_claims(
        "r1", t, [{"claim": "test passed with PRR=3.75", "evidence_ids": r1.evidence_ids}]
    )
    assert good.passed
    bad_num = v.verify_claims(
        "r1", t, [{"claim": "test passed with PRR=9.99", "evidence_ids": r1.evidence_ids}]
    )
    assert not bad_num.passed
    gw.close()


def test_b3f_arm_runs_skeptic_and_advocate_tests_and_judge_cites(
    tmp_path: pathlib.Path,
) -> None:
    cases, drugs, reacs, indis, thers = _fixture()

    def _judge_fn(prompt: str, params: dict[str, Any]) -> dict[str, Any]:
        m = re.search(r'"evidence_id":"(E\d+)"', prompt)
        eid = m.group(1) if m else ""
        return {
            "decision": "INVESTIGATE",
            "confidence": "high",
            "reasons": [{"reason": "Survived indication check", "evidence_ids": [eid]}],
            "ic025": 1.0,
            "a": 3,
            "p_label_change_24m": 0.72,
            "cited_test_evidence_ids": [eid] if eid else [],
        }

    adapter = FakeAdapter(
        outputs={
            "K=": {
                "signals": [
                    {
                        "drug": "DRUGX",
                        "event": "rash",
                        "reason": "signal",
                        "evidence_ids": [],
                        "priority_score": 1.0,
                    }
                ],
                "fallback_used": False,
            },
            "List typed objections": {
                "objections": [
                    {
                        "type": "confounding_by_indication",
                        "severity": 2,
                        "description": "Same indication",
                        "evidence_ids": [],
                    }
                ],
                "test_request": [
                    {
                        "test_name": "indication_matched_prr",
                        "params": {"indication": "myeloma"},
                        "commitment": {
                        "test_name": "indication_matched_prr",
                        "params": {},
                        "field": "prr",
                        "op": "<",
                        "value": 2.0,
                        "cap": "MONITOR",
                        "rationale": "PRR drops below 2",
                    },
                    }
                ],
            },
            "Optional counter_tests": {
                "rebuttals": [
                    {
                        "objection_type": "confounding_by_indication",
                        "rebuttal": "Survived",
                        "evidence_ids": [],
                    }
                ],
                "overall_assessment": "valid",
                "counter_tests": [{"test_name": "duplicate_robust", "params": {}}],
            },
            "FalsificationTests:": _judge_fn,
            "plausibility": {
                "plausibility": "unknown",
                "rationale": "",
                "quote": "",
                "evidence_ids": [],
            },
        }
    )
    gw = TimeLockGateway(str(tmp_path / "gw.db"))
    journal = StepJournal(
        create_engine(f"sqlite:///{tmp_path / 'j.db'}", connect_args={"check_same_thread": False})
    )
    wf = Workflow(
        gateway=gw,
        model_gateway=ModelGateway(adapter=adapter, cache=ResponseCache(tmp_path / "cache")),
        journal=journal,
    )
    res = wf.replay(
        ReplayConfig(
            drug_set=["DRUGX"],
            T="2018-06-30",
            arm="B3F",
            lag_days=0,
            a_min=3,
            candidate_rule="all",
            enable_stage_a_filters=False,
        ),
        faers_bundle={"demo": cases, "drug": drugs, "reac": reacs, "indi": indis, "ther": thers},
    )
    assert res["dossier_count"] == 1
    dos = res["dossiers"][0]
    t_names = [t["test_name"] for t in dos["falsification_tests"]]
    assert "indication_matched_prr" in t_names
    assert "duplicate_robust" in t_names
    assert math.isclose(dos["p_label_change_24m"], 0.72, rel_tol=1e-6)
    gw.close()
