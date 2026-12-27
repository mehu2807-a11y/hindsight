"""Judge agent: INVESTIGATE / MONITOR / DISMISS with confidence, reasons, and priority."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from hindsight.agents.base import Agent
from hindsight.agents.compact import (
    EvidenceAliasTable,
    compact_features,
    compact_json,
    compact_label,
    compact_lit,
    compact_mech,
    compact_objections,
    compact_rebuttals,
    compact_stats,
)
from hindsight.llm.gateway import ModelGateway

DECISION_RANK: dict[str, int] = {
    "INVESTIGATE": 3,
    "NEEDS_HUMAN": 2,
    "MONITOR": 2,
    "DISMISS": 1,
    "ALREADY_LABELED": 0,
    "JUDGE_FAILED": -1,
    "SKEPTIC_FAILED": -1,
    "ADVOCATE_FAILED": -1,
}
CONFIDENCE_RANK: dict[str, int] = {"high": 3, "medium": 2, "low": 1}


class Reason(BaseModel):
    reason: str
    evidence_ids: list[str] = Field(default_factory=list)


FalsificationCheckName = Literal[
    "indication_matched_prr",
    "exclude_cosuspect",
    "reporter_stratified",
    "dechallenge_rechallenge",
    "time_to_onset",
    "duplicate_robust",
    "stimulated_reporting",
]


class FalsificationCheck(BaseModel):
    check: FalsificationCheckName
    field: str = Field(..., min_length=1, max_length=64)
    op: str = Field(..., pattern="^(>=|>|<=|<|==|!=)$")
    value: float
    horizon_quarters: int = Field(..., ge=1, le=8)
    agent: str = "judge"


class JudgeOutput(BaseModel):
    decision: str = Field(..., pattern="^(INVESTIGATE|MONITOR|DISMISS)$")
    confidence: str = Field(..., pattern="^(low|medium|high)$")
    reasons: list[Reason] = Field(default_factory=list)
    ic025: float = 0.0
    a: int = 0
    p_label_change_24m: float = Field(default=0.0, ge=0.0, le=1.0)
    cited_test_evidence_ids: list[str] = Field(default_factory=list)
    checks: list[FalsificationCheck] = Field(default_factory=list, max_length=3)


def priority_key(judge: JudgeOutput | dict[str, Any]) -> tuple[int, int, float, int]:
    """Deterministic ranking priority (PROTOCOL.md):
    1. decision: INVESTIGATE > MONITOR > DISMISS
    2. confidence: high > medium > low
    3. ic025 descending
    4. a descending
    """
    if isinstance(judge, dict):
        dec = str(judge.get("decision", "DISMISS"))
        conf = str(judge.get("confidence", "low"))
        ic025 = float(judge.get("ic025") or 0.0)
        a_val = int(judge.get("a") or 0)
    else:
        dec = judge.decision
        conf = judge.confidence
        ic025 = float(judge.ic025)
        a_val = int(judge.a)
    return (DECISION_RANK.get(dec, 0), CONFIDENCE_RANK.get(conf, 0), ic025, a_val)


class JudgeAgent(Agent[JudgeOutput]):
    name = "judge"
    version = "v1"

    def __init__(
        self,
        model_gateway: ModelGateway,
        model_id: str | None = None,
        adapter_override: Any = None,
    ):
        super().__init__(
            model_gateway, JudgeOutput, model_id=model_id, adapter_override=adapter_override
        )

    def build_aliases(self, inputs: dict[str, Any]) -> EvidenceAliasTable | None:
        table = EvidenceAliasTable()
        st = inputs.get("stats") or {}
        ft = inputs.get("features") or {}
        if st.get("evidence_id"):
            table.alias(str(st["evidence_id"]))
        if ft.get("evidence_id"):
            table.alias(str(ft["evidence_id"]))
        table.alias_list(list((inputs.get("label") or {}).get("evidence_ids") or []))
        for ev in (inputs.get("literature") or {}).get("evidence") or []:
            if isinstance(ev, dict) and ev.get("evidence_id"):
                table.alias(str(ev["evidence_id"]))
        table.alias_list(list((inputs.get("mechanism") or {}).get("evidence_ids") or []))
        for o in inputs.get("objections") or []:
            if isinstance(o, dict):
                table.alias_list(list(o.get("evidence_ids") or []))
        for r in inputs.get("rebuttals") or []:
            if isinstance(r, dict):
                table.alias_list(list(r.get("evidence_ids") or []))
        for tr in inputs.get("test_results") or []:
            if isinstance(tr, dict) and tr.get("evidence_id"):
                table.alias(str(tr["evidence_id"]))
        return table if len(table) > 0 else None

    def prompt(self, **kwargs: Any) -> str:
        if bool(kwargs.get("names_only", False)):
            return (
                f"Drug: {kwargs.get('drug', '')}\n"
                f"Event: {kwargs.get('event', '')}\n"
                "No evidence is provided. Predict decision (INVESTIGATE/MONITOR/DISMISS), "
                "confidence (low/medium/high), p_label_change_24m (0..1), empty reasons [], "
                "ic025=0.0, a=0."
            )
        aliases: EvidenceAliasTable | None = kwargs.get("_aliases")
        test_results = kwargs.get("test_results") or []
        lessons = kwargs.get("lessons") or []
        tr_block = ""
        if test_results:
            compact_tr = []
            for tr in test_results:
                row = {k: v for k, v in tr.items() if k not in ("source_id", "source_date")}
                if aliases and row.get("evidence_id"):
                    row["evidence_id"] = aliases.alias(str(row["evidence_id"]))
                compact_tr.append(row)
            tr_block = (
                f"FalsificationTests: {compact_json(compact_tr)}\n"
                "Must cite >=1 test evidence_id in cited_test_evidence_ids or reasons.\n"
            )
        lesson_block = (
            "Past lessons (source_date<=T): " + "; ".join(str(x) for x in lessons[:3]) + "\n"
            if lessons
            else ""
        )
        allowed_ids = (
            [f"E{i}" for i in range(1, len(aliases) + 1)]
            if (aliases is not None and len(aliases) > 0)
            else []
        )
        id_rule = (
            f"Allowed E# IDs ONLY: {', '.join(allowed_ids)}. Never invent any other E# ID.\n"
            if allowed_ids
            else ""
        )
        return (
            f"{lesson_block}"
            f"Signal: {kwargs.get('drug', '')} | {kwargs.get('event', '')}\n"
            f"Stats: {compact_stats(kwargs.get('stats'), aliases)}\n"
            f"Feat: {compact_features(kwargs.get('features'), aliases)}\n"
            f"Obj: {compact_objections(kwargs.get('objections'), aliases)}\n"
            f"Reb: {compact_rebuttals(kwargs.get('rebuttals'), aliases)}\n"
            f"{tr_block}"
            f"Label: {compact_label(kwargs.get('label'), aliases)}\n"
            f"Lit: {compact_lit(kwargs.get('literature'), aliases)}\n"
            f"Mech: {compact_mech(kwargs.get('mechanism'), aliases)}\n"
            f"{id_rule}"
            "Return decision (INVESTIGATE/MONITOR/DISMISS), confidence, p_label_change_24m "
            "(0..1 probability FDA updates label within 24 months), concise reasons citing "
            "ONLY allowed E# IDs above, ic025, a, and optional 1-3 machine-checkable checks "
            "({check, field, op, value, horizon_quarters} over the 7 falsification tests)."
        )

    def build_inputs(self, **kwargs: Any) -> dict[str, Any]:
        return {
            "drug": kwargs.get("drug", ""),
            "event": kwargs.get("event", ""),
            "stats": kwargs.get("stats", {}),
            "features": kwargs.get("features", {}),
            "objections": kwargs.get("objections", []),
            "rebuttals": kwargs.get("rebuttals", []),
            "test_results": list(kwargs.get("test_results") or []),
            "require_test_evidence": bool(kwargs.get("require_test_evidence", False)),
            "lessons": list(kwargs.get("lessons") or []),
            "label": kwargs.get("label", {}),
            "literature": kwargs.get("literature", {}),
            "mechanism": kwargs.get("mechanism", {}),
            "names_only": bool(kwargs.get("names_only", False)),
            "as_of": kwargs.get("as_of", ""),
        }

    def extract_claims(self, parsed: JudgeOutput, inputs: dict[str, Any]) -> list[dict[str, Any]]:
        claims: list[dict[str, Any]] = [
            {
                "claim": r.reason,
                "reason": r.reason,
                "evidence_ids": r.evidence_ids,
                "require_evidence": True,
            }
            for r in parsed.reasons
        ]
        if inputs.get("require_test_evidence") and inputs.get("test_results"):
            available_test_eids = {
                str(tr.get("evidence_id"))
                for tr in inputs["test_results"]
                if isinstance(tr, dict) and tr.get("evidence_id")
            }
            cited = set(parsed.cited_test_evidence_ids)
            for r in parsed.reasons:
                cited.update(r.evidence_ids)
            if available_test_eids and not (cited & available_test_eids):
                claims.append(
                    {
                        "claim": "falsification test passed",
                        "reason": "Judge must cite at least 1 executed test evidence_id",
                        "evidence_ids": list(parsed.cited_test_evidence_ids),
                        "require_test_evidence": True,
                        "require_evidence": True,
                    }
                )
        return claims

    def drop_unverified_claims(
        self, parsed: JudgeOutput, dropped: list[dict[str, Any]]
    ) -> JudgeOutput:
        bad = {d.get("reason") for d in dropped}
        kept = [r for r in parsed.reasons if r.reason not in bad]
        return JudgeOutput(
            decision=parsed.decision,
            confidence=parsed.confidence,
            reasons=kept,
            ic025=parsed.ic025,
            a=parsed.a,
            p_label_change_24m=parsed.p_label_change_24m,
            cited_test_evidence_ids=parsed.cited_test_evidence_ids,
            checks=parsed.checks,
        )


__all__ = [
    "JudgeAgent",
    "JudgeOutput",
    "FalsificationCheck",
    "FalsificationCheckName",
    "Reason",
    "DECISION_RANK",
    "CONFIDENCE_RANK",
    "priority_key",
]
