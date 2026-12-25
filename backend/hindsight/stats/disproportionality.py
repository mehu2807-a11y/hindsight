"""Disproportionality statistics: PRR, ROR, IC/IC025, chi-square with Yates.

Formulas & Literature Citations:
- PRR & Evans criteria: Evans, S. J. W., Waller, P. C., & Davis, S. (2001).
  "Use of proportional reporting ratios (PRRs) for signal generation from
  spontaneous adverse drug reaction reports." Pharmacoepidemiology and Drug
  Safety, 10(6), 483-486.
- ROR: van Puijenbroek, E. P., et al. (2002). "A comparison of measures of
  disproportionality for signal detection in spontaneous reporting systems
  for adverse drug reactions." Pharmacoepidemiology and Drug Safety, 11(1), 3-10.
- IC / IC025 (shrinkage Gamma-Poisson form): Norén, G. N., Hopstadius, J.,
  & Bate, A. (2013). "Shrinkage observed-to-expected ratios for robust and
  transparent large-scale pattern discovery." Statistical Methods in Medical
  Research, 22(1), 57-69.
  - IC = log2((a + 0.5) / (E_ab + 0.5)), where E_ab = (a+b)(a+c)/N
  - IC025 ≈ IC - 3.3*(a+0.5)^(-1/2) - 2*(a+0.5)^(-3/2)

Zero-cell rules (explicit, no silent division by zero):
- If a + b == 0 or c + d == 0 or c == 0 -> PRR is None.
- If a == 0 and c > 0 -> PRR = 0.0, PRR SE and 95% CI are None (ln(0) undefined).
- If b == 0 or c == 0 -> ROR is None.
- If a == 0 or d == 0 (with b > 0, c > 0) -> ROR = 0.0, ROR SE and 95% CI are None.
- If any row/col marginal is 0 or N == 0 -> chi2_yates is None.
- If N == 0 -> IC and IC025 are None.
"""

from __future__ import annotations

import math


def _safe_div(num: float, den: float) -> float | None:
    if den == 0:
        return None
    return num / den


def prr(a: int, b: int, c: int, d: int) -> dict[str, float | None]:
    """PRR = [a/(a+b)] / [c/(c+d)]. SE(ln PRR) = sqrt(1/a - 1/(a+b) + 1/c - 1/(c+d))."""
    risk_drug = _safe_div(a, a + b)
    risk_bg = _safe_div(c, c + d)
    if risk_drug is None or risk_bg is None or risk_bg == 0:
        return {"prr": None, "prr_se": None, "ci_lower": None, "ci_upper": None}
    prr_val = risk_drug / risk_bg
    if a == 0:
        return {"prr": 0.0, "prr_se": None, "ci_lower": None, "ci_upper": None}
    var = (1.0 / a) - (1.0 / (a + b)) + (1.0 / c) - (1.0 / (c + d))
    se = math.sqrt(max(0.0, var))
    ln = math.log(prr_val)
    return {
        "prr": prr_val,
        "prr_se": se,
        "ci_lower": math.exp(ln - 1.96 * se),
        "ci_upper": math.exp(ln + 1.96 * se),
    }


def ror(a: int, b: int, c: int, d: int) -> dict[str, float | None]:
    """ROR = (a*d)/(b*c). SE(ln ROR) = sqrt(1/a + 1/b + 1/c + 1/d)."""
    if b == 0 or c == 0:
        return {"ror": None, "ror_se": None, "ci_lower": None, "ci_upper": None}
    ror_val = (a * d) / (b * c)
    if a == 0 or d == 0:
        return {"ror": 0.0, "ror_se": None, "ci_lower": None, "ci_upper": None}
    se = math.sqrt(1.0 / a + 1.0 / b + 1.0 / c + 1.0 / d)
    ln = math.log(ror_val)
    return {
        "ror": ror_val,
        "ror_se": se,
        "ci_lower": math.exp(ln - 1.96 * se),
        "ci_upper": math.exp(ln + 1.96 * se),
    }


def chi2_yates(a: int, b: int, c: int, d: int) -> float | None:
    """Chi-square with Yates continuity correction. Returns None if any marginal is zero."""
    n = a + b + c + d
    if n == 0:
        return None
    row1 = a + b
    row2 = c + d
    col1 = a + c
    col2 = b + d
    if row1 == 0 or row2 == 0 or col1 == 0 or col2 == 0:
        return None
    e11 = row1 * col1 / n
    e12 = row1 * col2 / n
    e21 = row2 * col1 / n
    e22 = row2 * col2 / n
    if e11 == 0 or e12 == 0 or e21 == 0 or e22 == 0:
        return None
    return (
        (max(0.0, abs(a - e11) - 0.5)) ** 2 / e11
        + (max(0.0, abs(b - e12) - 0.5)) ** 2 / e12
        + (max(0.0, abs(c - e21) - 0.5)) ** 2 / e21
        + (max(0.0, abs(d - e22) - 0.5)) ** 2 / e22
    )


def ic_bcpnn(a: int, b: int, c: int, d: int) -> dict[str, float | None]:
    """IC (shrinkage form) = log2((a + 0.5) / (E_ab + 0.5)), E_ab = (a+b)(a+c)/N.

    IC025 closed-form approximation (Norén, Hopstadius, & Bate 2013, SMMR 22(1):57-69):
    IC025 ≈ IC - 3.3*(a + 0.5)^(-1/2) - 2*(a + 0.5)^(-3/2).
    """
    n = a + b + c + d
    if n == 0:
        return {"ic": None, "ic025": None}
    e_ab = ((a + b) * (a + c)) / n
    ic = math.log2((a + 0.5) / (e_ab + 0.5))
    a05 = a + 0.5
    ic025 = ic - 3.3 * (a05**-0.5) - 2.0 * (a05**-1.5)
    return {"ic": ic, "ic025": ic025}


def signal_rules(a: int, b: int, c: int, d: int) -> dict[str, bool]:
    prr_res = prr(a, b, c, d)
    chi2 = chi2_yates(a, b, c, d)
    ic_res = ic_bcpnn(a, b, c, d)
    evans = bool(
        prr_res["prr"] is not None
        and prr_res["prr"] >= 2.0
        and chi2 is not None
        and chi2 >= 4.0
        and a >= 3
    )
    ic_rule = bool(ic_res["ic025"] is not None and ic_res["ic025"] > 0.0)
    return {"evans": evans, "ic025_rule": ic_rule}


def compute_all_stats(
    drug: str, event: str, as_of: str, a: int, b: int, c: int, d: int
) -> dict[str, object]:
    prr_res = prr(a, b, c, d)
    ror_res = ror(a, b, c, d)
    chi2 = chi2_yates(a, b, c, d)
    ic_res = ic_bcpnn(a, b, c, d)
    rules = signal_rules(a, b, c, d)
    return {
        "drug": drug,
        "event": event,
        "as_of": as_of,
        "counts": {"a": a, "b": b, "c": c, "d": d, "n": a + b + c + d},
        "prr": prr_res["prr"],
        "prr_se": prr_res["prr_se"],
        "prr_ci_lower": prr_res["ci_lower"],
        "prr_ci_upper": prr_res["ci_upper"],
        "ror": ror_res["ror"],
        "ror_se": ror_res["ror_se"],
        "ror_ci_lower": ror_res["ci_lower"],
        "ror_ci_upper": ror_res["ci_upper"],
        "chi2": chi2,
        "ic": ic_res["ic"],
        "ic025": ic_res["ic025"],
        "evans_signal": rules["evans"],
        "ic_signal": rules["ic025_rule"],
    }


def counts2x2(a: int, b: int, c: int, d: int) -> dict[str, int]:
    return {"a": a, "b": b, "c": c, "d": d, "n": a + b + c + d}


__all__ = [
    "prr",
    "ror",
    "chi2_yates",
    "ic_bcpnn",
    "signal_rules",
    "compute_all_stats",
    "counts2x2",
]
