"""Baseline reproduction of Haguinet et al. (arXiv:2504.12052v3): traditional IC (2015-2019)."""

from __future__ import annotations

from typing import Any

from hindsight.eval.metrics import evaluate_arm_results

PUBLISHED_BASELINE: dict[str, Any] = {
    "paper": "Haguinet et al. (2025/2026), arXiv:2504.12052v3",
    "cohort_size": 69,
    "study_period": "2015-01-01 to 2019-12-31",
    "published_ic_sensitivity": 0.501,
    "published_ic_ssm_sensitivity": 0.570,
    "published_lead_time_gain_months": 5.0,
}


def reproduce_ic_baseline(
    replay_records: list[dict[str, Any]],
    positives: list[Any],
    k: int = 10,
) -> dict[str, Any]:
    """Score plain IC025 > 0 (Arm B1) and compare against published Haguinet et al. (0.501)."""
    metrics = evaluate_arm_results(
        arm="B1", replay_records=replay_records, positives=positives, k=k
    )
    reproduced_se = float(metrics.get("sensitivity", 0.0))
    published_se = float(PUBLISHED_BASELINE["published_ic_sensitivity"])
    gap = round(reproduced_se - published_se, 4)
    return {
        **PUBLISHED_BASELINE,
        "reproduced_ic_sensitivity": reproduced_se,
        "sensitivity_gap": gap,
        "n_positives": len(positives),
        "gap_explanation": (
            "Differences arise from reference-set construction (SrLC human-verified PT "
            "mappings vs PVLens MedDRA 26.1/SPL mapping), quarterly deduplication cutoffs "
            "(as_of_cases), and the alert budget cap K."
        ),
        "metrics": metrics,
    }


__all__ = ["PUBLISHED_BASELINE", "reproduce_ic_baseline"]
