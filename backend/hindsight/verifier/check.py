"""Verifier (code, not an agent). Runs after each agent step.

Checks:
- every evidence ID exists and belongs to this run's as_of
- every quote appears verbatim (after whitespace normalization) in cited evidence text
- every number mentioned matches the deterministic stats or profiler evidence
- every cited PMID's edat is on or before T (as_of)

Failure triggers one repair attempt with the failure list; a second failure drops
the offending claim and logs it.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import threading
from dataclasses import dataclass, field
from typing import Any

_WHITESPACE_RE = re.compile(r"\s+")
_NUM_MENTION_RE = re.compile(
    r"\b(?P<label>PRR|ROR|IC025|IC|chi2|chi-square|case_count)\s*(?:[=:]|\bof\b|\bis\b|\bwas\b)\s*(?P<val>-?\d[\d,]*(?:\.\d+)?)"
    r"|\b(?P<label_a>a)\s*=\s*(?P<val_a>\d[\d,]*)",
    re.IGNORECASE,
)
_FOLD_RE = re.compile(r"\b(?P<val>\d[\d,]*(?:\.\d+)?)\s*[- ]?fold\b", re.IGNORECASE)
_CASES_RE = re.compile(
    r"\b(?P<val>\d[\d,]*)\s+(?:cases?|reports?|events?)\b",
    re.IGNORECASE,
)
_PCT_RE = re.compile(r"(?P<val>\d+(?:\.\d+)?)\s*%")
_TEST_CLAIM_RE = re.compile(
    r"\b(?:falsification\s+test|test\s+(?:passed|survived|failed|confirmed|rejected))\b",
    re.IGNORECASE,
)


def _parse_num(raw: str) -> float:
    return float(raw.replace(",", ""))


def normalize_ws(text: str) -> str:
    return _WHITESPACE_RE.sub(" ", text).strip()


@dataclass
class VerifyResult:
    passed: bool
    failures: list[str] = field(default_factory=list)
    dropped_claims: list[dict[str, Any]] = field(default_factory=list)
    kept_claims: list[dict[str, Any]] = field(default_factory=list)
    rejection_count: int = 0
    total_rejection_count: int = 0
    total_checked: int = 0


class Verifier:
    def __init__(
        self,
        gateway: Any,
        stats_store: dict[str, Any] | None = None,
        profiler_store: dict[str, Any] | None = None,
    ):
        self.gateway = gateway
        self.stats_store = stats_store or {}
        self.profiler_store = profiler_store or {}
        self.rejection_counter = 0
        self.total_checked = 0
        self._lock = threading.RLock()

    def verify_claims(self, run_id: str, as_of: str, claims: list[dict[str, Any]]) -> VerifyResult:
        failures: list[str] = []
        dropped: list[dict[str, Any]] = []
        kept: list[dict[str, Any]] = []
        call_rejections = 0
        passed = True
        for claim in claims:
            ok, reason = self._check_one(claim, as_of)
            with self._lock:
                self.total_checked += 1
                if not ok:
                    passed = False
                    call_rejections += 1
                    self.rejection_counter += 1
                    failures.append(reason)
                    dropped.append(claim)
                else:
                    kept.append(claim)
        with self._lock:
            return VerifyResult(
                passed=passed,
                failures=failures,
                dropped_claims=dropped,
                kept_claims=kept,
                rejection_count=call_rejections,
                total_rejection_count=self.rejection_counter,
                total_checked=self.total_checked,
            )

    def _check_one(self, claim: dict[str, Any], as_of: str) -> tuple[bool, str]:
        eids = claim.get("evidence_ids") or []
        if not eids and claim.get("evidence_id"):
            eids = [claim["evidence_id"]]
        if not eids and claim.get("require_evidence", True):
            return False, "missing required evidence_id"

        ev_records: list[dict[str, Any]] = []
        for eid in eids:
            ev = self._get_evidence(str(eid), as_of=as_of)
            if ev is None:
                return False, f"evidence_id {eid} not found"
            if ev.get("as_of") != as_of:
                return False, f"evidence_id {eid} as_of {ev.get('as_of')} != {as_of}"
            src_dt = ev.get("source_date")
            if src_dt:
                try:
                    if dt.date.fromisoformat(str(src_dt)[:10]) > dt.date.fromisoformat(as_of):
                        return False, f"evidence_id {eid} source_date {src_dt} > as_of {as_of}"
                except ValueError:
                    return False, f"evidence_id {eid} invalid source_date {src_dt!r}"
            ev_records.append(ev)

        quote = claim.get("quote")
        if quote:
            norm_q = normalize_ws(str(quote))
            if not norm_q:
                return False, "empty quote"
            matched_quote = any(
                norm_q in normalize_ws(str(ev.get("content", ""))) for ev in ev_records
            )
            if not matched_quote:
                return False, f"quote not verbatim in cited evidence {eids}"

        # Check PMID edat <= T if pmid specified
        pmid = claim.get("pmid")
        if pmid and ev_records:
            for ev in ev_records:
                sd = ev.get("source_date")
                if not sd:
                    return False, f"PMID {pmid} missing edat/source_date"
                if dt.date.fromisoformat(str(sd)[:10]) > dt.date.fromisoformat(as_of):
                    return False, f"PMID {pmid} edat {sd} > as_of {as_of}"

        # Reject "test passed" / falsification claims lacking a falsification:* evidence ID
        combined_text = " ".join(
            str(claim.get(k, "")) for k in ("claim", "text", "reason", "description", "rebuttal")
        )
        if claim.get("require_test_evidence") or _TEST_CLAIM_RE.search(combined_text):
            has_test_ev = any(
                str(ev.get("source_id") or "").startswith("falsification:") for ev in ev_records
            )
            if not has_test_ev:
                return False, "test claim missing executed falsification evidence_id"

        if not self.verify_numbers(claim, ev_records):
            return (
                False,
                f"numeric claim mismatch in {claim.get('text') or claim.get('claim') or claim}",
            )

        return True, ""

    def _get_evidence(self, evidence_id: str, as_of: str | None = None) -> dict[str, Any] | None:
        getter = getattr(self.gateway, "get_evidence", None)
        if callable(getter):
            try:
                if as_of is not None:
                    res = getter(evidence_id, as_of=as_of)
                else:
                    res = getter(evidence_id)
                if isinstance(res, dict):
                    return res
            except TypeError:
                try:
                    res = getter(evidence_id)
                    if isinstance(res, dict):
                        return res
                except Exception:
                    pass
            except Exception:
                pass
        ev_map = getattr(self.gateway, "evidence", {})
        if isinstance(ev_map, dict):
            found = ev_map.get(evidence_id)
            return found if isinstance(found, dict) else None
        return None

    def _collect_numbers(
        self, obj: Any, allowed: dict[str, list[float]], all_nums: list[float]
    ) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                kl = str(k).lower()
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    fv = float(v)
                    allowed.setdefault(kl, []).append(fv)
                    all_nums.append(fv)
                    if 0.0 <= fv <= 1.0 and ("frac" in kl or "overlap" in kl or "ratio" in kl):
                        all_nums.extend([fv * 100.0, (1.0 - fv) * 100.0])
                elif isinstance(v, (dict, list)):
                    self._collect_numbers(v, allowed, all_nums)
        elif isinstance(obj, list):
            for item in obj:
                if isinstance(item, (int, float)) and not isinstance(item, bool):
                    all_nums.append(float(item))
                elif isinstance(item, (dict, list)):
                    self._collect_numbers(item, allowed, all_nums)

    def _allowed_numbers_from_stores(
        self, ev_records: list[dict[str, Any]]
    ) -> tuple[dict[str, list[float]], list[float], str]:
        allowed: dict[str, list[float]] = {}
        all_nums: list[float] = []
        raw_texts: list[str] = []
        with self._lock:
            stores = (dict(self.stats_store), dict(self.profiler_store))
        for src in stores:
            self._collect_numbers(src, allowed, all_nums)
        for ev in ev_records:
            content = str(ev.get("content", ""))
            raw_texts.append(content)
            try:
                parsed = json.loads(content)
                self._collect_numbers(parsed, allowed, all_nums)
            except Exception:
                continue
        # Add derived shares from *_mix and outcomes dicts
        for src in stores:
            for k in ("reporter_type_mix", "country_mix", "sex_mix", "age_band_mix", "source_mix"):
                d = src.get(k)
                if isinstance(d, dict) and d:
                    tot = sum(float(v) for v in d.values() if isinstance(v, (int, float)))
                    if tot > 0:
                        for v in d.values():
                            if isinstance(v, (int, float)):
                                all_nums.append((float(v) / tot) * 100.0)
        return allowed, all_nums, "\n".join(raw_texts)

    @staticmethod
    def _matches_any(mentioned: float, candidates: list[float], min_tol: float = 0.05) -> bool:
        for actual in candidates:
            tol = max(min_tol, abs(actual) * 0.02)
            if abs(mentioned - actual) <= tol:
                return True
        return False

    def verify_numbers(
        self, claim: dict[str, Any], ev_records: list[dict[str, Any]] | None = None
    ) -> bool:
        """Check labeled and prose numeric mentions match deterministic stats/profiler/evidence."""
        allowed, all_nums, raw_ev_text = self._allowed_numbers_from_stores(ev_records or [])
        text_parts = [
            str(claim.get("claim", "")),
            str(claim.get("text", "")),
            str(claim.get("reason", "")),
            str(claim.get("description", "")),
            str(claim.get("rebuttal", "")),
        ]
        combined = " ".join(text_parts)
        for m in _NUM_MENTION_RE.finditer(combined):
            lbl_raw = m.group("label") or m.group("label_a") or ""
            val_raw = m.group("val") or m.group("val_a") or "0"
            lbl = lbl_raw.lower().replace("-", "")
            if lbl == "chisquare":
                lbl = "chi2"
            if lbl not in allowed:
                return False
            if not self._matches_any(_parse_num(val_raw), allowed[lbl]):
                return False

        # Prose fold-change mentions (e.g. "4,438-fold") checked against PRR/ROR when present
        ratio_vals = allowed.get("prr", []) + allowed.get("ror", [])
        if ratio_vals:
            for fm in _FOLD_RE.finditer(combined):
                fv = _parse_num(fm.group("val"))
                if not self._matches_any(fv, ratio_vals, min_tol=0.1):
                    return False

        # Prose case/report counts (e.g. "12 cases") checked against known counts when present
        case_vals = allowed.get("a", []) + allowed.get("case_count", [])
        if case_vals:
            ev_nums = {_parse_num(x) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", raw_ev_text)}
            pool = case_vals + all_nums
            for cm in _CASES_RE.finditer(combined):
                cv = _parse_num(cm.group("val"))
                if not self._matches_any(cv, pool, min_tol=0.5) and cv not in ev_nums:
                    return False

        # Prose percentage mentions (e.g. "37%") checked against ratios/mixes or literal evidence
        pct_vals = [x for x in all_nums if 0.0 <= x <= 100.0]
        if pct_vals or "%" in raw_ev_text:
            ev_pcts = [_parse_num(x) for x in _PCT_RE.findall(raw_ev_text)]
            for pm in _PCT_RE.finditer(combined):
                pv = _parse_num(pm.group("val"))
                if not self._matches_any(pv, pct_vals + ev_pcts, min_tol=1.0):
                    return False

        # Also verify explicit numeric fields if provided on the claim dict
        for key in ("ic025", "prr", "ror", "chi2", "a"):
            if key in claim and claim[key] is not None and key in allowed:
                mentioned = float(claim[key])
                if not self._matches_any(mentioned, allowed[key]):
                    return False
        return True

    def reset(self) -> None:
        with self._lock:
            self.rejection_counter = 0
            self.total_checked = 0


__all__ = ["Verifier", "VerifyResult", "normalize_ws"]
