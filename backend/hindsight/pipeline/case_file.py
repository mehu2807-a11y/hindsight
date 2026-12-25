"""Shared typed CaseFile Pydantic model passed between per-signal pipeline steps."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class CaseFile(BaseModel):
    """Typed evidence dossier accumulated across signal investigation stages."""

    run_id: str
    drug: str
    display_drug: str = ""
    event: str
    as_of: str
    arm: str = "B3"
    drug_class: str = ""
    stats: dict[str, Any] = Field(default_factory=dict)
    features: dict[str, Any] = Field(default_factory=dict)
    label: dict[str, Any] = Field(default_factory=dict)
    literature: dict[str, Any] = Field(default_factory=dict)
    mechanism: dict[str, Any] = Field(default_factory=dict)
    lessons: list[str] = Field(default_factory=list)
    objections: list[dict[str, Any]] = Field(default_factory=list)
    test_requests: list[dict[str, Any]] = Field(default_factory=list)
    falsification_tests: list[dict[str, Any]] = Field(default_factory=list)
    rebuttals: list[dict[str, Any]] = Field(default_factory=list)
    counter_tests: list[dict[str, Any]] = Field(default_factory=list)
    verdict: dict[str, Any] = Field(default_factory=dict)
    verifier_summary: dict[str, Any] = Field(default_factory=dict)
    evidence_ids: list[str] = Field(default_factory=list)

    def collect_evidence_ids(self) -> list[str]:
        """Return deduplicated, non-empty evidence IDs accumulated across all sections."""
        raw: list[str] = []
        if self.stats.get("evidence_id"):
            raw.append(str(self.stats["evidence_id"]))
        if self.features.get("evidence_id"):
            raw.append(str(self.features["evidence_id"]))
        for eid in self.label.get("evidence_ids") or []:
            raw.append(str(eid))
        for item in self.literature.get("evidence") or []:
            if isinstance(item, dict) and item.get("evidence_id"):
                raw.append(str(item["evidence_id"]))
        for eid in self.mechanism.get("evidence_ids") or []:
            raw.append(str(eid))
        for tr in self.falsification_tests:
            if isinstance(tr, dict) and tr.get("evidence_id"):
                raw.append(str(tr["evidence_id"]))
        seen: set[str] = set()
        out: list[str] = []
        for x in raw:
            if x and x not in seen:
                seen.add(x)
                out.append(x)
        return out


__all__ = ["CaseFile"]
