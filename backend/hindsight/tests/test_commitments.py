"""Tests for Innovation Step 2: fixed menu, lock-before-test ordering, capping, kill/resume."""

from __future__ import annotations

import pathlib
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine

from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.llm.adapters import FakeAdapter
from hindsight.llm.gateway import ModelGateway
from hindsight.orchestrator.commitments import (
    Commitment,
    enforce_commitments,
    evaluate_commitment,
)
from hindsight.orchestrator.journal import StepJournal
from hindsight.orchestrator.workflows import ReplayConfig, Workflow


def _rich_bundle(*, include_signal_survival: bool) -> dict[str, Any]:
    # 5 matched-indication cases on DRUGA + Syncope when surviving; 3 low-PRR cases when failing
    demo = [{"primaryid": i, "caseid": i, "fda_dt": "2018-01-10"} for i in range(1, 31)]
    drug: list[dict[str, Any]] = []
    reac: list[dict[str, Any]] = []
    indi: list[dict[str, Any]] = []
    if include_signal_survival:
        for i in range(1, 6):
            drug.append({"primaryid": i, "caseid": i, "drugname": "TESTDRUG", "role_cod": "PS"})
            reac.append({"primaryid": i, "caseid": i, "pt": "Syncope"})
            indi.append({"primaryid": i, "caseid": i, "indi_pt": "Myeloma"})
        for i in range(6, 11):
            drug.append({"primaryid": i, "caseid": i, "drugname": "TESTDRUG", "role_cod": "PS"})
            reac.append({"primaryid": i, "caseid": i, "pt": "Headache"})
            indi.append({"primaryid": i, "caseid": i, "indi_pt": "Myeloma"})
        for i in range(11, 31):
            drug.append({"primaryid": i, "caseid": i, "drugname": "OTHERDRUG", "role_cod": "PS"})
            reac.append(
                {"primaryid": i, "caseid": i, "pt": "Syncope" if i == 11 else "Nausea"}
            )
            indi.append({"primaryid": i, "caseid": i, "indi_pt": "Myeloma"})
    else:
        # Matched indication PRR < 2.0 (a=3/10=0.3 vs c=10/20=0.5 -> PRR=0.6)
        for i in range(1, 4):
            drug.append({"primaryid": i, "caseid": i, "drugname": "TESTDRUG", "role_cod": "PS"})
            reac.append({"primaryid": i, "caseid": i, "pt": "Syncope"})
            indi.append({"primaryid": i, "caseid": i, "indi_pt": "Myeloma"})
        for i in range(4, 11):
            drug.append({"primaryid": i, "caseid": i, "drugname": "TESTDRUG", "role_cod": "PS"})
            reac.append({"primaryid": i, "caseid": i, "pt": "Headache"})
            indi.append({"primaryid": i, "caseid": i, "indi_pt": "Myeloma"})
        for i in range(11, 31):
            drug.append({"primaryid": i, "caseid": i, "drugname": "OTHERDRUG", "role_cod": "PS"})
            reac.append(
                {"primaryid": i, "caseid": i, "pt": "Syncope" if i <= 20 else "Nausea"}
            )
            indi.append({"primaryid": i, "caseid": i, "indi_pt": "Myeloma"})
    return {"demo": demo, "drug": drug, "reac": reac, "indi": indi}


def test_commitment_rejects_rules_outside_fixed_menu() -> None:
    valid = Commitment(
        test_name="indication_matched_prr",
        params={},
        field="prr",
        op="<",
        value=2.0,
        cap="MONITOR",
        rationale="PRR collapses under indication match",
    )
    assert valid.cap == "MONITOR"

    with pytest.raises(ValidationError):
        Commitment(
            test_name="indication_matched_prr",
            params={},
            field="prr",
            op="<",
            value=9.99,  # not in menu
            cap="MONITOR",
        )
    with pytest.raises(ValidationError):
        Commitment(
            test_name="nonexistent_test",
            params={},
            field="prr",
            op="<",
            value=2.0,
            cap="MONITOR",
        )
    with pytest.raises(ValidationError):
        Commitment(
            test_name="indication_matched_prr",
            params={},
            field="prr",
            op="<",
            value=2.0,
            cap="INVESTIGATE",  # type: ignore[arg-type]
        )


def test_enforce_commitments_caps_only_downward_and_uses_strictest_cap() -> None:
    c_mon = Commitment(
        test_name="indication_matched_prr", field="prr", op="<", value=2.0, cap="MONITOR"
    )
    c_dis = Commitment(
        test_name="duplicate_robust", field="prr", op="<", value=1.5, cap="DISMISS"
    )
    e_fail_mon = evaluate_commitment(
        c_mon, {"status": "EVALUABLE", "prr": 1.2, "evidence_id": "e1"}
    )
    e_fail_dis = evaluate_commitment(
        c_dis, {"status": "EVALUABLE", "prr": 1.1, "evidence_id": "e2"}
    )
    e_surv = evaluate_commitment(c_mon, {"status": "EVALUABLE", "prr": 3.5, "evidence_id": "e3"})
    e_ne = evaluate_commitment(c_mon, {"status": "NOT_EVALUABLE", "prr": None, "evidence_id": "e4"})

    assert e_fail_mon["status"] == "FAILED"
    assert e_fail_dis["status"] == "FAILED"
    assert e_surv["status"] == "SURVIVED"
    assert e_ne["status"] == "NOT_EVALUABLE"

    # FAILED caps INVESTIGATE -> strictest cap DISMISS & logs override attempt
    enf_both = enforce_commitments("INVESTIGATE", [e_fail_mon, e_fail_dis])
    assert enf_both["verdict_raw"] == "INVESTIGATE"
    assert enf_both["verdict_enforced"] == "DISMISS"
    assert enf_both["override_attempt"] is True

    # Enforcement never raises DISMISS -> MONITOR
    enf_no_raise = enforce_commitments("DISMISS", [e_fail_mon])
    assert enf_no_raise["verdict_enforced"] == "DISMISS"
    assert enf_no_raise["override_attempt"] is False

    # SURVIVED and NOT_EVALUABLE never cap INVESTIGATE
    assert enforce_commitments("INVESTIGATE", [e_surv])["verdict_enforced"] == "INVESTIGATE"
    assert enforce_commitments("INVESTIGATE", [e_surv])["override_attempt"] is False
    assert enforce_commitments("INVESTIGATE", [e_ne])["verdict_enforced"] == "INVESTIGATE"
    assert enforce_commitments("INVESTIGATE", [e_ne])["override_attempt"] is False


def test_b3f_journals_commitment_before_test_enforces_and_resumes(tmp_path: pathlib.Path) -> None:
    class _B3FAdapter(FakeAdapter):
        def __init__(self, fail_judge_once: bool = False) -> None:
            super().__init__(
                outputs={
                    "triage": {"signals": []},
                    "mechanism": {
                        "plausibility": "possible",
                        "rationale": "ok",
                        "quote": "",
                        "evidence_ids": [],
                    },
                    "List typed objections": {
                        "objections": [
                            {
                                "type": "confounding_by_indication",
                                "severity": 3,
                                "description": "indication confounding",
                                "evidence_ids": ["E1"],
                            }
                        ],
                        "test_request": [
                            {
                                "test_name": "indication_matched_prr",
                                "params": {"indication": "myeloma"},
                            }
                        ],
                        "commitments": [
                            {
                                "test_name": "indication_matched_prr",
                                "params": {"indication": "myeloma"},
                                "field": "prr",
                                "op": "<",
                                "value": 2.0,
                                "cap": "MONITOR",
                                "rationale": "indication artifact if PRR < 2",
                            }
                        ],
                    },
                    "Optional counter_tests": {
                        "rebuttals": [],
                        "overall_assessment": "ok",
                        "counter_tests": [],
                    },
                    "Return decision": {
                        "decision": "INVESTIGATE",
                        "confidence": "high",
                        "reasons": [],
                        "p_label_change_24m": 0.8,
                        "cited_test_evidence_ids": [],
                    },
                }
            )
            self.fail_judge_once = fail_judge_once

        def complete(
            self,
            prompt: str,
            model_id: str,
            parameters: dict[str, Any],
            schema: dict[str, Any] | None = None,
            timeout_s: float = 30.0,
        ) -> dict[str, Any]:
            if self.fail_judge_once and "return decision" in prompt.lower():
                raise RuntimeError("simulated crash before judge")
            return super().complete(
                prompt, model_id, parameters, schema=schema, timeout_s=timeout_s
            )

    gw = TimeLockGateway(str(tmp_path / "gw.db"))
    engine = create_engine(f"sqlite:///{(tmp_path / 'j.db').as_posix()}")
    journal = StepJournal(engine)
    bundle = _rich_bundle(include_signal_survival=False)
    adapter = _B3FAdapter(fail_judge_once=True)
    cfg = ReplayConfig(
        run_id="r_comm_fail",
        drug_set=["TESTDRUG"],
        T="2018-06-30",
        arm="B3F",
        lag_days=0,
        candidate_rule="all",
        a_min=1,
        enable_stage_a_filters=False,
    )
    # Run 1 crashes at judge (commitment + test already committed)
    wf1 = Workflow(gateway=gw, model_gateway=ModelGateway(adapter=adapter), journal=journal)
    res1 = wf1.replay(cfg, faers_bundle=bundle)
    assert res1["dossiers"][0]["decision"] == "JUDGE_FAILED"

    # Run 2 resumes after kill and produces exact enforced cap + override attempt
    adapter.fail_judge_once = False
    wf2 = Workflow(gateway=gw, model_gateway=ModelGateway(adapter=adapter), journal=journal)
    res2 = wf2.replay(cfg, faers_bundle=bundle)
    by_ev = {d["event"]: d for d in res2["dossiers"]}
    dos = by_ev["syncope"]
    assert dos["verdict_raw"] == "INVESTIGATE"
    assert dos["verdict_enforced"] == "MONITOR"
    assert dos["decision"] == "MONITOR"
    assert dos["override_attempt"] is True
    assert dos["commitments"][0]["status"] == "FAILED"
    # headache has strong PRR -> SURVIVED/NOT_EVALUABLE so stays INVESTIGATE!
    assert by_ev["headache"]["verdict_raw"] == "INVESTIGATE"
    assert by_ev["headache"]["verdict_enforced"] == "INVESTIGATE"
    assert by_ev["headache"]["override_attempt"] is False
    assert res2["override_attempts"] == 1
    assert res2["verdicts_changed"] == 1
    assert res2["commitments_made"] == 2
    assert res2["commitments_failed"] == 1

    # Verify journal ordering invariant: commitment step ID < falsify_skeptic step ID!
    steps = journal.list_steps("r_comm_fail")
    for ev_n in ("headache", "syncope"):
        comm_steps = [s for s in steps if s.step_name == f"commitment_1:TESTDRUG:{ev_n}"]
        test_steps = [s for s in steps if s.step_name == f"falsify_skeptic_1:TESTDRUG:{ev_n}"]
        assert comm_steps and test_steps
        assert comm_steps[0].id < test_steps[0].id

    # Verify OVERRIDE_ATTEMPT logged to gateway audit!
    audit = gw.audit_for_run("r_comm_fail")
    assert any(a["tool"] == "OVERRIDE_ATTEMPT" for a in audit)
    gw.close()
    engine.dispose()
