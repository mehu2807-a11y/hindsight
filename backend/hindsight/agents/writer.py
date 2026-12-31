"""Dossier Writer: renders the final dossier in JSON and Markdown from verified content only."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from hindsight.agents.base import Agent
from hindsight.llm.gateway import ModelGateway


class DossierOutput(BaseModel):
    dossier_id: str
    drug: str
    event: str
    as_of: str
    markdown: str = ""
    sections: dict[str, Any] = Field(default_factory=dict)
    evidence_ids: list[str] = Field(default_factory=list)
    verifier_summary: dict[str, Any] = Field(default_factory=dict)
    time_lock_receipt: dict[str, Any] = Field(default_factory=dict)


class DossierWriterAgent(Agent[DossierOutput]):
    name = "writer"
    version = "v1"

    def __init__(
        self,
        model_gateway: ModelGateway,
        model_id: str | None = None,
        adapter_override: Any = None,
    ):
        super().__init__(
            model_gateway, DossierOutput, model_id=model_id, adapter_override=adapter_override
        )

    def prompt(self, **kwargs: Any) -> str:
        return (
            f"Render dossier {kwargs.get('dossier_id', '')} for "
            f"{kwargs.get('drug', '')} + {kwargs.get('event', '')} at {kwargs.get('as_of', '')}\n"
            f"Verified content: {kwargs.get('verified', {})}\n"
            "Include all dossier sections. Only use verified content and cited evidence_ids."
        )

    def build_inputs(self, **kwargs: Any) -> dict[str, Any]:
        return {
            "dossier_id": kwargs.get("dossier_id", ""),
            "drug": kwargs.get("drug", ""),
            "event": kwargs.get("event", ""),
            "as_of": kwargs.get("as_of", ""),
            "verified": kwargs.get("verified", {}),
        }

    def render_markdown(self, verified: dict[str, Any]) -> str:
        stats = verified.get("stats", {})
        cnt = stats.get("counts", {})
        label = verified.get("label", {})
        lit = verified.get("literature", {})
        mech = verified.get("mechanism", {})
        skep = verified.get("skeptic", {})
        adv = verified.get("advocate", {})
        judge = verified.get("judge", {})
        ver = verified.get("verifier_summary", {})
        tlr = verified.get("time_lock_receipt", {})

        lines = [
            f"# Signal Dossier: {verified.get('drug', '')} + {verified.get('event', '')}",
            (
                f"**as_of:** {verified.get('as_of', '')} | "
                f"**Decision:** {judge.get('decision', '')} ({judge.get('confidence', '')})"
            ),
            "",
            "> Research tool. Signals are hypotheses, not causal findings. Not medical advice.",
            "",
            "## Disproportionality Statistics (Deterministic)",
            (
                f"- Counts: a={cnt.get('a')}, b={cnt.get('b')}, "
                f"c={cnt.get('c')}, d={cnt.get('d')}, N={cnt.get('n')}"
            ),
            (
                f"- PRR: {stats.get('prr')} "
                f"(95% CI {stats.get('prr_ci_lower')}–{stats.get('prr_ci_upper')})"
            ),
            (
                f"- ROR: {stats.get('ror')} "
                f"(95% CI {stats.get('ror_ci_lower')}–{stats.get('ror_ci_upper')})"
            ),
            f"- IC / IC025: {stats.get('ic')} / {stats.get('ic025')}",
            f"- Chi-square (Yates): {stats.get('chi2')}",
            "",
            "## Label Status as of T",
            f"- Status: **{label.get('status', 'UNKNOWN')}** ({label.get('section', '')})",
            f"- Quote: `{label.get('quote', '')}`",
            "",
            "## Literature Summary (edat <= T)",
            f"{lit.get('summary', '')}",
            "",
            "## Mechanism Plausibility",
            f"- {mech.get('plausibility', 'unknown')}: {mech.get('rationale', '')}",
            "",
            "## Skeptic Objections vs Advocate Rebuttals",
            (
                f"- Objections: {len(skep.get('objections', []))} | "
                f"Rebuttals: {len(adv.get('rebuttals', []))}"
            ),
            "",
            "## Verifier & Time-Lock Receipt",
            f"- Verifier rejections: {ver.get('rejection_count', 0)}",
            f"- Items dropped by gateway (future or filtered): {tlr.get('dropped_future', 0)}",
        ]
        return "\n".join(lines)

    def build_deterministic_dossier(
        self,
        dossier_id: str,
        drug: str,
        event: str,
        as_of: str,
        verified: dict[str, Any],
        evidence_ids: list[str],
    ) -> DossierOutput:
        """Assemble verified dossier deterministically without risking unverified LLM rewrites."""
        md = self.render_markdown(verified)
        return DossierOutput(
            dossier_id=dossier_id,
            drug=drug,
            event=event,
            as_of=as_of,
            markdown=md,
            sections=verified,
            evidence_ids=sorted(set(evidence_ids)),
            verifier_summary=verified.get("verifier_summary", {}),
            time_lock_receipt=verified.get("time_lock_receipt", {}),
        )


__all__ = ["DossierWriterAgent", "DossierOutput"]
