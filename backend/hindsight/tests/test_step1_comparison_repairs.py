"""Tests for Innovation Step 1: 7 tests in Judge prompt, NOT_EVALUABLE, SKEPTIC/ADVOCATE_FAILED."""

from __future__ import annotations

import json
import pathlib
from typing import Any

from sqlalchemy import create_engine

from hindsight.agents.judge import JudgeAgent
from hindsight.eval.metrics import evaluate_arm_results
from hindsight.gateway.falsification import (
    run_dechallenge_rechallenge,
    run_duplicate_robust,
    run_exclude_cosuspect,
    run_indication_matched_prr,
    run_reporter_stratified,
    run_stimulated_reporting,
    run_time_to_onset,
)
from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.llm.adapters import FakeAdapter
from hindsight.llm.gateway import ModelGateway
from hindsight.orchestrator.journal import StepJournal
from hindsight.orchestrator.workflows import ReplayConfig, Workflow


def test_judge_prompt_includes_all_seven_test_results() -> None:
    gw = ModelGateway(adapter=FakeAdapter())
    judge = JudgeAgent(gw)
    seven_tests = [
        {"test_name": f"test_{i}", "evidence_id": f"ev_{i:02d}", "status": "EVALUABLE", "prr": 2.5}
        for i in range(1, 8)
    ]
    prompt = judge.prompt(
        drug="DRUGA",
        event="syncope",
        stats={},
        features={},
        objections=[],
        rebuttals=[],
        test_results=seven_tests,
        label={},
        literature={},
        mechanism={},
    )
    for i in range(1, 8):
        assert f"test_{i}" in prompt, f"missing test_{i} in Judge prompt"
    marker = "FalsificationTests: "
    line = next(ln for ln in prompt.splitlines() if ln.startswith(marker))
    parsed = json.loads(line[len(marker) :])
    assert len(parsed) == 7


def test_all_seven_falsification_tests_return_not_evaluable_on_sparse_data() -> None:
    cases = [{"primaryid": 1, "caseid": 1, "fda_dt": "2018-01-10", "occp_cod": "CN"}]
    drug_rows = [{"primaryid": 1, "caseid": 1, "drugname": "DRUGA", "role_cod": "PS"}]
    reac_rows = [{"primaryid": 1, "caseid": 1, "pt": "Syncope"}]
    aliases = {"DRUGA"}

    r1 = run_indication_matched_prr(
        drug="DRUGA",
        event="syncope",
        as_of="2018-06-30",
        indication="cancer",
        cases=cases,
        drug_rows=drug_rows,
        reac_rows=reac_rows,
        indi_rows=[],
        target_aliases=aliases,
    )
    assert r1["status"] == "NOT_EVALUABLE"
    assert r1["survived"] is None

    r2 = run_exclude_cosuspect(
        drug="DRUGA",
        event="syncope",
        as_of="2018-06-30",
        cosuspect_drug="DRUGB",
        cases=cases,
        drug_rows=drug_rows,
        reac_rows=reac_rows,
        target_aliases=aliases,
    )
    assert r2["status"] == "NOT_EVALUABLE"
    assert r2["survived"] is None

    r3 = run_reporter_stratified(
        drug="DRUGA",
        event="syncope",
        as_of="2018-06-30",
        cases=cases,
        drug_rows=drug_rows,
        reac_rows=reac_rows,
        target_aliases=aliases,
    )
    assert r3["status"] == "NOT_EVALUABLE"
    assert r3["survived_in_hp"] is None

    r4 = run_dechallenge_rechallenge(
        drug="DRUGA",
        event="syncope",
        as_of="2018-06-30",
        cases=cases,
        drug_rows=drug_rows,
        reac_rows=reac_rows,
        target_aliases=aliases,
    )
    assert r4["status"] == "NOT_EVALUABLE"

    r5 = run_time_to_onset(
        drug="DRUGA",
        event="syncope",
        as_of="2018-06-30",
        cases=cases,
        drug_rows=drug_rows,
        reac_rows=reac_rows,
        ther_rows=[],
        target_aliases=aliases,
    )
    assert r5["status"] == "NOT_EVALUABLE"

    r6 = run_duplicate_robust(
        drug="DRUGA",
        event="syncope",
        as_of="2018-06-30",
        cases=cases,
        drug_rows=drug_rows,
        reac_rows=reac_rows,
        target_aliases=aliases,
    )
    assert r6["status"] == "NOT_EVALUABLE"
    assert r6["survived"] is None

    r7 = run_stimulated_reporting(
        drug="DRUGA",
        event="syncope",
        as_of="2018-06-30",
        quarterly_counts=[{"quarter": "2018Q1", "a": 5}],
        pubmed_records=[],
    )
    assert r7["status"] == "NOT_EVALUABLE"
    assert r7["stimulated_flag"] is None


def test_skeptic_and_advocate_failures_excluded_and_retried(tmp_path: pathlib.Path) -> None:
    bundle = {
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

    class _RoleFailAdapter(FakeAdapter):
        def __init__(self) -> None:
            super().__init__(
                outputs={
                    "triage": {"signals": []},
                    "mechanism": {
                        "plausibility": "possible",
                        "rationale": "ok",
                        "quote": "",
                        "evidence_ids": [],
                    },
                    "List typed objections": lambda _p, _pr: {
                        "objections": [
                            {
                                "type": "small_numbers",
                                "severity": 2,
                                "description": "low count",
                                "evidence_ids": ["E1"],
                            }
                        ],
                        "test_request": [],
                    },
                    "Optional counter_tests": {
                        "rebuttals": [],
                        "overall_assessment": "ok",
                        "counter_tests": [],
                    },
                    "Return decision": {
                        "decision": "MONITOR",
                        "confidence": "medium",
                        "reasons": [],
                        "p_label_change_24m": 0.2,
                        "cited_test_evidence_ids": [],
                    },
                }
            )
            self.fail_target = "skeptic"

        def complete(
            self,
            prompt: str,
            model_id: str,
            parameters: dict[str, Any],
            schema: dict[str, Any] | None = None,
            timeout_s: float = 30.0,
        ) -> dict[str, Any]:
            first_line = str(parameters.get("system", "")).splitlines()[0].lower()
            if self.fail_target and self.fail_target in first_line:
                raise RuntimeError(f"{self.fail_target} timeout")
            return super().complete(
                prompt, model_id, parameters, schema=schema, timeout_s=timeout_s
            )

    gw = TimeLockGateway(str(tmp_path / "gw.db"))
    engine = create_engine(f"sqlite:///{(tmp_path / 'j.db').as_posix()}")
    journal = StepJournal(engine)
    adapter = _RoleFailAdapter()
    cfg = ReplayConfig(
        run_id="r_sk_adv",
        drug_set=["TESTDRUG"],
        T="2018-06-30",
        arm="B3",
        lag_days=0,
        candidate_rule="all",
        a_min=1,
        enable_stage_a_filters=False,
    )

    wf1 = Workflow(gateway=gw, model_gateway=ModelGateway(adapter=adapter), journal=journal)
    res1 = wf1.replay(cfg, faers_bundle=bundle)
    assert res1["dossiers"][0]["decision"] == "SKEPTIC_FAILED"
    assert res1["skeptic_failed_count"] == 1
    assert res1["excluded_from_paired_count"] == 1
    assert res1["role_failures"]["skeptic"] == 1
    m1 = evaluate_arm_results("B3", [{**res1, "drug": "TESTDRUG", "wall_clock_s": 0.1}], [])
    assert m1["skeptic_failed_count"] == 1
    assert m1["excluded_from_paired_count"] == 1
    assert m1["arm_valid"] is False

    # Now let skeptic succeed but fail advocate -> ADVOCATE_FAILED
    adapter.fail_target = "advocate"
    wf2 = Workflow(gateway=gw, model_gateway=ModelGateway(adapter=adapter), journal=journal)
    res2 = wf2.replay(cfg, faers_bundle=bundle)
    assert res2["dossiers"][0]["decision"] == "ADVOCATE_FAILED"
    assert res2["advocate_failed_count"] == 1
    assert res2["role_failures"]["advocate"] == 1

    # Now both succeed -> normal verdict and all steps completed!
    adapter.fail_target = ""
    wf3 = Workflow(gateway=gw, model_gateway=ModelGateway(adapter=adapter), journal=journal)
    res3 = wf3.replay(cfg, faers_bundle=bundle)
    assert res3["dossiers"][0]["decision"] == "MONITOR"
    assert res3["excluded_from_paired_count"] == 0
    assert res3["role_failures"] == {}
    gw.close()
    engine.dispose()
