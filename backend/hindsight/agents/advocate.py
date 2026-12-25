"""Advocate agent: argues the strongest case for investigation, answering Skeptic objections."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from hindsight.agents.base import Agent
from hindsight.agents.compact import EvidenceAliasTable, compact_json
from hindsight.agents.skeptic import TestRequest
from hindsight.llm.gateway import ModelGateway


class Rebuttal(BaseModel):
    objection_type: str = ""
    rebuttal: str = ""
    evidence_ids: list[str] = Field(default_factory=list)


class AdvocateOutput(BaseModel):
    rebuttals: list[Rebuttal] = Field(default_factory=list)
    overall_assessment: str = ""
    counter_tests: list[TestRequest] = Field(default_factory=list, max_length=2)


class AdvocateAgent(Agent[AdvocateOutput]):
    name = "advocate"
    version = "v1"

    def __init__(
        self,
        model_gateway: ModelGateway,
        model_id: str | None = None,
        adapter_override: Any = None,
    ):
        super().__init__(
            model_gateway, AdvocateOutput, model_id=model_id, adapter_override=adapter_override
        )

    def build_aliases(self, inputs: dict[str, Any]) -> EvidenceAliasTable | None:
        table = EvidenceAliasTable()
        table.alias_list(list(inputs.get("evidence") or []))
        for o in inputs.get("objections") or []:
            if isinstance(o, dict):
                table.alias_list(list(o.get("evidence_ids") or []))
        return table if len(table) > 0 else None

    def prompt(self, **kwargs: Any) -> str:
        objections = kwargs.get("objections", [])
        evidence = kwargs.get("evidence", [])
        aliases: EvidenceAliasTable | None = kwargs.get("_aliases")
        e_tags = aliases.alias_list(list(evidence)) if aliases else list(evidence)
        lines = ["Objections:"]
        for o in objections:
            desc = str(o.get("description", ""))[:160]
            lines.append(f"- {o.get('type', '')} (S{o.get('severity')}): {desc}")
        test_results = kwargs.get("test_results") or []
        falsify = bool(kwargs.get("falsification_enabled", False))
        if test_results:
            compact_tr = [
                {k: v for k, v in tr.items() if k not in ("source_id", "source_date")}
                for tr in test_results[:5]
            ]
            if aliases:
                for tr in compact_tr:
                    if tr.get("evidence_id"):
                        tr["evidence_id"] = aliases.alias(str(tr["evidence_id"]))
            lines.append(f"Executed falsification tests: {compact_json(compact_tr)}")
        if falsify:
            lines.append("Optional counter_tests (max 2) from the 7 falsification tests.")
        lines.append(f"Verified E# IDs: {','.join(e_tags)}")
        lines.append("Rebut concisely (<=20 words each) citing exact E# IDs.")
        return "\n".join(lines)

    def build_inputs(self, **kwargs: Any) -> dict[str, Any]:
        return {
            "objections": kwargs.get("objections", []),
            "evidence": kwargs.get("evidence", []),
            "test_results": kwargs.get("test_results", []),
            "falsification_enabled": bool(kwargs.get("falsification_enabled", False)),
            "as_of": kwargs.get("as_of", ""),
        }

    def extract_claims(
        self, parsed: AdvocateOutput, inputs: dict[str, Any]
    ) -> list[dict[str, Any]]:
        return [
            {
                "claim": r.rebuttal,
                "rebuttal": r.rebuttal,
                "objection_type": r.objection_type,
                "evidence_ids": r.evidence_ids,
                "require_evidence": True,
            }
            for r in parsed.rebuttals
        ]

    def drop_unverified_claims(
        self, parsed: AdvocateOutput, dropped: list[dict[str, Any]]
    ) -> AdvocateOutput:
        bad = {(d.get("objection_type"), d.get("rebuttal")) for d in dropped}
        kept = [r for r in parsed.rebuttals if (r.objection_type, r.rebuttal) not in bad]
        return AdvocateOutput(
            rebuttals=kept,
            overall_assessment=parsed.overall_assessment,
            counter_tests=parsed.counter_tests[:2],
        )


__all__ = ["AdvocateAgent", "AdvocateOutput", "Rebuttal"]
