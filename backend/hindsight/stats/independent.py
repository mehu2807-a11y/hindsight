"""Independent second implementation of 2x2 disproportionality statistics.

Uses algebraic determinant form for Yates-corrected chi-square and exact
Gamma distribution CDF/quantile (via incomplete gamma inversion) for comparison
against the Norén et al. (2013) closed-form IC025 approximation.
"""

from __future__ import annotations

import math


def independent_prr(a: int, b: int, c: int, d: int) -> float | None:
    """PRR via cross-rate ratio [a*(c+d)] / [c*(a+b)]."""
    if (a + b) == 0 or (c + d) == 0 or c == 0:
        return None
    return (a * (c + d)) / (c * (a + b))


def independent_ror(a: int, b: int, c: int, d: int) -> float | None:
    """ROR via odds ratio (a/b) / (c/d)."""
    if b == 0 or c == 0:
        return None
    return (a / b) / (c / d)


def independent_chi2_yates(a: int, b: int, c: int, d: int) -> float | None:
    """Algebraic determinant formula: N * max(0, |ad - bc| - N/2)^2 / ((a+b)(c+d)(a+c)(b+d))."""
    n = a + b + c + d
    denom = (a + b) * (c + d) * (a + c) * (b + d)
    if n == 0 or denom == 0:
        return None
    adj = max(0.0, abs(a * d - b * c) - n / 2.0)
    return (n * (adj**2)) / denom


def _regularized_gamma_p(k: float, x: float) -> float:
    """Lower regularized incomplete gamma P(k, x) via series/continued fraction."""
    if x <= 0.0:
        return 0.0
    if x < k + 1.0:
        ap = k
        total = 1.0 / k
        delta = total
        for _ in range(200):
            ap += 1.0
            delta *= x / ap
            total += delta
            if abs(delta) < abs(total) * 1e-13:
                break
        return total * math.exp(-x + k * math.log(x) - math.lgamma(k))
    # Lentz continued fraction for Q(k, x) = 1 - P(k, x)
    b = x + 1.0 - k
    c = 1.0 / 1e-30
    d = 1.0 / b
    h = d
    for i in range(1, 200):
        an = -i * (i - k)
        b += 2.0
        d = an * d + b
        if abs(d) < 1e-30:
            d = 1e-30
        c = b + an / c
        if abs(c) < 1e-30:
            c = 1e-30
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-13:
            break
    q = math.exp(-x + k * math.log(x) - math.lgamma(k)) * h
    return max(0.0, min(1.0, 1.0 - q))


def _gamma_quantile(shape: float, prob: float) -> float:
    lo, hi = 0.0, max(1.0, shape * 2.0 + 20.0)
    while _regularized_gamma_p(shape, hi) < prob:
        hi *= 2.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if _regularized_gamma_p(shape, mid) < prob:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def independent_ic_exact_gamma(a: int, b: int, c: int, d: int) -> dict[str, float | None]:
    """Compute shrinkage IC and exact Gamma(a + 0.5, E_ab + 0.5) 2.5% credible bound."""
    n = a + b + c + d
    if n == 0:
        return {"ic": None, "ic025_exact": None}
    e_ab = ((a + b) * (a + c)) / n
    ic = math.log((a + 0.5) / (e_ab + 0.5)) / math.log(2.0)
    q025 = _gamma_quantile(a + 0.5, 0.025)
    ic025_exact = math.log(q025 / (e_ab + 0.5)) / math.log(2.0)
    return {"ic": ic, "ic025_exact": ic025_exact}


__all__ = [
    "independent_prr",
    "independent_ror",
    "independent_chi2_yates",
    "independent_ic_exact_gamma",
]
