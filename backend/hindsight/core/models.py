"""Shared Pydantic domain models and strict API contracts."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class Evidence(BaseModel):
    evidence_id: str = Field(..., description="SHA-256 of content")
    source_id: str
    source_date: str | None = None
    as_of: str
    content: str
    content_hash: str


class Case(BaseModel):
    caseid: int
    caseversion: int
    primaryid: int
    fda_dt: str | None = None
    event_dt: str | None = None
    sex: str | None = None
    age: str | None = None
    occp_cod: str | None = None
    occr_country: str | None = None
    rept_cod: str | None = None
    init_fda_dt: str | None = None
    i_f_code: str | None = None


class Drug(BaseModel):
    primaryid: int
    caseid: int
    drug_seq: int
    role_cod: str | None = None
    drugname: str | None = None
    prod_ai: str | None = None


class Reaction(BaseModel):
    primaryid: int
    caseid: int
    pt: str | None = None


class Outcome(BaseModel):
    primaryid: int
    caseid: int
    outc_cod: str | None = None


class Indication(BaseModel):
    primaryid: int
    caseid: int
    indi_drug_seq: int | None = None
    indi_pt: str | None = None


class ReportSource(BaseModel):
    primaryid: int
    caseid: int
    rpsr_cod: str | None = None


class Counts2x2(BaseModel):
    a: int
    b: int
    c: int
    d: int
    n: int


class SignalStats(BaseModel):
    drug: str
    event: str
    as_of: str
    counts: Counts2x2
    prr: float | None = None
    prr_se: float | None = None
    prr_ci_lower: float | None = None
    prr_ci_upper: float | None = None
    ror: float | None = None
    ror_se: float | None = None
    ror_ci_lower: float | None = None
    ror_ci_upper: float | None = None
    chi2: float | None = None
    ic: float | None = None
    ic025: float | None = None
    evans_signal: bool = False
    ic_signal: bool = False
    evidence_id: str = ""


class CoSuspectSummary(BaseModel):
    drug: str
    count: int
    prr_for_event: float | None = None


class ProfilerFeature(BaseModel):
    drug: str
    event: str
    as_of: str
    case_count: int = 0
    reporter_type_mix: dict[str, int] = Field(default_factory=dict)
    country_mix: dict[str, int] = Field(default_factory=dict)
    sex_mix: dict[str, int] = Field(default_factory=dict)
    age_band_mix: dict[str, int] = Field(default_factory=dict)
    serious_outcomes: dict[str, int] = Field(default_factory=dict)
    top_co_suspects: list[CoSuspectSummary] = Field(default_factory=list)
    indication_overlap: float = 0.0
    duplicate_clusters: int = 0
    spike_flag: bool = False
    quarterly_counts: list[dict[str, Any]] = Field(default_factory=list)
    source_mix: dict[str, int] = Field(default_factory=dict)
    class_srlc_exists: bool = False
    class_srlc_details: list[dict[str, Any]] = Field(default_factory=list)
    evidence_id: str = ""


class AuditEntry(BaseModel):
    run_id: str
    step: str
    tool: str
    parameters: str = ""
    as_of: str
    items_returned: int = 0
    items_dropped: int = 0
    reason: str = ""


class StepTrace(BaseModel):
    step_name: str
    status: str
    attempt: int = 1
    model_id: str = ""
    tokens: int = 0
    cost_usd: float = 0.0
    timing_ms: int = 0
    cache_hit: bool = False
    input_hash: str = ""
    output: dict[str, Any] = Field(default_factory=dict)
    verifier_passed: bool = True
    verifier_failures: list[str] = Field(default_factory=list)
    error: str | None = None


class DossierRecord(BaseModel):
    dossier_id: str
    run_id: str
    drug: str
    event: str
    as_of: str
    priority_score: tuple[int, int, float, int] = (0, 0, 0.0, 0)
    decision: str = "MONITOR"
    confidence: str = "low"
    stats: dict[str, Any] = Field(default_factory=dict)
    quarterly_counts: list[dict[str, Any]] = Field(default_factory=list)
    features: dict[str, Any] = Field(default_factory=dict)
    label: dict[str, Any] = Field(default_factory=dict)
    literature: dict[str, Any] = Field(default_factory=dict)
    mechanism: dict[str, Any] = Field(default_factory=dict)
    skeptic: dict[str, Any] = Field(default_factory=dict)
    advocate: dict[str, Any] = Field(default_factory=dict)
    judge: dict[str, Any] = Field(default_factory=dict)
    verifier_summary: dict[str, Any] = Field(default_factory=dict)
    time_lock_receipt: dict[str, Any] = Field(default_factory=dict)
    evidence_ids: list[str] = Field(default_factory=list)
    markdown: str = ""
    curated_category: str | None = None


class PaginationMeta(BaseModel):
    total: int
    limit: int
    offset: int


__all__ = [
    "Evidence",
    "Case",
    "Drug",
    "Reaction",
    "Outcome",
    "Indication",
    "ReportSource",
    "Counts2x2",
    "SignalStats",
    "CoSuspectSummary",
    "ProfilerFeature",
    "AuditEntry",
    "StepTrace",
    "DossierRecord",
    "PaginationMeta",
]
