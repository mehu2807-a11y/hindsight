"""Triage agent: pick up to K signals worth investigating under an alert budget."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from hindsight.agents.base import Agent
from hindsight.agents.compact import EvidenceAliasTable
from hindsight.llm.gateway import ModelGateway
from hindsight.verifier.check import Verifier


class TriageSignal(BaseModel):
    drug: str
    event: str
    reason: str
    evidence_ids: list[str] = Field(default_factory=list)
    priority_score: float = 0.0


class TriageOutput(BaseModel):
    signals: list[TriageSignal] = Field(default_factory=list)
    fallback_used: bool = False


class TriageAgent(Agent[TriageOutput]):
    name = "triage"
    version = "v1"

    def __init__(
        self,
        model_gateway: ModelGateway,
        model_id: str | None = None,
        adapter_override: Any = None,
    ):
        super().__init__(
            model_gateway, TriageOutput, model_id=model_id, adapter_override=adapter_override
        )

    def build_aliases(self, inputs: dict[str, Any]) -> EvidenceAliasTable | None:
        table = EvidenceAliasTable()
        for s in inputs.get("signals", []):
            eids = s.get("evidence_ids") or ([s["evidence_id"]] if s.get("evidence_id") else [])
            table.alias_list(eids)
        return table if len(table) > 0 else None

    def prompt(self, **kwargs: Any) -> str:
        signals = kwargs.get("signals", [])
        budget = kwargs.get("budget_k", 10)
        aliases: EvidenceAliasTable | None = kwargs.get("_aliases")
        lines = [f"K={budget}", "Signals (cite short E# IDs):"]
        for s in signals:
            cnt = s.get("counts", {})
            a_val = s.get("a") if s.get("a") is not None else cnt.get("a")
            raw_eids = s.get("evidence_ids") or (
                [s["evidence_id"]] if s.get("evidence_id") else []
            )
            e_tags = aliases.alias_list(raw_eids) if aliases else raw_eids
            ic_v = s.get("ic025")
            prr_v = s.get("prr")
            ic_s = f"{float(ic_v):.2f}" if ic_v is not None else "n/a"
            prr_s = f"{float(prr_v):.2f}" if prr_v is not None else "n/a"
            ind_ov = s.get("indication_overlap")
            ind_part = f"|ind_ov={float(ind_ov):.2f}" if ind_ov is not None else ""
            lines.append(
                f"{s.get('drug')}|{s.get('event')}|IC025={ic_s}|PRR={prr_s}|a={a_val}"
                f"{ind_part}|e={','.join(e_tags)}"
            )
        lines.append(
            "Prioritize plausible novel adverse reactions (avoid indications, progression, "
            "or product-quality issues). Return up to K signals with concise reason and exact "
            "E# evidence_ids."
        )
        return "\n".join(lines)

    def build_inputs(self, **kwargs: Any) -> dict[str, Any]:
        return {
            "signals": kwargs.get("signals", []),
            "budget_k": kwargs.get("budget_k", 10),
            "as_of": kwargs.get("as_of", ""),
        }

    def extract_claims(self, parsed: TriageOutput, inputs: dict[str, Any]) -> list[dict[str, Any]]:
        claims: list[dict[str, Any]] = []
        for s in parsed.signals:
            claims.append(
                {
                    "claim": s.reason,
                    "reason": s.reason,
                    "drug": s.drug,
                    "event": s.event,
                    "evidence_ids": s.evidence_ids,
                    "require_evidence": True,
                }
            )
        return claims

    def drop_unverified_claims(
        self, parsed: TriageOutput, dropped: list[dict[str, Any]]
    ) -> TriageOutput:
        bad_pairs = {(d.get("drug"), d.get("event"), d.get("reason")) for d in dropped}
        kept = [s for s in parsed.signals if (s.drug, s.event, s.reason) not in bad_pairs]
        return TriageOutput(signals=kept, fallback_used=parsed.fallback_used)

    def fallback(self, signals: list[dict[str, Any]], budget: int) -> TriageOutput:
        def _sort_key(s: dict[str, Any]) -> tuple[float, int]:
            ic = s.get("ic025")
            ic_f = float(ic) if ic is not None else -999.0
            a_val = s.get("a") if s.get("a") is not None else s.get("counts", {}).get("a", 0)
            return (ic_f, int(a_val or 0))

        ranked = sorted(signals, key=_sort_key, reverse=True)
        out = TriageOutput(fallback_used=True)
        for s in ranked[:budget]:
            eids = list(
                s.get("evidence_ids") or ([s["evidence_id"]] if s.get("evidence_id") else [])
            )
            out.signals.append(
                TriageSignal(
                    drug=str(s.get("drug", "")),
                    event=str(s.get("event", "")),
                    reason="fallback: ranked deterministically by IC025",
                    evidence_ids=eids,
                    priority_score=float(s.get("ic025") or 0.0),
                )
            )
        return out

    def run_with_fallback(
        self,
        signals: list[dict[str, Any]],
        budget_k: int,
        as_of: str,
        verifier: Verifier | None = None,
        run_id: str = "",
    ) -> TriageOutput:
        if not signals:
            return TriageOutput(signals=[], fallback_used=False)
        try:
            out = self.run(
                verifier=verifier, run_id=run_id, signals=signals, budget_k=budget_k, as_of=as_of
            )
            if not out.signals:
                return self.fallback(signals, budget_k)
            return TriageOutput(signals=out.signals[:budget_k], fallback_used=out.fallback_used)
        except Exception:
            return self.fallback(signals, budget_k)


__all__ = ["TriageAgent", "TriageOutput", "TriageSignal"]
