"""Skeptic agent: list of typed objections with severity 1-3 and cited evidence IDs."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from hindsight.agents.base import Agent
from hindsight.agents.compact import (
    EvidenceAliasTable,
    compact_features,
    compact_label,
    compact_lit,
    compact_stats,
)
from hindsight.llm.gateway import ModelGateway
from hindsight.orchestrator.commitments import Commitment, format_menu_for_prompt


class TestRequest(BaseModel):
    test_name: str = Field(
        ...,
        pattern=(
            "^(indication_matched_prr|exclude_cosuspect|reporter_stratified|"
            "dechallenge_rechallenge|time_to_onset|duplicate_robust|stimulated_reporting)$"
        ),
    )
    params: dict[str, Any] = Field(default_factory=dict)
    commitment: Commitment | None = None


class Objection(BaseModel):
    type: str = Field(
        ...,
        pattern="^(confounding_by_indication|co_medication|duplicates|notoriety_or_stimulated_reporting|reporter_mix|small_numbers|already_labeled|class_effect_known|other)$",
    )
    severity: int = Field(..., ge=1, le=3)
    description: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    test_request: TestRequest | None = None


class SkepticOutput(BaseModel):
    objections: list[Objection] = Field(default_factory=list)
    test_request: list[TestRequest] = Field(default_factory=list, max_length=3)
    commitments: list[Commitment] = Field(default_factory=list, max_length=3)


class SkepticAgent(Agent[SkepticOutput]):
    name = "skeptic"
    version = "v1"

    def __init__(
        self,
        model_gateway: ModelGateway,
        model_id: str | None = None,
        adapter_override: Any = None,
    ):
        super().__init__(
            model_gateway, SkepticOutput, model_id=model_id, adapter_override=adapter_override
        )

    def build_aliases(self, inputs: dict[str, Any]) -> EvidenceAliasTable | None:
        table = EvidenceAliasTable()
        st = inputs.get("stats") or {}
        ft = inputs.get("features") or {}
        if st.get("evidence_id"):
            table.alias(str(st["evidence_id"]))
        if ft.get("evidence_id"):
            table.alias(str(ft["evidence_id"]))
        lbl = inputs.get("label") or {}
        table.alias_list(list(lbl.get("evidence_ids") or []))
        lit = inputs.get("literature") or {}
        for ev in lit.get("evidence") or []:
            if isinstance(ev, dict) and ev.get("evidence_id"):
                table.alias(str(ev["evidence_id"]))
        return table if len(table) > 0 else None

    def prompt(self, **kwargs: Any) -> str:
        aliases: EvidenceAliasTable | None = kwargs.get("_aliases")
        falsify = bool(kwargs.get("falsification_enabled", False))
        lessons = kwargs.get("lessons") or []
        lesson_block = (
            "Past lessons (source_date<=T): " + "; ".join(str(x) for x in lessons[:3]) + "\n"
            if lessons
            else ""
        )
        test_hint = (
            " The falsification tests have NOT run yet. Populate test_request (max 3) and "
            "binding commitments (max 3, locked BEFORE tests execute) using ONLY this fixed "
            "menu (cap=MONITOR|DISMISS): "
            f"{format_menu_for_prompt()}."
            if falsify
            else ""
        )
        return (
            f"{lesson_block}"
            f"Stats: {compact_stats(kwargs.get('stats'), aliases)}\n"
            f"Features: {compact_features(kwargs.get('features'), aliases)}\n"
            f"Label: {compact_label(kwargs.get('label'), aliases)}\n"
            f"Lit: {compact_lit(kwargs.get('literature'), aliases)}\n"
            f"List typed objections (severity 1-3, concise description) citing exact E# IDs."
            f"{test_hint}"
        )

    def build_inputs(self, **kwargs: Any) -> dict[str, Any]:
        return {
            "stats": kwargs.get("stats", {}),
            "features": kwargs.get("features", {}),
            "label": kwargs.get("label", {}),
            "literature": kwargs.get("literature", {}),
            "falsification_enabled": bool(kwargs.get("falsification_enabled", False)),
            "lessons": list(kwargs.get("lessons") or []),
            "as_of": kwargs.get("as_of", ""),
        }

    def extract_claims(self, parsed: SkepticOutput, inputs: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            {
                "claim": o.description,
                "description": o.description,
                "type": o.type,
                "evidence_ids": o.evidence_ids,
                "require_evidence": True,
            }
            for o in parsed.objections
        ]

    def drop_unverified_claims(
        self, parsed: SkepticOutput, dropped: list[dict[str, Any]]
    ) -> SkepticOutput:
        bad = {(d.get("type"), d.get("description")) for d in dropped}
        kept = [o for o in parsed.objections if (o.type, o.description) not in bad]
        return SkepticOutput(
            objections=kept,
            test_request=parsed.test_request[:3],
            commitments=parsed.commitments[:3],
        )


__all__ = ["Commitment", "Objection", "SkepticAgent", "SkepticOutput", "TestRequest"]
