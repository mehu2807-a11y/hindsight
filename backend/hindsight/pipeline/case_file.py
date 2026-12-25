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
        lit_eids = [
            str(item["evidence_id"])
            for item in (self.literature.get("evidence") or [])
            if isinstance(item, dict) and item.get("evidence_id")
        ]
        test_eids = [
            str(tr["evidence_id"])
            for tr in self.falsification_tests
            if isinstance(tr, dict) and tr.get("evidence_id")
        ]
        raw = [
            str(self.stats.get("evidence_id") or ""),
            str(self.features.get("evidence_id") or ""),
            *(str(e) for e in (self.label.get("evidence_ids") or [])),
            *lit_eids,
            *(str(e) for e in (self.mechanism.get("evidence_ids") or [])),
            *test_eids,
        ]
        return list(dict.fromkeys(x for x in raw if x))


__all__ = ["CaseFile"]
