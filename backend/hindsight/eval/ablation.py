"""Agency ablation comparison: B3F vs B3F_ALL and B3F_RAND with paired bootstrap CIs."""

from __future__ import annotations

from typing import Any

from hindsight.eval.metrics import paired_bootstrap_diff


def _aligned_vectors(
    a_map: dict[str, float],
    b_map: dict[str, float],
) -> tuple[list[float], list[float]]:
    keys = sorted(set(a_map) & set(b_map))
    return ([float(a_map[k]) for k in keys], [float(b_map[k]) for k in keys])


def _compare_pair(
    ref_metrics: dict[str, Any],
    cand_metrics: dict[str, Any],
    *,
    n_resamples: int = 2000,
    seed: int = 42,
) -> dict[str, Any]:
    ref_pd: dict[str, dict[str, float]] = ref_metrics.get("per_drug_metrics") or {}
    cand_pd: dict[str, dict[str, float]] = cand_metrics.get("per_drug_metrics") or {}

    def _diff(metric_key: str) -> dict[str, float]:
        va, vb = _aligned_vectors(
            {d: float(v.get(metric_key, 0.0)) for d, v in ref_pd.items()},
            {d: float(v.get(metric_key, 0.0)) for d, v in cand_pd.items()},
        )
        return paired_bootstrap_diff(va, vb, n_resamples=n_resamples, seed=seed)

    return {
        "n_paired_drugs": len(set(ref_pd) & set(cand_pd)),
        "sensitivity_diff_ref_minus_cand": _diff("sensitivity"),
        "false_alarms_diff_ref_minus_cand": _diff("false_alarms"),
        "tests_per_dossier_diff_ref_minus_cand": _diff("tests_per_dossier"),
        "cost_per_dossier_diff_ref_minus_cand": _diff("cost_per_dossier_usd"),
    }


def compare_agency_ablation(
    results_by_arm: dict[str, dict[str, Any]],
    *,
    ref_arm: str = "B3F",
    n_resamples: int = 2000,
    seed: int = 42,
) -> dict[str, Any] | None:
    """Compare agent-selected B3F against B3F_ALL and B3F_RAND using paired bootstrap CIs."""
    ref = results_by_arm.get(ref_arm)
    if ref is None:
        return None
    arms_summary: dict[str, dict[str, Any]] = {}
    for arm_name in (ref_arm, "B3F_ALL", "B3F_RAND"):
        m = results_by_arm.get(arm_name)
        if m is None:
            continue
        arms_summary[arm_name] = {
            "sensitivity": float(m.get("sensitivity", 0.0)),
            "sensitivity_ci": list(m.get("sensitivity_ci", [0.0, 0.0])),
            "false_alarms": int(m.get("false_alarms", 0)),
            "tests_per_dossier": float(m.get("tests_per_dossier", 0.0)),
            "cost_per_dossier_usd": float(m.get("cost_per_dossier_usd", 0.0)),
        }
    comparisons: dict[str, dict[str, Any]] = {}
    for cand_arm in ("B3F_ALL", "B3F_RAND"):
        if cand_arm in results_by_arm:
            comparisons[f"{ref_arm}_vs_{cand_arm}"] = _compare_pair(
                ref,
                results_by_arm[cand_arm],
                n_resamples=n_resamples,
                seed=seed,
            )
    if not comparisons:
        return None
    return {
        "reference_arm": ref_arm,
        "arms": arms_summary,
        "paired_bootstrap": comparisons,
        "note": (
            "false_alarms is an upper bound (INVESTIGATE alerts unmatched in SrLC; "
            "unlabeled signals may still represent real ADRs)."
        ),
    }


__all__ = ["compare_agency_ablation"]
