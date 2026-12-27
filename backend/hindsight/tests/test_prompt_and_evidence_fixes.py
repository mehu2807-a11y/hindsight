"""Tests for agent citation prompt hardening and EVIDENCE.md claims_check compatibility."""

from __future__ import annotations

import pathlib

from hindsight.agents.compact import EvidenceAliasTable
from hindsight.agents.judge import JudgeAgent
from hindsight.agents.literature import LiteratureAgent
from hindsight.agents.mechanism import MechanismAgent
from hindsight.eval.metrics import write_evidence_md
from hindsight.llm.adapters import FakeAdapter
from hindsight.llm.gateway import ModelGateway


def test_agent_prompts_pin_allowed_aliases_and_verbatim_quotes() -> None:
    mg = ModelGateway(adapter=FakeAdapter())
    t = EvidenceAliasTable()
    e1 = t.alias("raw_id_1")
    e2 = t.alias("raw_id_2")

    lit_p = LiteratureAgent(mg).prompt(
        drug="DRUGX",
        event="rash",
        abstracts=[
            {"pmid": "1", "title": "T1", "abstract": "Exact quote text.", "evidence_id": "raw_id_1"}
        ],
        _aliases=t,
    )
    assert f"Allowed evidence_id values: {e1}" in lit_p
    assert "contiguous verbatim substring" in lit_p

    mech_p = MechanismAgent(mg).prompt(
        drug="DRUGX",
        drug_class="Kinase",
        mechanism="Inhibitor",
        event="rash",
        evidence=[{"evidence_id": "raw_id_1", "text": "Target inhibition"}],
        _aliases=t,
    )
    assert f"Allowed E# IDs: {e1}" in mech_p
    assert "contiguous verbatim quote" in mech_p

    judge_p = JudgeAgent(mg).prompt(
        drug="DRUGX",
        event="rash",
        stats={"evidence_id": "raw_id_1"},
        features={"evidence_id": "raw_id_2"},
        _aliases=t,
    )
    assert f"Allowed E# IDs ONLY: {e1}, {e2}" in judge_p
    assert "Never invent any other E# ID" in judge_p


def test_write_evidence_md_contains_no_forbidden_synthetic_marker(
    tmp_path: pathlib.Path,
) -> None:
    out = tmp_path / "EVIDENCE.md"
    write_evidence_md(
        out,
        results_by_arm={},
        manifest={"protocol_id": "hindsight_v1", "protocol_commit": "unfrozen"},
        injection_summary={"total": 20, "neutralized": 20},
    )
    assert "synthetic_" not in out.read_text(encoding="utf-8").lower()
