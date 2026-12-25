"""TASK 1 safety net: characterization snapshot for Workflow.replay with FakeAdapter.

Covers arms B1, B3, B3F, and B3F_RAND on a fixed deterministic fixture. Strips only
non-deterministic fields (run_id, dossier_id, timestamps, wall timings, evidence hashes
derived from run_id) and asserts exact normalized output equality against the stored
snapshot fixture.
"""

from __future__ import annotations

import json
import pathlib
from typing import Any

from sqlalchemy import create_engine

from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.llm.adapters import FakeAdapter
from hindsight.llm.gateway import ModelGateway
from hindsight.orchestrator.journal import StepJournal
from hindsight.orchestrator.workflows import ReplayConfig, Workflow

SNAPSHOT_PATH = pathlib.Path(__file__).resolve().parent / "fixtures" / "replay_char_snapshot.json"


def fixed_bundle() -> dict[str, Any]:
    demo = [
        {"primaryid": i, "caseid": i, "fda_dt": "2018-01-10", "occp_cod": "MD"}
        for i in range(1, 31)
    ]
    drug: list[dict[str, Any]] = []
    reac: list[dict[str, Any]] = []
    indi: list[dict[str, Any]] = []
    for i in range(1, 6):
        drug.append(
            {
                "primaryid": i,
                "caseid": i,
                "drugname": "CHARDRUG",
                "role_cod": "PS",
                "dechal": "Y",
            }
        )
        reac.append({"primaryid": i, "caseid": i, "pt": "Syncope"})
        indi.append({"primaryid": i, "caseid": i, "indi_pt": "Myeloma"})
    for i in range(6, 11):
        drug.append(
            {
                "primaryid": i,
                "caseid": i,
                "drugname": "CHARDRUG",
                "role_cod": "PS",
                "dechal": "N",
            }
        )
        reac.append({"primaryid": i, "caseid": i, "pt": "Headache"})
        indi.append({"primaryid": i, "caseid": i, "indi_pt": "Myeloma"})
    for i in range(11, 31):
        drug.append({"primaryid": i, "caseid": i, "drugname": "OTHERDRUG", "role_cod": "PS"})
        reac.append({"primaryid": i, "caseid": i, "pt": "Syncope" if i == 11 else "Nausea"})
        indi.append({"primaryid": i, "caseid": i, "indi_pt": "Myeloma"})
    return {"demo": demo, "drug": drug, "reac": reac, "indi": indi}


def fixed_fake_adapter() -> FakeAdapter:
    return FakeAdapter(
        outputs={
            "triage": {"signals": []},
            "mechanism": {
                "plausibility": "possible",
                "rationale": "mechanistically possible",
                "quote": "",
                "evidence_ids": [],
            },
            "List typed objections": {
                "objections": [
                    {
                        "type": "confounding_by_indication",
                        "severity": 2,
                        "description": "check indication match",
                        "evidence_ids": ["E1"],
                    }
                ],
                "test_request": [
                    {"test_name": "indication_matched_prr", "params": {"indication": "myeloma"}}
                ],
                "commitments": [
                    {
                        "test_name": "indication_matched_prr",
                        "params": {"indication": "myeloma"},
                        "field": "prr",
                        "op": "<",
                        "value": 2.0,
                        "cap": "MONITOR",
                        "rationale": "indication artefact",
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
                "confidence": "medium",
                "reasons": [],
                "p_label_change_24m": 0.55,
                "cited_test_evidence_ids": [],
            },
        }
    )


def _strip_volatile(obj: Any) -> Any:
    drop_keys = {
        "run_id",
        "dossier_id",
        "locked_at",
        "created_at",
        "updated_at",
        "step_timings_ms",
        "step_timing_by_role_ms",
        "wall_clock_s",
        "time_lock_receipt",
    }
    if isinstance(obj, dict):
        return {k: _strip_volatile(v) for k, v in sorted(obj.items()) if k not in drop_keys}
    if isinstance(obj, list):
        return [_strip_volatile(x) for x in obj]
    return obj


def _run_arms(tmp_path: pathlib.Path) -> dict[str, Any]:
    out: dict[str, Any] = {}
    bundle = fixed_bundle()
    for arm in ("B1", "B3", "B3F", "B3F_RAND"):
        sub = tmp_path / arm
        sub.mkdir(parents=True, exist_ok=True)
        gw = TimeLockGateway(str(sub / "gw.db"))
        engine = create_engine(f"sqlite:///{(sub / 'j.db').as_posix()}")
        journal = StepJournal(engine)
        wf = Workflow(
            gateway=gw,
            model_gateway=ModelGateway(adapter=fixed_fake_adapter()),
            journal=journal,
        )
        res = wf.replay(
            ReplayConfig(
                run_id=f"char_{arm}",
                drug_set=["CHARDRUG"],
                T="2018-06-30",
                arm=arm,
                lag_days=0,
                candidate_rule="all",
                a_min=1,
                enable_stage_a_filters=False,
                rand_test_budget=1,
                rand_seed=42,
            ),
            faers_bundle=bundle,
        )
        out[arm] = _strip_volatile(
            {
                "status": res["status"],
                "arm": res["arm"],
                "dossier_count": res["dossier_count"],
                "already_labeled_count": res["already_labeled_count"],
                "skeptic_failed_count": res["skeptic_failed_count"],
                "advocate_failed_count": res["advocate_failed_count"],
                "judge_failed_count": res["judge_failed_count"],
                "total_tests_executed": res["total_tests_executed"],
                "commitments_made": res["commitments_made"],
                "commitments_failed": res["commitments_failed"],
                "commitments_survived": res["commitments_survived"],
                "commitments_not_evaluable": res["commitments_not_evaluable"],
                "override_attempts": res["override_attempts"],
                "verdicts_changed": res["verdicts_changed"],
                "dossiers": [
                    {
                        "drug": d["drug"],
                        "event": d["event"],
                        "as_of": d["as_of"],
                        "decision": d["decision"],
                        "verdict_raw": d.get("verdict_raw"),
                        "verdict_enforced": d.get("verdict_enforced"),
                        "override_attempt": d.get("override_attempt"),
                        "confidence": d["confidence"],
                        "priority_score": d["priority_score"],
                        "tests_executed_count": d.get("tests_executed_count", 0),
                        "test_names": sorted(
                            str(t.get("test_name", ""))
                            for t in (d.get("falsification_tests") or [])
                        ),
                        "commitment_statuses": [
                            str(c.get("status", "")) for c in (d.get("commitments") or [])
                        ],
                    }
                    for d in res["dossiers"]
                ],
            }
        )
        gw.close()
        engine.dispose()
    return out


def test_workflow_replay_characterization_snapshot(tmp_path: pathlib.Path) -> None:
    actual = _run_arms(tmp_path)
    if not SNAPSHOT_PATH.exists():
        SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
        SNAPSHOT_PATH.write_text(
            json.dumps(actual, indent=2, sort_keys=True), encoding="utf-8", newline="\n"
        )
    expected = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    assert actual == expected
