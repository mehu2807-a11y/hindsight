"""Backtested probabilistic forecast calibration (Step 6).

Provides:
- Pure-Python Pool Adjacent Violators (PAV) Isotonic calibrator fit strictly on dev
  walk-forward outcomes (guarded by assert_dev_only).
- Pure-Python L2-regularized Logistic Regression baseline on (IC025, log1p(a)).
- Brier score, log loss, Expected Calibration Error (ECE), and reliability diagram bins.
"""

from __future__ import annotations

import json
import math
import pathlib
from dataclasses import dataclass
from typing import Any

from hindsight.core.hashing import sha256_bytes
from hindsight.eval.objective import assert_dev_only


def _clip_prob(p: float, eps: float = 1e-6) -> float:
    return max(eps, min(1.0 - eps, float(p)))


def _sigmoid(z: float) -> float:
    if z >= 0.0:
        ez = math.exp(-min(z, 60.0))
        return 1.0 / (1.0 + ez)
    ez = math.exp(max(z, -60.0))
    return ez / (1.0 + ez)


@dataclass
class IsotonicCalibrator:
    """Monotone piecewise-constant PAV isotonic regression calibrator."""

    x_thresholds: list[float]
    y_values: list[float]
    fit_split: str = "dev"
    n_samples: int = 0

    @classmethod
    def fit(
        cls,
        probs: list[float],
        labels: list[int],
        *,
        drugs: list[str],
        test_drugs: set[str],
        fit_split: str = "dev",
    ) -> IsotonicCalibrator:
        assert_dev_only(drugs, test_drugs)
        if not probs or len(probs) != len(labels):
            return cls(
                x_thresholds=[0.0, 1.0],
                y_values=[0.0, 1.0],
                fit_split=fit_split,
                n_samples=0,
            )
        paired = sorted(zip([float(p) for p in probs], [float(y) for y in labels], strict=False))
        # Pool Adjacent Violators Algorithm (PAVA)
        blocks: list[list[float]] = []  # [sum_y, count, min_x, max_x]
        for x, y in paired:
            blocks.append([y, 1.0, x, x])
            while len(blocks) >= 2:
                prev_mean = blocks[-2][0] / blocks[-2][1]
                cur_mean = blocks[-1][0] / blocks[-1][1]
                if prev_mean > cur_mean:
                    b = blocks.pop()
                    blocks[-1][0] += b[0]
                    blocks[-1][1] += b[1]
                    blocks[-1][3] = b[3]
                else:
                    break
        xs = [b[3] for b in blocks]
        ys = [round(b[0] / b[1], 6) for b in blocks]
        return cls(x_thresholds=xs, y_values=ys, fit_split=fit_split, n_samples=len(probs))

    def predict(self, prob: float) -> float:
        if not self.x_thresholds:
            return _clip_prob(prob, 0.0)
        p = float(prob)
        for thr, val in zip(self.x_thresholds, self.y_values, strict=False):
            if p <= thr:
                return val
        return self.y_values[-1]

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "isotonic_pav",
            "fit_split": self.fit_split,
            "n_samples": self.n_samples,
            "x_thresholds": self.x_thresholds,
            "y_values": self.y_values,
        }

    def save(self, path: str | pathlib.Path) -> str:
        p = pathlib.Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        raw = (json.dumps(self.to_dict(), indent=2) + "\n").encode("utf-8")
        p.write_bytes(raw)
        return sha256_bytes(raw)

    @classmethod
    def load(cls, path: str | pathlib.Path) -> tuple[IsotonicCalibrator, str]:
        p = pathlib.Path(path)
        raw = p.read_bytes()
        data = json.loads(raw.decode("utf-8"))
        cal = cls(
            x_thresholds=[float(x) for x in data.get("x_thresholds", [])],
            y_values=[float(y) for y in data.get("y_values", [])],
            fit_split=str(data.get("fit_split", "dev")),
            n_samples=int(data.get("n_samples", 0)),
        )
        return cal, sha256_bytes(raw)


@dataclass
class LogisticBaseline:
    """L2-regularized logistic regression baseline on (IC025, log1p(a))."""

    weights: list[float]
    bias: float

    @classmethod
    def fit(
        cls,
        ic025_vals: list[float],
        a_vals: list[int],
        labels: list[int],
        *,
        lr: float = 0.1,
        l2: float = 0.05,
        steps: int = 400,
    ) -> LogisticBaseline:
        n = len(labels)
        if n == 0:
            return cls(weights=[0.0, 0.0], bias=0.0)
        xs = [
            (float(ic), math.log1p(max(0, int(a))))
            for ic, a in zip(ic025_vals, a_vals, strict=False)
        ]
        ys = [float(y) for y in labels]
        w0, w1, b = 0.0, 0.0, 0.0
        for _ in range(steps):
            g0 = g1 = gb = 0.0
            for (x0, x1), y in zip(xs, ys, strict=False):
                err = _sigmoid(w0 * x0 + w1 * x1 + b) - y
                g0 += err * x0
                g1 += err * x1
                gb += err
            w0 -= lr * ((g0 / n) + l2 * w0)
            w1 -= lr * ((g1 / n) + l2 * w1)
            b -= lr * (gb / n)
        return cls(weights=[round(w0, 6), round(w1, 6)], bias=round(b, 6))

    def predict(self, ic025: float, a_count: int) -> float:
        z = (
            self.weights[0] * float(ic025)
            + self.weights[1] * math.log1p(max(0, int(a_count)))
            + self.bias
        )
        return round(_sigmoid(z), 6)


def brier_score(probs: list[float], labels: list[int]) -> float:
    if not probs:
        return 0.0
    return sum((float(p) - float(y)) ** 2 for p, y in zip(probs, labels, strict=False)) / len(probs)


def log_loss(probs: list[float], labels: list[int]) -> float:
    if not probs:
        return 0.0
    tot = 0.0
    for p, y in zip(probs, labels, strict=False):
        cp = _clip_prob(p)
        yv = float(y)
        tot -= yv * math.log(cp) + (1.0 - yv) * math.log(1.0 - cp)
    return tot / len(probs)


def reliability_diagram(
    probs: list[float], labels: list[int], n_bins: int = 10
) -> tuple[float, list[dict[str, float | int]]]:
    """Return (ECE, reliability bins)."""
    if not probs:
        return 0.0, []
    bins: list[dict[str, float | int]] = []
    n = len(probs)
    ece = 0.0
    for b_idx in range(n_bins):
        lo = b_idx / n_bins
        hi = (b_idx + 1) / n_bins
        members = [
            (float(p), float(y))
            for p, y in zip(probs, labels, strict=False)
            if (lo <= float(p) < hi) or (b_idx == n_bins - 1 and float(p) == hi)
        ]
        if not members:
            continue
        mean_p = sum(p for p, _ in members) / len(members)
        mean_y = sum(y for _, y in members) / len(members)
        ece += (len(members) / n) * abs(mean_p - mean_y)
        bins.append(
            {
                "bin_low": round(lo, 2),
                "bin_high": round(hi, 2),
                "count": len(members),
                "mean_predicted": round(mean_p, 4),
                "observed_rate": round(mean_y, 4),
            }
        )
    return round(ece, 6), bins


def evaluate_calibration(
    raw_probs: list[float],
    calibrated_probs: list[float],
    labels: list[int],
    ic025_vals: list[float],
    a_vals: list[int],
) -> dict[str, Any]:
    baseline = LogisticBaseline.fit(ic025_vals, a_vals, labels)
    base_probs = [baseline.predict(ic, a) for ic, a in zip(ic025_vals, a_vals, strict=False)]
    raw_ece, raw_bins = reliability_diagram(raw_probs, labels)
    cal_ece, cal_bins = reliability_diagram(calibrated_probs, labels)
    base_ece, base_bins = reliability_diagram(base_probs, labels)
    return {
        "n_samples": len(labels),
        "raw": {
            "brier": round(brier_score(raw_probs, labels), 6),
            "log_loss": round(log_loss(raw_probs, labels), 6),
            "ece": raw_ece,
            "bins": raw_bins,
        },
        "calibrated_isotonic": {
            "brier": round(brier_score(calibrated_probs, labels), 6),
            "log_loss": round(log_loss(calibrated_probs, labels), 6),
            "ece": cal_ece,
            "bins": cal_bins,
        },
        "baseline_logistic_ic025_a": {
            "weights": baseline.weights,
            "bias": baseline.bias,
            "brier": round(brier_score(base_probs, labels), 6),
            "log_loss": round(log_loss(base_probs, labels), 6),
            "ece": base_ece,
            "bins": base_bins,
        },
    }


__all__ = [
    "IsotonicCalibrator",
    "LogisticBaseline",
    "brier_score",
    "evaluate_calibration",
    "log_loss",
    "reliability_diagram",
]
