"""Negative-control pairs & Gaussian empirical null calibration (eval package only).

Implements random-effects Gaussian empirical null MLE on log-PRR with per-pair standard
errors (Schuemie et al., OHDSI empirical calibration framework), plus negative-control
construction excluding any label-version mention or SrLC entry through 2026.
"""

from __future__ import annotations

import csv
import json
import math
import pathlib
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

TARGET_FAR_ARMS: tuple[str, ...] = ("B1", "B3", "B3F", "B3FM")


@dataclass(frozen=True)
class EmpiricalNullFit:
    mu_hat: float
    sigma_hat: float
    n_controls: int
    log_likelihood: float
    median_log_prr: float
    mad_log_prr: float
    converged: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "mu_hat": round(self.mu_hat, 6),
            "sigma_hat": round(self.sigma_hat, 6),
            "n_controls": self.n_controls,
            "log_likelihood": round(self.log_likelihood, 6),
            "median_log_prr": round(self.median_log_prr, 6),
            "mad_log_prr": round(self.mad_log_prr, 6),
            "converged": self.converged,
        }


def log_prr_and_se(a: float, b: float, c: float, d: float) -> tuple[float, float]:
    """Compute log(PRR) and asymptotic SE from 2x2 table counts with +0.5 correction if zero."""
    aa, bb, cc, dd = float(a), float(b), float(c), float(d)
    if min(aa, bb, cc, dd) <= 0.0:
        aa += 0.5
        bb += 0.5
        cc += 0.5
        dd += 0.5
    p1 = aa / (aa + bb)
    p0 = cc / (cc + dd)
    log_prr = math.log(p1 / p0)
    var = (1.0 / aa) - (1.0 / (aa + bb)) + (1.0 / cc) - (1.0 / (cc + dd))
    return (log_prr, math.sqrt(max(var, 1e-12)))


def _median(vals: list[float]) -> float:
    s = sorted(vals)
    n = len(s)
    if n == 0:
        return 0.0
    mid = n // 2
    if n % 2 == 1:
        return s[mid]
    return 0.5 * (s[mid - 1] + s[mid])


def _profile_ll(ys: list[float], ses_sq: list[float], sigma_sq: float) -> tuple[float, float]:
    """Return (profile_log_likelihood, mu_hat) for given sigma^2 >= 0."""
    sum_w = 0.0
    sum_wy = 0.0
    for y, s2 in zip(ys, ses_sq, strict=True):
        w = 1.0 / max(sigma_sq + s2, 1e-12)
        sum_w += w
        sum_wy += w * y
    mu = sum_wy / sum_w
    ll = 0.0
    for y, s2 in zip(ys, ses_sq, strict=True):
        v = max(sigma_sq + s2, 1e-12)
        diff = y - mu
        ll -= 0.5 * (math.log(v) + (diff * diff) / v)
    return (ll, mu)


def fit_empirical_null(
    log_prrs: list[float],
    ses: list[float],
) -> EmpiricalNullFit:
    """Fit y_i ~ Normal(mu, sigma^2 + se_i^2) by exact 1D profile MLE in pure Python."""
    if len(log_prrs) != len(ses):
        raise ValueError("log_prrs and ses must have equal length.")
    clean: list[tuple[float, float]] = [
        (float(y), float(s))
        for y, s in zip(log_prrs, ses, strict=True)
        if math.isfinite(y) and math.isfinite(s) and s > 0.0
    ]
    n = len(clean)
    if n == 0:
        return EmpiricalNullFit(
            mu_hat=0.0,
            sigma_hat=0.0,
            n_controls=0,
            log_likelihood=0.0,
            median_log_prr=0.0,
            mad_log_prr=0.0,
            converged=False,
        )
    ys = [p[0] for p in clean]
    ses_sq = [max(p[1] * p[1], 1e-12) for p in clean]
    med = _median(ys)
    mad = _median([abs(y - med) for y in ys]) * 1.4826

    if n < 2:
        ll0, mu0 = _profile_ll(ys, ses_sq, 0.0)
        return EmpiricalNullFit(
            mu_hat=mu0,
            sigma_hat=0.0,
            n_controls=n,
            log_likelihood=ll0,
            median_log_prr=med,
            mad_log_prr=mad,
            converged=False,
        )

    # Coarse grid over sigma including sigma=0
    upper_sigma = max(2.0, 4.0 * mad)
    candidates = [0.0]
    for i in range(1, 81):
        candidates.append(upper_sigma * (i / 80.0))
    best_sigma = 0.0
    best_ll, best_mu = _profile_ll(ys, ses_sq, 0.0)
    best_idx = 0
    for idx, sig in enumerate(candidates[1:], start=1):
        ll, mu = _profile_ll(ys, ses_sq, sig * sig)
        if ll > best_ll:
            best_ll, best_mu, best_sigma, best_idx = ll, mu, sig, idx

    # Golden-section refinement around best grid cell
    lo = candidates[max(0, best_idx - 1)]
    hi = candidates[min(len(candidates) - 1, best_idx + 1)]
    if hi > lo:
        phi = (math.sqrt(5.0) - 1.0) / 2.0
        a_pt, b_pt = lo, hi
        c_pt = b_pt - phi * (b_pt - a_pt)
        d_pt = a_pt + phi * (b_pt - a_pt)
        ll_c, _ = _profile_ll(ys, ses_sq, c_pt * c_pt)
        ll_d, _ = _profile_ll(ys, ses_sq, d_pt * d_pt)
        for _ in range(40):
            if ll_c > ll_d:
                b_pt, d_pt, ll_d = d_pt, c_pt, ll_c
                c_pt = b_pt - phi * (b_pt - a_pt)
                ll_c, _ = _profile_ll(ys, ses_sq, c_pt * c_pt)
            else:
                a_pt, c_pt, ll_c = c_pt, d_pt, ll_d
                d_pt = a_pt + phi * (b_pt - a_pt)
                ll_d, _ = _profile_ll(ys, ses_sq, d_pt * d_pt)
        sig_mid = 0.5 * (a_pt + b_pt)
        ll_mid, mu_mid = _profile_ll(ys, ses_sq, sig_mid * sig_mid)
        if ll_mid > best_ll:
            best_sigma, best_ll, best_mu = sig_mid, ll_mid, mu_mid

    return EmpiricalNullFit(
        mu_hat=best_mu,
        sigma_hat=best_sigma,
        n_controls=n,
        log_likelihood=best_ll,
        median_log_prr=med,
        mad_log_prr=mad,
        converged=True,
    )


def calibrated_p_value(
    log_prr: float,
    se: float,
    null_fit: EmpiricalNullFit,
    *,
    one_sided: bool = True,
) -> dict[str, float]:
    """Compute empirically calibrated z-score and p-value under Normal(mu_hat, sigma_hat^2+se^2)."""
    denom = math.sqrt(max(null_fit.sigma_hat * null_fit.sigma_hat + se * se, 1e-12))
    z = (log_prr - null_fit.mu_hat) / denom
    p_one = 0.5 * math.erfc(z / math.sqrt(2.0))
    p_two = min(1.0, math.erfc(abs(z) / math.sqrt(2.0)))
    return {
        "z_score": round(z, 6),
        "p_value_one_sided": min(1.0, max(0.0, p_one)),
        "p_value_two_sided": min(1.0, max(0.0, p_two)),
        "p_value": min(1.0, max(0.0, p_one if one_sided else p_two)),
    }


def _term_pattern(term: str) -> re.Pattern[str]:
    clean = re.escape(term.strip().lower())
    return re.compile(rf"(?<![a-z0-9]){clean}(?![a-z0-9])", re.IGNORECASE)


def _term_mentioned(text: str, terms: Iterable[str]) -> bool:
    if not text:
        return False
    low = text.lower()
    for term in terms:
        t = term.strip().lower()
        if not t:
            continue
        if t in low and _term_pattern(t).search(low):
            return True
    return False


def collect_srlc_texts_through(
    srlc_details_path: pathlib.Path | None = None,
    srlc_queue_path: pathlib.Path | None = None,
    max_year: int = 2026,
) -> dict[str, str]:
    """Aggregate all SrLC section/underlined/term text per drug through max_year (eval-only)."""
    buckets: dict[str, list[str]] = {}
    cutoff = f"{max_year}-12-31"
    if srlc_details_path and srlc_details_path.exists():
        raw = json.loads(srlc_details_path.read_text(encoding="utf-8"))
        for drug_rec in raw.get("drugs", []):
            ing = str(drug_rec.get("ingredient") or "").upper()
            if not ing:
                continue
            for supp in drug_rec.get("supplements", []):
                dt_s = str(supp.get("supplement_date") or supp.get("date") or "")[:10]
                if dt_s and dt_s > cutoff:
                    continue
                for sec in supp.get("sections", []):
                    for field in ("plain_text", "underlined_text", "section_title", "text"):
                        val = sec.get(field)
                        if isinstance(val, str) and val.strip():
                            buckets.setdefault(ing, []).append(val)
                        elif isinstance(val, list):
                            buckets.setdefault(ing, []).extend(str(x) for x in val if x)
    if srlc_queue_path and srlc_queue_path.exists():
        with srlc_queue_path.open("r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                ing = str(row.get("drug") or "").upper()
                dt_s = str(row.get("label_date") or "")[:10]
                if not ing or (dt_s and dt_s > cutoff):
                    continue
                for field in ("term", "event_term", "underlined_text", "source_sentence"):
                    val = str(row.get(field) or "").strip()
                    if val:
                        buckets.setdefault(ing, []).append(val)
    return {k: "\n".join(v) for k, v in buckets.items()}


def build_negative_controls(
    cohort_pairs: Iterable[tuple[str, str]],
    all_label_texts_by_drug: dict[str, str],
    srlc_texts_by_drug: dict[str, str],
    *,
    synonyms_by_pt: dict[str, list[str]] | None = None,
    require_label_text: bool = True,
) -> list[dict[str, str]]:
    """Select (drug, pt) pairs with zero mention in any label version and zero SrLC through 2026."""
    seen: set[tuple[str, str]] = set()
    kept: list[dict[str, str]] = []
    syns = synonyms_by_pt or {}
    for drug, pt in cohort_pairs:
        d_up = drug.strip().upper()
        pt_low = pt.strip().lower()
        if not d_up or not pt_low or (d_up, pt_low) in seen:
            continue
        seen.add((d_up, pt_low))
        lbl_txt = all_label_texts_by_drug.get(d_up, "")
        if require_label_text and not lbl_txt.strip():
            continue
        srlc_txt = srlc_texts_by_drug.get(d_up, "")
        check_terms = [pt_low, *[s.lower() for s in syns.get(pt_low, [])]]
        if _term_mentioned(lbl_txt, check_terms):
            continue
        if _term_mentioned(srlc_txt, check_terms):
            continue
        kept.append(
            {
                "drug": d_up,
                "pt": pt_low,
                "source": "no_label_version_no_srlc_through_2026",
            }
        )
    kept.sort(key=lambda r: (r["drug"], r["pt"]))
    return kept


def fit_null_by_as_of(
    observations_by_as_of: dict[str, list[dict[str, Any]]],
    neg_control_pairs: set[tuple[str, str]],
) -> dict[str, dict[str, Any]]:
    """Fit Gaussian empirical null at each as_of date and compute calibrated p-values."""
    out: dict[str, dict[str, Any]] = {}
    for as_of in sorted(observations_by_as_of):
        rows = observations_by_as_of[as_of]
        neg_log_prrs: list[float] = []
        neg_ses: list[float] = []
        for r in rows:
            key = (str(r.get("drug", "")).upper(), str(r.get("event", "")).lower())
            if key not in neg_control_pairs:
                continue
            counts = r.get("counts") or {}
            a = counts.get("a")
            b = counts.get("b")
            c = counts.get("c")
            d = counts.get("d")
            if a is not None and b is not None and c is not None and d is not None:
                lp, se = log_prr_and_se(float(a), float(b), float(c), float(d))
                neg_log_prrs.append(lp)
                neg_ses.append(se)
            elif r.get("log_prr") is not None and r.get("se") is not None:
                neg_log_prrs.append(float(r["log_prr"]))
                neg_ses.append(float(r["se"]))
        fit = fit_empirical_null(neg_log_prrs, neg_ses)
        calibrated: list[dict[str, Any]] = []
        for r in rows:
            counts = r.get("counts") or {}
            if None not in (counts.get("a"), counts.get("b"), counts.get("c"), counts.get("d")):
                lp, se = log_prr_and_se(
                    float(counts["a"]),
                    float(counts["b"]),
                    float(counts["c"]),
                    float(counts["d"]),
                )
            elif r.get("log_prr") is not None and r.get("se") is not None:
                lp, se = float(r["log_prr"]), float(r["se"])
            else:
                continue
            cal = calibrated_p_value(lp, se, fit, one_sided=True)
            calibrated.append(
                {
                    "drug": str(r.get("drug", "")).upper(),
                    "event": str(r.get("event", "")).lower(),
                    "log_prr": round(lp, 6),
                    "se": round(se, 6),
                    **cal,
                }
            )
        out[as_of] = {
            "empirical_null": fit.to_dict(),
            "calibrated_pairs": calibrated,
        }
    return out


def evaluate_negative_control_far(
    replays_by_arm: dict[str, list[dict[str, Any]]],
    neg_controls: Iterable[dict[str, str] | tuple[str, str]],
    *,
    k: int = 10,
    arms: tuple[str, ...] = TARGET_FAR_ARMS,
) -> dict[str, Any]:
    """Compute false alarm rate on negative controls for B1, B3, B3F, and B3FM."""
    neg_set: set[tuple[str, str]] = set()
    for item in neg_controls:
        if isinstance(item, dict):
            neg_set.add((str(item.get("drug", "")).upper(), str(item.get("pt", "")).lower()))
        else:
            neg_set.add((str(item[0]).upper(), str(item[1]).lower()))

    by_arm: dict[str, dict[str, Any]] = {}
    for arm in arms:
        recs = replays_by_arm.get(arm)
        if recs is None:
            continue
        evaluated = 0
        flagged = 0
        unique_seen: set[tuple[str, str]] = set()
        unique_flagged: set[tuple[str, str]] = set()
        for rec in recs:
            eligible = [
                d
                for d in rec.get("dossiers", [])
                if str(d.get("decision", "")).upper() != "ALREADY_LABELED"
            ][:k]
            for dos in eligible:
                pair = (str(dos.get("drug", "")).upper(), str(dos.get("event", "")).lower())
                if pair not in neg_set:
                    continue
                evaluated += 1
                unique_seen.add(pair)
                if str(dos.get("decision", "")).upper() == "INVESTIGATE":
                    flagged += 1
                    unique_flagged.add(pair)
        # Also report pair-level FAR over the full negative-control set
        pair_far = (len(unique_flagged) / len(neg_set)) if neg_set else None
        eval_far = (flagged / evaluated) if evaluated else None
        by_arm[arm] = {
            "n_neg_controls_total": len(neg_set),
            "n_neg_controls_evaluated": evaluated,
            "n_unique_neg_controls_seen": len(unique_seen),
            "n_flagged_investigate": flagged,
            "n_unique_flagged": len(unique_flagged),
            "false_alarm_rate_evaluated": (
                round(eval_far, 4) if eval_far is not None else None
            ),
            "false_alarm_rate_over_set": (
                round(pair_far, 4) if pair_far is not None else None
            ),
        }
    return {
        "n_negative_controls": len(neg_set),
        "arms": by_arm,
    }


__all__ = [
    "TARGET_FAR_ARMS",
    "EmpiricalNullFit",
    "log_prr_and_se",
    "fit_empirical_null",
    "calibrated_p_value",
    "collect_srlc_texts_through",
    "build_negative_controls",
    "fit_null_by_as_of",
    "evaluate_negative_control_far",
]
