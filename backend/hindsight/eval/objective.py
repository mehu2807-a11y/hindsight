"""Evaluation objective J, grouped k-fold CV, one-SE rule, and hard test-split guard.

Implements docs/EVAL_OBJECTIVE.md (audit-and-tuning.md §3–§4):
  J = 0.50 * Sens@K + 0.30 * TWD + 0.20 * Precision@K_lb
      - lambda_cost * max(0, cost_per_replay - cost_target) / cost_target
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ObjectiveWeights:
    w_sens: float = 0.50
    w_twd: float = 0.30
    w_prec_lb: float = 0.20
    lambda_cost: float = 0.10
    cost_target_usd: float = 0.05


def assert_dev_only(drug_ids: list[str] | set[str], test_drugs: set[str]) -> None:
    """Hard guard: fail immediately if any test-split drug appears in tuning inputs."""
    leak = sorted({d.strip().upper() for d in drug_ids} & {t.strip().upper() for t in test_drugs})
    if leak:
        raise RuntimeError(
            f"TEST-SET CONTAMINATION BLOCKED: test-split drugs present in tuning input: {leak}"
        )


def compute_objective_j(
    sens_at_k: float,
    twd: float,
    precision_at_k_lb: float,
    cost_per_replay_usd: float = 0.0,
    weights: ObjectiveWeights | None = None,
) -> float:
    w = weights or ObjectiveWeights()
    cost_pen = 0.0
    if w.cost_target_usd > 0.0 and cost_per_replay_usd > w.cost_target_usd:
        cost_pen = w.lambda_cost * (cost_per_replay_usd - w.cost_target_usd) / w.cost_target_usd
    return w.w_sens * sens_at_k + w.w_twd * twd + w.w_prec_lb * precision_at_k_lb - cost_pen


def make_grouped_folds(
    dev_drugs: list[str],
    n_folds: int = 5,
    seed: int = 42,
    holdout_check_fold: bool = True,
) -> tuple[list[list[str]], list[str]]:
    """Assign dev drugs into deterministic grouped folds (or LOOCV if <15 drugs).

    When holdout_check_fold is True and len(folds) >= 3, reserves the last fold
    as the untouched check fold never used for hyperparameter selection.
    """
    unique_drugs = sorted({d.strip().upper() for d in dev_drugs if d.strip()})
    if not unique_drugs:
        return ([], [])
    rng = random.Random(seed)
    shuffled = list(unique_drugs)
    rng.shuffle(shuffled)
    k = len(shuffled) if len(shuffled) < 15 else min(n_folds, len(shuffled))
    folds: list[list[str]] = [[] for _ in range(k)]
    for idx, d in enumerate(shuffled):
        folds[idx % k].append(d)
    for f in folds:
        f.sort()
    if holdout_check_fold and len(folds) >= 3:
        return (folds[:-1], folds[-1])
    return (folds, [])


def mean_and_se(values: list[float]) -> tuple[float, float]:
    n = len(values)
    if n == 0:
        return (0.0, 0.0)
    mu = sum(values) / n
    if n == 1:
        return (mu, 0.0)
    var = sum((x - mu) ** 2 for x in values) / (n - 1)
    return (mu, math.sqrt(var / n))


def select_one_se(trials: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Apply the one-standard-error rule among guardrail-valid trials.

    Among configurations whose mean J >= best_mean_J - best_SE, choose the
    simplest / cheapest configuration (lowest cost_per_replay, then lowest complexity).
    """
    valid = [t for t in trials if t.get("guardrails_ok", False)]
    if not valid:
        return None
    best = max(valid, key=lambda t: float(t.get("j_mean", float("-inf"))))
    threshold = float(best["j_mean"]) - float(best.get("j_se", 0.0))
    candidates = [t for t in valid if float(t.get("j_mean", float("-inf"))) >= threshold]
    return min(
        candidates,
        key=lambda t: (
            float(t.get("cost_per_replay_usd", 0.0)),
            float(t.get("complexity", 0.0)),
            -float(t.get("j_mean", 0.0)),
        ),
    )


def check_guardrails(
    time_lock_violations: int,
    ref_set_agent_access: int,
    manual_claim_failures: int,
    cost_per_replay_usd: float,
    latency_p95_s: float,
    max_cost_per_replay_usd: float = 0.50,
    max_latency_p95_s: float = 120.0,
) -> tuple[bool, list[str]]:
    """Verify hard constraints from audit-and-tuning.md §3.2."""
    failures: list[str] = []
    if time_lock_violations != 0:
        failures.append(f"time_lock_violations={time_lock_violations} != 0")
    if ref_set_agent_access != 0:
        failures.append(f"ref_set_agent_access={ref_set_agent_access} != 0")
    if manual_claim_failures != 0:
        failures.append(f"manual_claim_failures={manual_claim_failures} != 0")
    if cost_per_replay_usd > max_cost_per_replay_usd:
        failures.append(
            f"cost_per_replay_usd={cost_per_replay_usd:.4f} > {max_cost_per_replay_usd:.4f}"
        )
    if latency_p95_s > max_latency_p95_s:
        failures.append(f"latency_p95_s={latency_p95_s:.2f} > {max_latency_p95_s:.2f}")
    return (len(failures) == 0, failures)


__all__ = [
    "ObjectiveWeights",
    "assert_dev_only",
    "compute_objective_j",
    "make_grouped_folds",
    "mean_and_se",
    "select_one_se",
    "check_guardrails",
]
