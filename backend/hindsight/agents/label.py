"""Label agent: was the event already labeled as of T?"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field

from hindsight.agents.base import Agent
from hindsight.agents.sanitizer import sanitize_untrusted_text
from hindsight.llm.gateway import ModelGateway
from hindsight.verifier.check import Verifier

_SAFETY_SECTION_ORDER = (
    "boxed",
    "contraindic",
    "warning",
    "adverse",
    "precaution",
    "reaction",
)

ALLOWED_SAFETY_SECTIONS: frozenset[str] = frozenset(
    {
        "boxed warning",
        "contraindications",
        "warnings and precautions",
        "adverse reactions",
    }
)

_SECTION_HEADER_RE = re.compile(r"^\[([^\]]+)\]\s*$", re.MULTILINE)


def _is_allowed_safety_section(section_name: str) -> bool:
    return section_name.strip().lower() in ALLOWED_SAFETY_SECTIONS


def _parse_bracketed_sections(label_text: str) -> dict[str, str]:
    matches = list(_SECTION_HEADER_RE.finditer(label_text))
    if not matches:
        return {}
    out: dict[str, str] = {}
    for idx, m in enumerate(matches):
        name = m.group(1).strip()
        start = m.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(label_text)
        body = label_text[start:end].strip()
        if body:
            out[name] = body
    return out


# Audited MedDRA-PT <-> FDA SPL wording bridge for common synonyms that map to distinct UMLS CUIs.
CLINICAL_LABEL_SYNONYMS: dict[str, tuple[str, ...]] = {
    "photopsia": ("phosphenes", "luminous phenomena", "flashes of light", "visual flashes"),
    "phosphenes": ("photopsia", "luminous phenomena"),
    "dyspnoea": ("dyspnea", "shortness of breath"),
    "dyspnea": ("dyspnoea", "shortness of breath"),
    "pyrexia": ("fever",),
    "pruritus": ("itching",),
    "somnolence": ("drowsiness",),
    "oedema": ("edema",),
    "edema": ("oedema",),
    "haemorrhage": ("hemorrhage", "bleeding"),
    "hemorrhage": ("haemorrhage", "bleeding"),
    "asthenia": ("weakness",),
    "myalgia": ("muscle pain",),
    "arthralgia": ("joint pain",),
    "alopecia": ("hair loss",),
    "urticaria": ("hives",),
    "syncope": ("fainting",),
    "epistaxis": ("nosebleed",),
    "diarrhoea": ("diarrhea",),
    "anaemia": ("anemia",),
    "hepatotoxicity": ("liver injury", "hepatic injury"),
    "nephrotoxicity": ("renal injury", "kidney injury", "acute kidney injury"),
    "bradycardia": ("slow heart rate",),
    "hypertension": ("high blood pressure",),
    "hypotension": ("low blood pressure",),
    "paraesthesia": ("paresthesia", "tingling", "numbness"),
    "paresthesia": ("paraesthesia", "tingling"),
}


def expand_label_synonyms(event: str, synonyms: list[str] | None = None) -> list[str]:
    """Merge UMLS/caller synonyms with curated MedDRA-to-FDA-label equivalents."""
    merged: list[str] = list(synonyms or [])
    ev_low = event.strip().lower()
    merged.extend(CLINICAL_LABEL_SYNONYMS.get(ev_low, ()))
    seen: set[str] = {ev_low}
    out: list[str] = []
    for item in merged:
        s = item.strip()
        sl = s.lower()
        if s and sl not in seen:
            seen.add(sl)
            out.append(s)
    return out


def _compact_label_text(
    label_text: str,
    sections_dict: dict[str, Any],
    event: str,
    synonyms: list[str] | None = None,
    max_chars: int = 24000,
) -> str:
    """Keep full label when compact; otherwise prioritize safety sections and match windows."""
    if len(label_text) <= max_chars:
        return label_text
    terms = [t.strip().lower() for t in [event, *(synonyms or [])] if t and t.strip()]

    if sections_dict:
        def _sec_rank(item: tuple[str, Any]) -> tuple[int, int]:
            name_low = item[0].lower()
            text_low = str(item[1]).lower()
            has_term = 0 if any(t in text_low for t in terms) else 1
            for idx, key in enumerate(_SAFETY_SECTION_ORDER):
                if key in name_low:
                    return (has_term, idx)
            return (has_term, len(_SAFETY_SECTION_ORDER))

        chunks: list[str] = []
        used = 0
        for sec_name, sec_val in sorted(sections_dict.items(), key=_sec_rank):
            sec_str = str(sec_val).strip()
            if not sec_str:
                continue
            hdr = f"[{sec_name}]\n"
            rem = max_chars - used - len(hdr) - 2
            if rem <= 200:
                break
            excerpt = sec_str[:rem] if len(sec_str) > rem else sec_str
            chunks.append(f"{hdr}{excerpt}")
            used += len(hdr) + len(excerpt) + 2
        if chunks:
            return "\n\n".join(chunks)

    lead = label_text[: min(8000, max_chars)]
    if len(label_text) <= len(lead):
        return lead
    parts = [lead]
    used = len(lead)
    low = label_text.lower()
    seen_spans: list[tuple[int, int]] = [(0, len(lead))]
    section_keywords = (
        *terms,
        "boxed warning",
        "warnings and precautions",
        "adverse reactions",
        "contraindications",
    )
    for kw in section_keywords:
        pos = low.find(kw, len(lead))
        if pos < 0:
            continue
        start = max(len(lead), pos - 500)
        end = min(len(label_text), pos + 1500)
        if any(s <= start <= e for s, e in seen_spans):
            continue
        snippet = label_text[start:end]
        if used + len(snippet) + 6 > max_chars:
            rem = max_chars - used - 6
            if rem > 200:
                parts.append(snippet[:rem])
            break
        parts.append(snippet)
        seen_spans.append((start, end))
        used += len(snippet) + 6
    return "\n...\n".join(parts)


class LabelOutput(BaseModel):
    status: str = Field(..., pattern="^(LABELED|NOT_LABELED|UNKNOWN)$")
    section: str = ""
    quote: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    injections_neutralized: list[str] = Field(default_factory=list)


class LabelAgent(Agent[LabelOutput]):
    name = "label"
    version = "v1"

    def __init__(
        self,
        model_gateway: ModelGateway,
        model_id: str | None = None,
        adapter_override: Any = None,
    ):
        super().__init__(
            model_gateway, LabelOutput, model_id=model_id, adapter_override=adapter_override
        )

    def prompt(self, **kwargs: Any) -> str:
        label_text = str(kwargs.get("label_text", ""))
        event = str(kwargs.get("event", ""))
        sections = kwargs.get("sections", [])
        eids = kwargs.get("evidence_ids", [])
        san = sanitize_untrusted_text(label_text, source_label="dailymed_label")
        return (
            f"Event PT: {event}\n"
            f"Label sections in force at T: {sections}\n"
            f"Label evidence_ids: {eids}\n"
            f"Label text:\n{san.wrapped_text}\n"
            "Is the event already labeled? Return LABELED/NOT_LABELED/UNKNOWN with section, "
            "exact quote, and evidence_ids."
        )

    def build_inputs(self, **kwargs: Any) -> dict[str, Any]:
        return {
            "label_text": kwargs.get("label_text", ""),
            "event": kwargs.get("event", ""),
            "sections": kwargs.get("sections", []),
            "evidence_ids": kwargs.get("evidence_ids", []),
            "as_of": kwargs.get("as_of", ""),
        }

    def extract_claims(self, parsed: LabelOutput, inputs: dict[str, Any]) -> list[dict[str, Any]]:
        if parsed.status == "LABELED":
            return [
                {
                    "claim": f"LABELED in {parsed.section}",
                    "quote": parsed.quote,
                    "evidence_ids": parsed.evidence_ids or inputs.get("evidence_ids", []),
                    "require_evidence": True,
                }
            ]
        return []

    def drop_unverified_claims(
        self, parsed: LabelOutput, dropped: list[dict[str, Any]]
    ) -> LabelOutput:
        if dropped and parsed.status == "LABELED":
            return LabelOutput(
                status="UNKNOWN",
                section="",
                quote="",
                evidence_ids=[],
                injections_neutralized=parsed.injections_neutralized,
            )
        return parsed

    def deterministic_match(
        self,
        label_text: str,
        event: str,
        sections_dict: dict[str, str] | None = None,
        synonyms: list[str] | None = None,
        evidence_ids: list[str] | None = None,
    ) -> LabelOutput | None:
        """Deterministic match restricted strictly to the 4 FDA safety sections."""
        if not label_text and not sections_dict:
            return None
        terms = [event, *expand_label_synonyms(event, synonyms)]
        raw_targets = (
            sections_dict
            if sections_dict is not None
            else _parse_bracketed_sections(label_text)
        )
        search_targets = {
            sec_name: sec_text
            for sec_name, sec_text in raw_targets.items()
            if _is_allowed_safety_section(sec_name)
        }
        if not search_targets:
            return None
        for sec_name, sec_text in search_targets.items():
            low = sec_text.lower()
            for term in terms:
                ev = term.strip().lower()
                if not ev:
                    continue
                m = re.search(rf"\b{re.escape(ev)}\b", low)
                if m:
                    start = max(0, m.start() - 40)
                    end = min(len(sec_text), m.end() + 40)
                    quote = sec_text[start:end].strip()
                    return LabelOutput(
                        status="LABELED",
                        section=sec_name,
                        quote=quote,
                        evidence_ids=list(evidence_ids or []),
                    )
        return None

    def investigate(
        self,
        label_record: dict[str, Any] | None,
        event: str,
        as_of: str,
        synonyms: list[str] | None = None,
        verifier: Verifier | None = None,
        run_id: str = "",
    ) -> LabelOutput:
        """Check label in force at T: UNKNOWN if none, deterministic match first, else LLM."""
        if not label_record:
            return LabelOutput(status="UNKNOWN", section="", quote="", evidence_ids=[])

        sections_dict = label_record.get("sections") or {}
        label_text = str(
            label_record.get("_content")
            or "\n\n".join(f"[{k}]\n{v}" for k, v in sections_dict.items())
        )
        if not label_text.strip():
            return LabelOutput(status="UNKNOWN", section="", quote="", evidence_ids=[])

        eids = [str(label_record["evidence_id"])] if label_record.get("evidence_id") else []
        expanded_syns = expand_label_synonyms(event, synonyms)
        det = self.deterministic_match(
            label_text=label_text,
            event=event,
            sections_dict=sections_dict or None,
            synonyms=expanded_syns,
            evidence_ids=eids,
        )
        if det is not None:
            return det

        san_input = _compact_label_text(
            label_text=label_text,
            sections_dict=sections_dict,
            event=event,
            synonyms=expanded_syns,
            max_chars=24000,
        )
        san = sanitize_untrusted_text(san_input, source_label="dailymed_label")
        out = self.run(
            verifier=verifier,
            run_id=run_id,
            label_text=san.sanitized_text,
            event=event,
            sections=list(sections_dict.keys()),
            evidence_ids=eids,
            as_of=as_of,
        )
        out.injections_neutralized = san.detections
        if not out.evidence_ids and eids:
            out.evidence_ids = eids
        return out


__all__ = [
    "ALLOWED_SAFETY_SECTIONS",
    "CLINICAL_LABEL_SYNONYMS",
    "LabelAgent",
    "LabelOutput",
    "expand_label_synonyms",
]
