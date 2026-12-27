"""Mechanism agent: biological plausibility from drug class/target as of T."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from hindsight.agents.base import Agent
from hindsight.agents.compact import EvidenceAliasTable, compact_json
from hindsight.agents.sanitizer import sanitize_untrusted_text
from hindsight.llm.gateway import ModelGateway


class MechanismOutput(BaseModel):
    plausibility: str = Field(..., pattern="^(plausible|possible|implausible|unknown)$")
    rationale: str = ""
    quote: str = ""
    evidence_ids: list[str] = Field(default_factory=list)


class MechanismAgent(Agent[MechanismOutput]):
    name = "mechanism"
    version = "v1"

    def __init__(
        self,
        model_gateway: ModelGateway,
        model_id: str | None = None,
        adapter_override: Any = None,
    ):
        super().__init__(
            model_gateway, MechanismOutput, model_id=model_id, adapter_override=adapter_override
        )

    def build_aliases(self, inputs: dict[str, Any]) -> EvidenceAliasTable | None:
        table = EvidenceAliasTable()
        for item in inputs.get("evidence", []):
            if isinstance(item, dict) and item.get("evidence_id"):
                table.alias(str(item["evidence_id"]))
        return table if len(table) > 0 else None

    def prompt(self, **kwargs: Any) -> str:
        drug = str(kwargs.get("drug", ""))
        drug_class = str(kwargs.get("drug_class", ""))
        mechanism = str(kwargs.get("mechanism", ""))
        event = str(kwargs.get("event", ""))
        aliases: EvidenceAliasTable | None = kwargs.get("_aliases")
        ev_slim = []
        allowed_ids: list[str] = []
        for item in kwargs.get("evidence", []):
            if not isinstance(item, dict):
                continue
            raw_eid = str(item.get("evidence_id", ""))
            e_tag = aliases.alias(raw_eid) if (aliases and raw_eid) else raw_eid
            if e_tag:
                allowed_ids.append(e_tag)
            ev_slim.append(
                {
                    "e": e_tag,
                    "t": str(item.get("text", ""))[:500],
                }
            )
        san = sanitize_untrusted_text(compact_json(ev_slim), source_label="mechanism_evidence")
        id_clause = (
            f" Allowed E# IDs: {', '.join(allowed_ids)} (do NOT invent other IDs)."
            if allowed_ids
            else ""
        )
        return (
            f"Drug: {drug} | Class: {drug_class} | Mech: {mechanism} | Event: {event}\n"
            f"Evidence:\n{san.wrapped_text}\n"
            "Return plausibility (plausible/possible/implausible/unknown), concise rationale, "
            "an exact contiguous verbatim quote copied from evidence 't' (no paraphrasing or "
            "ellipsis), and exact E# evidence_ids."
            + id_clause
        )

    def build_inputs(self, **kwargs: Any) -> dict[str, Any]:
        return {
            "drug": kwargs.get("drug", ""),
            "drug_class": kwargs.get("drug_class", ""),
            "mechanism": kwargs.get("mechanism", ""),
            "event": kwargs.get("event", ""),
            "evidence": kwargs.get("evidence", []),
            "as_of": kwargs.get("as_of", ""),
        }

    def extract_claims(
        self, parsed: MechanismOutput, inputs: dict[str, Any]
    ) -> list[dict[str, Any]]:
        if parsed.plausibility == "unknown" and not parsed.evidence_ids:
            return []
        return [
            {
                "claim": parsed.rationale,
                "quote": parsed.quote,
                "evidence_ids": parsed.evidence_ids,
                "require_evidence": True,
            }
        ]

    def drop_unverified_claims(
        self, parsed: MechanismOutput, dropped: list[dict[str, Any]]
    ) -> MechanismOutput:
        if dropped:
            return MechanismOutput(
                plausibility="unknown",
                rationale="Unverified mechanistic claims dropped.",
                quote="",
                evidence_ids=[],
            )
        return parsed


__all__ = ["MechanismAgent", "MechanismOutput"]
