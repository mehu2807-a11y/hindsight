"""Normalise parsed FAERS rows into typed records."""

from __future__ import annotations

import re
from typing import Any

_WHITESPACE_RE = re.compile(r"\s+")


def normalize_pt(pt: str | None) -> str | None:
    """Lowercase and collapse whitespace on MedDRA preferred-term text (as reported in REAC)."""
    if pt is None:
        return None
    cleaned = _WHITESPACE_RE.sub(" ", pt.strip()).lower()
    return cleaned or None


def normalize_drug_text(name: str | None) -> str | None:
    if name is None:
        return None
    cleaned = _WHITESPACE_RE.sub(" ", name.strip()).upper()
    return cleaned or None


def _as_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(str(value).strip())
    except ValueError:
        return None


def _clean_str(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    return s or None


def normalize_demo(row: dict[str, Any]) -> dict[str, Any]:
    primaryid = _as_int(row.get("primaryid") or row.get("isr"))
    caseid = _as_int(row.get("caseid")) or primaryid
    return {
        "primaryid": primaryid,
        "caseid": caseid,
        "caseversion": _as_int(row.get("caseversion")) or 1,
        "i_f_code": _clean_str(row.get("i_f_code")),
        "event_dt": _clean_str(row.get("event_dt")),
        "init_fda_dt": _clean_str(row.get("init_fda_dt")),
        "fda_dt": _clean_str(row.get("fda_dt")),
        "rept_cod": _clean_str(row.get("rept_cod")),
        "occp_cod": _clean_str(row.get("occp_cod")),
        "age": _clean_str(row.get("age")),
        "sex": _clean_str(row.get("sex") or row.get("gndr_cod")),
        "occr_country": _clean_str(row.get("occr_country")),
    }


def normalize_drug(row: dict[str, Any]) -> dict[str, Any]:
    primaryid = _as_int(row.get("primaryid") or row.get("isr"))
    caseid = _as_int(row.get("caseid")) or primaryid
    dechal_s = _clean_str(row.get("dechal"))
    rechal_s = _clean_str(row.get("rechal"))
    return {
        "primaryid": primaryid,
        "caseid": caseid,
        "drug_seq": _as_int(row.get("drug_seq")),
        "role_cod": _clean_str(row.get("role_cod")),
        "drugname": normalize_drug_text(row.get("drugname")),
        "prod_ai": normalize_drug_text(row.get("prod_ai")),
        "dechal": dechal_s.upper() if dechal_s else None,
        "rechal": rechal_s.upper() if rechal_s else None,
    }


def normalize_reac(row: dict[str, Any]) -> dict[str, Any]:
    primaryid = _as_int(row.get("primaryid") or row.get("isr"))
    caseid = _as_int(row.get("caseid")) or primaryid
    return {
        "primaryid": primaryid,
        "caseid": caseid,
        "pt": normalize_pt(row.get("pt")),
    }


def normalize_outc(row: dict[str, Any]) -> dict[str, Any]:
    primaryid = _as_int(row.get("primaryid") or row.get("isr"))
    caseid = _as_int(row.get("caseid")) or primaryid
    return {
        "primaryid": primaryid,
        "caseid": caseid,
        "outc_cod": _clean_str(row.get("outc_cod")),
    }


def normalize_rpsr(row: dict[str, Any]) -> dict[str, Any]:
    primaryid = _as_int(row.get("primaryid") or row.get("isr"))
    caseid = _as_int(row.get("caseid")) or primaryid
    return {
        "primaryid": primaryid,
        "caseid": caseid,
        "rpsr_cod": _clean_str(row.get("rpsr_cod")),
    }


def normalize_indi(row: dict[str, Any]) -> dict[str, Any]:
    primaryid = _as_int(row.get("primaryid") or row.get("isr"))
    caseid = _as_int(row.get("caseid")) or primaryid
    return {
        "primaryid": primaryid,
        "caseid": caseid,
        "indi_drug_seq": _as_int(row.get("indi_drug_seq")),
        "indi_pt": normalize_pt(row.get("indi_pt") or row.get("indi_drug")),
    }


def normalize_ther(row: dict[str, Any]) -> dict[str, Any]:
    primaryid = _as_int(row.get("primaryid") or row.get("isr"))
    caseid = _as_int(row.get("caseid")) or primaryid
    return {
        "primaryid": primaryid,
        "caseid": caseid,
        "dsg_drug_seq": _as_int(row.get("dsg_drug_seq") or row.get("drug_seq")),
        "start_dt": _clean_str(row.get("start_dt")),
        "end_dt": _clean_str(row.get("end_dt")),
        "dur": _clean_str(row.get("dur")),
        "dur_cod": _clean_str(row.get("dur_cod")),
    }


__all__ = [
    "normalize_pt",
    "normalize_drug_text",
    "normalize_demo",
    "normalize_drug",
    "normalize_reac",
    "normalize_outc",
    "normalize_rpsr",
    "normalize_indi",
    "normalize_ther",
]
