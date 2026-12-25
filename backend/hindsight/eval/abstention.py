"""Dual-model Judge abstention analysis and risk-coverage curve (eval package only)."""

from __future__ import annotations

from typing import Any


def _is_error(decision: str, label: int) -> int:
    dec = decision.upper()
    pred_pos = 1 if dec == "INVESTIGATE" else 0
    return 1 if pred_pos != int(bool(label)) else 0


def risk_coverage_curve(
    items: list[dict[str, Any]],
    *,
    n_points: int = 10,
) -> dict[str, Any]:
    """Compute abstention operating point, risk-coverage curve, and AURC."""
    if not items:
        return {
            "n_total": 0,
            "n_abstained": 0,
            "abstention_rate": 0.0,
            "coverage": 0.0,
            "selective_risk": None,
            "aurc": None,
            "curve": [],
        }

    total = len(items)
    abstained = [
        it
        for it in items
        if bool(it.get("abstained")) or str(it.get("decision", "")).upper() == "NEEDS_HUMAN"
    ]
    covered = [it for it in items if it not in abstained]
    cov_rate = len(covered) / total
    sel_risk = (
        sum(_is_error(str(it.get("decision", "")), int(it.get("label", 0))) for it in covered)
        / len(covered)
        if covered
        else None
    )

    # Sort all non-abstained items (or all items with explicit confidence score) descending
    scored: list[tuple[float, int]] = []
    for it in items:
        if str(it.get("decision", "")).upper() == "NEEDS_HUMAN":
            raw_dec = str(it.get("primary_decision") or it.get("decision") or "MONITOR")
        else:
            raw_dec = str(it.get("decision", "MONITOR"))
        sc = float(it.get("score", 0.0))
        err = _is_error(raw_dec, int(it.get("label", 0)))
        scored.append((sc, err))
    scored.sort(key=lambda pair: pair[0], reverse=True)

    # Build risk-coverage curve over evenly spaced coverage counts
    steps = sorted(
        {
            max(1, min(total, round(total * frac / max(1, n_points))))
            for frac in range(1, max(1, n_points) + 1)
        }
    )
    curve: list[dict[str, Any]] = []
    for cnt in steps:
        sub = scored[:cnt]
        errs = sum(e for _, e in sub)
        curve.append(
            {
                "threshold": round(sub[-1][0], 6),
                "coverage": round(cnt / total, 4),
                "n_covered": cnt,
                "n_errors": errs,
                "risk": round(errs / cnt, 4),
            }
        )

    aurc = None
    if curve:
        if len(curve) == 1:
            aurc = curve[0]["risk"]
        else:
            area = 0.0
            for prev, curr in zip(curve, curve[1:], strict=False):
                dx = float(curr["coverage"]) - float(prev["coverage"])
                area += 0.5 * (float(prev["risk"]) + float(curr["risk"])) * dx
            span = float(curve[-1]["coverage"]) - float(curve[0]["coverage"])
            aurc = round(area / span, 4) if span > 0.0 else curve[0]["risk"]

    return {
        "n_total": total,
        "n_abstained": len(abstained),
        "abstention_rate": round(len(abstained) / total, 4),
        "coverage": round(cov_rate, 4),
        "selective_risk": round(sel_risk, 4) if sel_risk is not None else None,
        "aurc": aurc,
        "curve": curve,
    }


__all__ = ["risk_coverage_curve"]
