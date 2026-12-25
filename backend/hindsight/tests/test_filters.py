"""Tests for deterministic Stage A non-ADR filters and MedDRA-to-label synonym expansion."""

from __future__ import annotations

from hindsight.agents.label import LabelAgent
from hindsight.llm.adapters import FakeAdapter
from hindsight.llm.gateway import ModelGateway
from hindsight.stats.filters import (
    build_drug_top_indications,
    classify_stage_a_candidate,
    is_product_or_error_pt,
    is_progression_or_inefficacy_pt,
)


def test_product_issue_and_progression_filters() -> None:
    assert is_product_or_error_pt("recalled product")
    assert is_product_or_error_pt("product quality issue")
    assert is_product_or_error_pt("off label use")
    assert is_product_or_error_pt("drug dose omission")
    assert not is_product_or_error_pt("hepatotoxicity")

    assert is_progression_or_inefficacy_pt("neoplasm progression")
    assert is_progression_or_inefficacy_pt("disease progression")
    assert is_progression_or_inefficacy_pt("drug ineffective")
    assert not is_progression_or_inefficacy_pt("neutropenia")


def test_indication_overlap_and_top_drug_filter() -> None:
    indi_by_case = {
        1: [{"indi_pt": "Plasma cell myeloma"}],
        2: [{"indi_pt": "Plasma cell myeloma"}],
        3: [{"indi_pt": "Multiple myeloma"}],
        4: [{"indi_pt": "Plasma cell myeloma"}],
        5: [{"indi_pt": "Percutaneous coronary intervention"}],
        6: [{"indi_pt": "Percutaneous coronary intervention"}],
    }
    top_myeloma = build_drug_top_indications({1, 2, 3, 4}, indi_by_case)
    drop_r, frac = classify_stage_a_candidate(
        "plasma cell myeloma", {1, 2, 3, 4}, indi_by_case, top_myeloma
    )
    assert drop_r is not None and "indication" in drop_r
    assert frac >= 0.7

    top_pci = build_drug_top_indications({5, 6}, indi_by_case)
    drop_stent, _ = classify_stage_a_candidate(
        "vascular stent thrombosis", {5, 6}, indi_by_case, top_pci
    )
    assert drop_stent == "procedure_or_device_setting_complication"

    keep_r, keep_frac = classify_stage_a_candidate(
        "diarrhoea", {1, 2, 3, 4}, indi_by_case, top_myeloma
    )
    assert keep_r is None
    assert keep_frac == 0.0


def test_label_synonym_bridge_catches_photopsia_as_phosphenes() -> None:
    agent = LabelAgent(ModelGateway(adapter=FakeAdapter()))
    rec = {
        "evidence_id": "ev_iva",
        "sections": {
            "Adverse Reactions": (
                "Most common adverse reactions occurring in >= 1% of patients are bradycardia, "
                "hypertension, atrial fibrillation and luminous phenomena (phosphenes)."
            )
        },
    }
    out = agent.investigate(rec, event="photopsia", as_of="2026-09-30")
    assert out.status == "LABELED"
    assert out.section == "Adverse Reactions"
    assert "phosphenes" in out.quote.lower()
