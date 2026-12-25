"""Deterministic Stage A candidate filters to remove non-ADR artefacts before triage.

Removes clearly non-safety-signal PTs while recording every dropped pair and its reason
for auditability:
1. Product-quality, recall, packaging, supply, device, and medication-error PTs.
2. Disease progression, recurrence, and lack-of-efficacy PTs.
3. Confounding by indication (PT matches the case's reported INDI_PT or the drug's
   top reported indications via exact match, UMLS synonym, or meaningful token overlap).
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from hindsight.data.faers.normalize import normalize_pt

_PRODUCT_ERROR_RE = re.compile(
    r"\b("
    r"recalled product|product recall|"
    r"product (?:quality|complaint|defect|tampering|contamination|storage|label(?:ling)?|"
    r"packaging|prescribing|dispensing|preparation|administration|substitution|"
    r"use issue|use in unapproved|supply|availability|distribution|container|dose|"
    r"physical|color|colour|odor|odour|deposit|precipitat|discolor|discolour|"
    r"leakage|clogg|broken|expired|counterfeit|spurious|misbrand)|"
    r"off label use|intentional product (?:use|misuse)|"
    r"circumstance or information capable of leading to medication error|"
    r"medication error|intercepted medication error|"
    r"drug dose omission|wrong (?:technique|drug|dose|route|patient|product)|"
    r"inappropriate schedule|incorrect (?:dose|route|product)|"
    r"extra dose|accidental (?:exposure|underdose|overdose)|"
    r"device (?:issue|malfunction|dislocation|breakage|occlusion|leakage|defect|"
    r"expulsion|failure|deployment|capture|kinking|misplacement|use error)|"
    r"syringe (?:issue|malfunction)|needle (?:issue|bent)|cartridge|"
    r"no adverse event|unevaluable event|unassessable|"
    r"expired product|counterfeit"
    r")\b",
    re.IGNORECASE,
)

_PROGRESSION_INEFFICACY_RE = re.compile(
    r"\b("
    r"disease progression|malignant neoplasm progression|neoplasm progression|"
    r"tumou?r progression|cancer progression|disease recurrence|"
    r"condition aggravated|drug ineffective|treatment failure|"
    r"therapeutic response (?:decreased|unexpected|absent)|"
    r"therapeutic product effect (?:incomplete|decreased|absent)|"
    r"lack of efficacy|subtherapeutic|therapy non-responder|"
    r"metastases to|metastatic"
    r")\b",
    re.IGNORECASE,
)

_STOP_TOKENS = frozenset(
    {
        "a",
        "an",
        "and",
        "at",
        "by",
        "for",
        "in",
        "of",
        "on",
        "or",
        "the",
        "to",
        "with",
        "acute",
        "chronic",
        "primary",
        "secondary",
        "unspecified",
        "disorder",
        "disorders",
        "disease",
        "diseases",
        "syndrome",
        "symptom",
        "symptoms",
        "condition",
        "type",
        "stage",
        "grade",
        "cell",
        "cells",
        "use",
        "used",
        "therapy",
        "treatment",
        "prophylaxis",
        "prevention",
        "management",
        "care",
        "history",
        "risk",
        "abnormal",
        "recurrent",
        "progressive",
        "refractory",
        "relapsed",
        "relapsing",
        "advanced",
        "malignant",
        "benign",
        "procedure",
        "product",
    }
)

_PROCEDURE_SETTING_TERMS = (
    ("stent", ("percutaneous coronary", "coronary artery", "angioplasty", "stent")),
    ("catheter", ("catheter", "haemodialysis", "hemodialysis", "infusion")),
    ("dialysis", ("haemodialysis", "hemodialysis", "renal replacement")),
    ("graft", ("transplant", "graft")),
)


def _content_tokens(text: str) -> set[str]:
    raw = re.findall(r"[a-z0-9]+", text.lower())
    return {t for t in raw if len(t) >= 4 and t not in _STOP_TOKENS}


def is_product_or_error_pt(pt: str) -> bool:
    """Return True for product-quality, recall, device, or medication-error PTs."""
    return bool(_PRODUCT_ERROR_RE.search(pt.strip().lower()))


def is_progression_or_inefficacy_pt(pt: str) -> bool:
    """Return True for disease progression, recurrence, or drug-ineffective PTs."""
    return bool(_PROGRESSION_INEFFICACY_RE.search(pt.strip().lower()))


def _pt_matches_indication(
    pt_norm: str,
    pt_syns: set[str],
    ind_norm: str,
    pt_tokens: set[str],
) -> bool:
    if not ind_norm:
        return False
    if ind_norm in pt_syns or pt_norm == ind_norm:
        return True
    if len(pt_norm) >= 6 and len(ind_norm) >= 6 and (pt_norm in ind_norm or ind_norm in pt_norm):
        return True
    ind_tokens = _content_tokens(ind_norm)
    if pt_tokens and ind_tokens:
        overlap = pt_tokens & ind_tokens
        if len(overlap) >= 2:
            return True
        if len(pt_tokens) == 1 and len(overlap) == 1:
            return True
        if (
            len(ind_tokens) == 1
            and len(overlap) == 1
            and ("recurrent" in pt_norm or "relapse" in pt_norm or "progression" in pt_norm)
        ):
            return True
    return False


def _matches_procedure_setting(pt_norm: str, top_ind_texts: list[str]) -> bool:
    """Catch device/procedure-setting complications tied directly to the drug's indication."""
    if not top_ind_texts:
        return False
    joined_ind = " | ".join(top_ind_texts)
    for pt_kw, ind_kws in _PROCEDURE_SETTING_TERMS:
        if pt_kw in pt_norm and any(ik in joined_ind for ik in ind_kws):
            # Only exclude classic setting complications (e.g. thrombosis/occlusion/infection)
            if any(
                c in pt_norm
                for c in ("thrombosis", "occlusion", "restenosis", "infection", "stenosis", "leak")
            ):
                return True
    return False


def build_drug_top_indications(
    case_ids: set[int],
    indications_by_case: dict[int, list[dict[str, Any]]],
    top_n: int = 6,
    min_frac: float = 0.08,
) -> list[tuple[str, float]]:
    """Return top reported INDI_PT terms and their fraction of cases for one drug."""
    if not case_ids:
        return []
    ctr: Counter[str] = Counter()
    for cid in case_ids:
        seen: set[str] = set()
        for row in indications_by_case.get(cid, []):
            ind = normalize_pt(row.get("indi_pt") or row.get("indi_drug"))
            if ind and ind not in seen and "unknown indication" not in ind:
                seen.add(ind)
                ctr[ind] += 1
    out: list[tuple[str, float]] = []
    n = float(len(case_ids))
    for ind, cnt in ctr.most_common(top_n):
        frac = cnt / n
        if frac >= min_frac or cnt >= 3 and len(out) < 3:
            out.append((ind, round(frac, 4)))
    return out


def classify_stage_a_candidate(
    event: str,
    pair_case_ids: set[int],
    indications_by_case: dict[int, list[dict[str, Any]]],
    drug_top_indications: list[tuple[str, float]],
    event_synonyms: list[str] | None = None,
    indication_overlap_max: float = 0.35,
    filter_product_issues: bool = True,
    filter_progression: bool = True,
    filter_indication: bool = True,
) -> tuple[str | None, float]:
    """Return (drop_reason_or_None, case_indication_overlap_fraction)."""
    pt_norm = normalize_pt(event) or event.strip().lower()
    pt_syns = {pt_norm, *(normalize_pt(s) or s.strip().lower() for s in (event_synonyms or []))}
    pt_tokens = _content_tokens(pt_norm)

    # Always compute case-level indication overlap so Skeptic sees it even when kept
    overlap_cases = 0
    for cid in pair_case_ids:
        for row in indications_by_case.get(cid, []):
            ind = normalize_pt(row.get("indi_pt") or row.get("indi_drug"))
            if ind and _pt_matches_indication(pt_norm, pt_syns, ind, pt_tokens):
                overlap_cases += 1
                break
    overlap_frac = (overlap_cases / len(pair_case_ids)) if pair_case_ids else 0.0

    if filter_product_issues and is_product_or_error_pt(pt_norm):
        return "product_quality_or_medication_error", round(overlap_frac, 4)

    if filter_progression and is_progression_or_inefficacy_pt(pt_norm):
        return "disease_progression_or_inefficacy", round(overlap_frac, 4)

    if filter_indication:
        if overlap_frac >= indication_overlap_max:
            return f"confounding_by_indication_cases({overlap_frac:.2f})", round(overlap_frac, 4)
        top_ind_names = [name for name, _ in drug_top_indications]
        for ind_name in top_ind_names:
            if _pt_matches_indication(pt_norm, pt_syns, ind_name, pt_tokens):
                return f"confounding_by_indication_top_drug({ind_name})", round(overlap_frac, 4)
        if _matches_procedure_setting(pt_norm, top_ind_names):
            return "procedure_or_device_setting_complication", round(overlap_frac, 4)

    return None, round(overlap_frac, 4)


__all__ = [
    "build_drug_top_indications",
    "classify_stage_a_candidate",
    "is_product_or_error_pt",
    "is_progression_or_inefficacy_pt",
]
