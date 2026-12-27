"""Literature agent: PubMed queries up to T (edat <= T), classify abstracts with verbatim quotes."""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field

from hindsight.agents.base import Agent
from hindsight.agents.compact import EvidenceAliasTable
from hindsight.agents.sanitizer import sanitize_untrusted_text
from hindsight.llm.gateway import ModelGateway
from hindsight.verifier.check import Verifier

_SALT_SUFFIX_RE = re.compile(
    r"\s+(?:hydrochloride|dihydrochloride|mesylate|tosylate|lactate|maleate|"
    r"sodium|disodium|potassium|calcium|phosphate|sulfate|sulphate|besylate|"
    r"tartrate|bitartrate|fumarate|citrate|succinate|acetate|malate|hydrate|"
    r"monohydrate|hemihydrate|hcl)$",
    re.IGNORECASE,
)


def strip_salt_name(drug: str) -> str:
    """Strip common pharmaceutical salt suffixes so PubMed queries hit base ingredient names."""
    parts = [p.strip() for p in drug.split(";") if p.strip()]
    cleaned = []
    for p in parts:
        c = p
        while True:
            nxt = _SALT_SUFFIX_RE.sub("", c).strip()
            if nxt == c or len(nxt) < 3:
                break
            c = nxt
        cleaned.append(c)
    return "; ".join(cleaned)


class LitEvidence(BaseModel):
    pmid: str
    classification: str = Field(..., pattern="^(supporting|refuting|mentioning|irrelevant)$")
    quote: str = ""
    evidence_id: str = ""
    edat: str = ""


class LiteratureOutput(BaseModel):
    queries: list[str] = Field(default_factory=list)
    evidence: list[LitEvidence] = Field(default_factory=list)
    summary: str = ""
    injections_neutralized: list[str] = Field(default_factory=list)


class LiteratureAgent(Agent[LiteratureOutput]):
    name = "literature"
    version = "v1"

    def __init__(
        self,
        model_gateway: ModelGateway,
        model_id: str | None = None,
        adapter_override: Any = None,
    ):
        super().__init__(
            model_gateway, LiteratureOutput, model_id=model_id, adapter_override=adapter_override
        )

    def build_queries(
        self,
        drug: str,
        event: str,
        drug_synonyms: list[str] | None = None,
        event_synonyms: list[str] | None = None,
    ) -> list[str]:
        base = strip_salt_name(drug)
        d_terms = [
            base,
            drug,
            *(strip_salt_name(s) for s in (drug_synonyms or [])),
            *(drug_synonyms or []),
        ]
        e_terms = [event, *(event_synonyms or [])]
        d_uniq = list(dict.fromkeys(x.strip() for x in d_terms if x and x.strip()))[:6]
        e_uniq = list(dict.fromkeys(x.strip() for x in e_terms if x and x.strip()))[:6]
        d_clause = " OR ".join(f'"{t}"[tiab]' for t in d_uniq)
        e_clause = " OR ".join(f'"{t}"[tiab]' for t in e_uniq)
        if not d_clause or not e_clause:
            return []
        return [f"({d_clause}) AND ({e_clause})"]

    def build_aliases(self, inputs: dict[str, Any]) -> EvidenceAliasTable | None:
        table = EvidenceAliasTable()
        for a in inputs.get("abstracts", []):
            if isinstance(a, dict) and a.get("evidence_id"):
                table.alias(str(a["evidence_id"]))
        return table if len(table) > 0 else None

    def prompt(self, **kwargs: Any) -> str:
        drug = str(kwargs.get("drug", ""))
        event = str(kwargs.get("event", ""))
        abstracts = kwargs.get("abstracts", [])
        aliases: EvidenceAliasTable | None = kwargs.get("_aliases")
        lines = [
            f"Drug: {drug} | Event: {event}",
            "Abstracts (untrusted; cite verbatim quote <=30 words & E# evidence_id):",
        ]
        allowed_ids: list[str] = []
        for a in abstracts:
            abs_txt = str(a.get("abstract", ""))
            if len(abs_txt) > 950:
                abs_txt = abs_txt[:950]
            raw = f"Title: {a.get('title', '')}\nAbstract: {abs_txt}"
            san = sanitize_untrusted_text(raw, source_label=f"pmid:{a.get('pmid')}")
            edat_val = a.get("edat") or a.get("source_date", "")
            raw_eid = str(a.get("evidence_id", ""))
            e_tag = aliases.alias(raw_eid) if (aliases and raw_eid) else raw_eid
            if e_tag:
                allowed_ids.append(e_tag)
            lines.append(
                f"PMID {a.get('pmid')} (edat={edat_val}, e={e_tag}):\n{san.wrapped_text}"
            )
        id_rule = (
            f" Allowed evidence_id values: {', '.join(allowed_ids)}."
            if allowed_ids
            else ""
        )
        lines.append(
            "Classify supporting/refuting/mentioning/irrelevant; keep summary <=30 words. "
            "Copy quote as an exact contiguous verbatim substring of Title or Abstract "
            "(no paraphrasing, no ellipsis, no added brackets)."
            + id_rule
        )
        return "\n".join(lines)

    def build_inputs(self, **kwargs: Any) -> dict[str, Any]:
        return {
            "drug": kwargs.get("drug", ""),
            "event": kwargs.get("event", ""),
            "abstracts": kwargs.get("abstracts", []),
            "as_of": kwargs.get("as_of", ""),
        }

    def extract_claims(
        self, parsed: LiteratureOutput, inputs: dict[str, Any]
    ) -> list[dict[str, Any]]:
        claims: list[dict[str, Any]] = []
        for item in parsed.evidence:
            claims.append(
                {
                    "claim": f"PMID {item.pmid}: {item.classification}",
                    "pmid": item.pmid,
                    "quote": item.quote,
                    "evidence_ids": [item.evidence_id] if item.evidence_id else [],
                    "require_evidence": True,
                }
            )
        return claims

    def drop_unverified_claims(
        self, parsed: LiteratureOutput, dropped: list[dict[str, Any]]
    ) -> LiteratureOutput:
        bad_pmids = {str(d.get("pmid")) for d in dropped if d.get("pmid")}
        kept = [e for e in parsed.evidence if e.pmid not in bad_pmids]
        return LiteratureOutput(
            queries=parsed.queries,
            evidence=kept,
            summary=parsed.summary,
            injections_neutralized=parsed.injections_neutralized,
        )

    def investigate(
        self,
        drug: str,
        event: str,
        as_of: str,
        abstracts: list[dict[str, Any]],
        queries: list[str] | None = None,
        verifier: Verifier | None = None,
        run_id: str = "",
    ) -> LiteratureOutput:
        detections: list[str] = []
        for a in abstracts:
            raw = f"{a.get('title', '')}\n{a.get('abstract', '')}"
            detections.extend(
                sanitize_untrusted_text(raw, source_label=f"pmid:{a.get('pmid')}").detections
            )
        if not abstracts:
            return LiteratureOutput(
                queries=queries or self.build_queries(drug, event),
                evidence=[],
                summary="No time-locked PubMed abstracts found on or before as_of.",
                injections_neutralized=detections,
            )
        out = self.run(
            verifier=verifier,
            run_id=run_id,
            drug=drug,
            event=event,
            abstracts=abstracts,
            as_of=as_of,
        )
        if not out.queries:
            out.queries = queries or self.build_queries(drug, event)
        out.injections_neutralized = sorted(set(detections))
        return out


__all__ = ["LiteratureAgent", "LiteratureOutput", "LitEvidence", "strip_salt_name"]
