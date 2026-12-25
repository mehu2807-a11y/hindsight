"""Tests for Step 2: ALREADY_LABELED routing, safety-section restriction, and loose synonyms."""

from __future__ import annotations

import importlib.util
import pathlib
from typing import Any

from sqlalchemy import create_engine

from hindsight.agents.label import LabelAgent, expand_label_synonyms
from hindsight.eval.metrics import evaluate_arm_results
from hindsight.eval.reference import Positive
from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.llm.adapters import FakeAdapter
from hindsight.llm.cache import ResponseCache
from hindsight.llm.gateway import ModelGateway
from hindsight.orchestrator.journal import StepJournal
from hindsight.orchestrator.workflows import ReplayConfig, Workflow

ROOT = pathlib.Path(__file__).resolve().parents[3]


def _load_make_ledger() -> Any:
    spec = importlib.util.spec_from_file_location(
        "make_ledger_test_mod", ROOT / "scripts" / "make_ledger.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_deterministic_match_restricted_to_four_safety_sections() -> None:
    agent = LabelAgent(ModelGateway(adapter=FakeAdapter()))

    # Non-safety sections MUST NOT trigger LABELED
    non_safety = {
        "Indications and Usage": "Indicated for severe nausea and vomiting.",
        "Clinical Pharmacology": "May affect transient nausea signaling pathways.",
        "Overdosage": "Overdosage can produce nausea.",
        "Description": "Formulated to minimize nausea.",
        "Patient Counseling Information": "Tell your doctor if you notice nausea.",
    }
    assert (
        agent.deterministic_match("", "nausea", sections_dict=non_safety, evidence_ids=["e1"])
        is None
    )

    # Bracketed raw text in non-safety section MUST NOT trigger LABELED
    raw_non_safety = "[Indications and Usage]\nUsed for nausea.\n\n[Overdosage]\nCauses nausea."
    assert agent.deterministic_match(raw_non_safety, "nausea", evidence_ids=["e1"]) is None

    # All 4 allowed safety sections MUST match
    for sec in (
        "Boxed Warning",
        "Contraindications",
        "Warnings and Precautions",
        "Adverse Reactions",
    ):
        res = agent.deterministic_match(
            "",
            "nausea",
            sections_dict={sec: "Common event: nausea reported in trials."},
            evidence_ids=["e1"],
        )
        assert res is not None and res.status == "LABELED" and res.section == sec


def test_loose_synonyms_removed_and_photopsia_preserved() -> None:
    ast_syns = [s.lower() for s in expand_label_synonyms("asthenia")]
    assert "fatigue" not in ast_syns
    assert "weakness" in ast_syns

    hep_syns = [s.lower() for s in expand_label_synonyms("hepatotoxicity")]
    assert "hepatitis" not in hep_syns
    assert "liver injury" in hep_syns

    ed_syns = [s.lower() for s in expand_label_synonyms("edema")]
    oe_syns = [s.lower() for s in expand_label_synonyms("oedema")]
    assert "swelling" not in ed_syns
    assert "swelling" not in oe_syns

    ph_syns = [s.lower() for s in expand_label_synonyms("photopsia")]
    assert "phosphenes" in ph_syns
    assert "luminous phenomena" in ph_syns

    agent = LabelAgent(ModelGateway(adapter=FakeAdapter()))
    assert (
        agent.deterministic_match(
            "",
            "asthenia",
            sections_dict={"Adverse Reactions": "Patients frequently reported fatigue."},
            evidence_ids=["e1"],
        )
        is None
    )
    assert (
        agent.deterministic_match(
            "",
            "hepatotoxicity",
            sections_dict={"Warnings and Precautions": "Cases of viral hepatitis occurred."},
            evidence_ids=["e1"],
        )
        is None
    )
    assert (
        agent.deterministic_match(
            "",
            "edema",
            sections_dict={"Adverse Reactions": "Mild facial swelling was observed."},
            evidence_ids=["e1"],
        )
        is None
    )


def test_workflow_routes_labeled_to_already_labeled_and_skips_debate(
    tmp_path: pathlib.Path,
) -> None:
    calls_seen: list[str] = []

    def _track(role: str, payload: dict[str, Any]) -> Any:
        def _fn(prompt: str, params: dict[str, Any]) -> dict[str, Any]:
            calls_seen.append(role)
            return payload

        return _fn

    adapter = FakeAdapter(
        outputs={
            "K=": _track(
                "triage",
                {
                    "signals": [
                        {
                            "drug": "DRUGZ",
                            "event": "photopsia",
                            "reason": "signal",
                            "evidence_ids": [],
                            "priority_score": 1.0,
                        }
                    ],
                    "fallback_used": False,
                },
            ),
            "Objections": _track("skeptic", {"objections": []}),
            "Rebut": _track("advocate", {"rebuttals": [], "overall_assessment": ""}),
            "decision (INVESTIGATE": _track(
                "judge",
                {
                    "decision": "INVESTIGATE",
                    "confidence": "high",
                    "reasons": [],
                    "ic025": 2.0,
                    "a": 4,
                },
            ),
            "plausibility": _track(
                "mechanism",
                {"plausibility": "unknown", "rationale": "", "quote": "", "evidence_ids": []},
            ),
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
    demo = [
        {"primaryid": i, "caseid": i, "caseversion": 1, "fda_dt": "20180101"}
        for i in range(1, 5)
    ]
    drug = [
        {"primaryid": i, "caseid": i, "role_cod": "PS", "prod_ai": "DRUGZ"}
        for i in range(1, 5)
    ]
    reac = [{"primaryid": i, "caseid": i, "pt": "Photopsia"} for i in range(1, 5)]
    labels = {
        "DRUGZ": {
            "source_id": "dailymed:dz:v1",
            "source_date": "2017-01-01",
            "sections": {"Adverse Reactions": "Luminous phenomena (phosphenes) occurred."},
        }
    }
    res = wf.replay(
        ReplayConfig(
            drug_set=["DRUGZ"],
            T="2019-06-30",
            alert_budget_k=5,
            lag_days=0,
            a_min=3,
            candidate_rule="all",
        ),
        faers_bundle={"demo": demo, "drug": drug, "reac": reac},
        labels_by_drug=labels,
    )
    assert res["dossier_count"] == 1
    assert res["already_labeled_count"] == 1
    assert res["dossiers"][0]["decision"] == "ALREADY_LABELED"
    assert "skeptic" not in calls_seen
    assert "advocate" not in calls_seen
    assert "judge" not in calls_seen
    gw.close()


def test_metrics_and_ledger_exclude_already_labeled_and_count_separately() -> None:
    positives = [
        Positive(
            drug="DRUGZ", pt_set=["photopsia"], section="Adverse Reactions", label_date="2020-01-01"
        ),
        Positive(
            drug="DRUGZ", pt_set=["syncope"], section="Warnings", label_date="2020-01-01"
        ),
    ]
    replays = [
        {
            "drug": "DRUGZ",
            "as_of": "2019-01-01",
            "wall_clock_s": 0.5,
            "dossiers": [
                {
                    "drug": "DRUGZ",
                    "event": "photopsia",
                    "decision": "ALREADY_LABELED",
                    "priority_score": [0, 3, 5.0, 50],
                },
                {
                    "drug": "DRUGZ",
                    "event": "syncope",
                    "decision": "INVESTIGATE",
                    "priority_score": [3, 3, 2.0, 10],
                },
            ],
            "model_stats": {"total_cost_usd": 0.01, "total_calls": 2},
            "verifier_rejections": 0,
        }
    ]
    m = evaluate_arm_results("B3", replays, positives, k=1)
    # With k=1, photopsia (ALREADY_LABELED) must NOT consume the slot or count as a candidate
    assert m["already_labeled_count"] == 1
    assert m["n_dossiers"] == 1
    assert m["sensitivity"] == 0.5
    assert m["precision_at_k_lower_bound"] == 1.0

    ml = _load_make_ledger()
    kept, excluded = ml.split_ledger_predictions(
        replays[0]["dossiers"], "DRUGZ", "2026-09-30", "run1"
    )
    assert len(kept) == 1 and kept[0]["pt"] == "syncope"
    assert len(excluded) == 1 and excluded[0]["pt"] == "photopsia"
