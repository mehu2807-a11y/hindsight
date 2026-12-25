"""Unit tests for negative-control construction and Gaussian empirical null MLE."""

from __future__ import annotations

import math
import random
from typing import Any

from hindsight.eval.negative_controls import (
    build_negative_controls,
    calibrated_p_value,
    evaluate_negative_control_far,
    fit_empirical_null,
    fit_null_by_as_of,
    log_prr_and_se,
)


def test_empirical_null_fit_recovers_mu_and_sigma_on_synthetic_data() -> None:
    rng = random.Random(12345)
    true_mu = 0.45
    true_sigma = 0.30
    log_prrs: list[float] = []
    ses: list[float] = []
    for _ in range(400):
        se = rng.uniform(0.08, 0.25)
        total_sd = math.sqrt(true_sigma * true_sigma + se * se)
        y = rng.gauss(true_mu, total_sd)
        log_prrs.append(y)
        ses.append(se)

    fit = fit_empirical_null(log_prrs, ses)
    assert fit.converged is True
    assert fit.n_controls == 400
    assert abs(fit.mu_hat - true_mu) < 0.08
    assert abs(fit.sigma_hat - true_sigma) < 0.08

    # Check empirical Type-I error rate at alpha=0.05 on independent draws from the same null
    false_pos = 0
    n_test = 1000
    for _ in range(n_test):
        se = rng.uniform(0.08, 0.25)
        y = rng.gauss(true_mu, math.sqrt(true_sigma * true_sigma + se * se))
        pv = calibrated_p_value(y, se, fit, one_sided=True)["p_value"]
        if pv < 0.05:
            false_pos += 1
    fpr = false_pos / n_test
    assert 0.02 <= fpr <= 0.09

    # A strong injected positive signal must get a very small calibrated p-value
    sig_p = calibrated_p_value(true_mu + 4.0 * 0.35, 0.15, fit, one_sided=True)["p_value"]
    assert sig_p < 0.001


def test_build_negative_controls_excludes_label_and_srlc_mentions() -> None:
    pairs = [
        ("DRUGA", "nausea"),  # mentioned in label -> exclude
        ("DRUGA", "syncope"),  # mentioned in SrLC -> exclude
        ("DRUGA", "alopecia"),  # absent in both -> keep
        ("DRUGB", "alopecia"),  # no label text -> exclude when require_label_text=True
    ]
    labels = {"DRUGA": "Adverse reactions include nausea and headache."}
    srlc = {"DRUGA": "Warnings updated for syncope events in 2024."}
    res = build_negative_controls(pairs, labels, srlc, require_label_text=True)
    assert res == [
        {
            "drug": "DRUGA",
            "pt": "alopecia",
            "source": "no_label_version_no_srlc_through_2026",
        }
    ]


def test_log_prr_and_se_handles_zero_cell_and_fit_by_as_of() -> None:
    lp, se = log_prr_and_se(0, 10, 5, 95)
    assert math.isfinite(lp) and math.isfinite(se) and se > 0.0

    obs = {
        "2019-06-30": [
            {
                "drug": "DRUGA",
                "event": "neg1",
                "counts": {"a": 4, "b": 96, "c": 40, "d": 960},
            },
            {
                "drug": "DRUGA",
                "event": "neg2",
                "counts": {"a": 5, "b": 95, "c": 50, "d": 950},
            },
            {
                "drug": "DRUGA",
                "event": "sig1",
                "counts": {"a": 30, "b": 70, "c": 10, "d": 990},
            },
        ]
    }
    fitted = fit_null_by_as_of(obs, {("DRUGA", "neg1"), ("DRUGA", "neg2")})
    assert "2019-06-30" in fitted
    assert fitted["2019-06-30"]["empirical_null"]["n_controls"] == 2
    p_map = {r["event"]: r["p_value"] for r in fitted["2019-06-30"]["calibrated_pairs"]}
    assert p_map["sig1"] < p_map["neg1"]


def test_evaluate_negative_control_far_across_arms() -> None:
    neg = [("DRUGA", "alopecia"), ("DRUGB", "vertigo")]

    def _rec(event_a: str, dec_a: str, event_b: str, dec_b: str) -> list[dict[str, Any]]:
        return [
            {
                "drug": "DRUGA",
                "as_of": "2019-06-30",
                "dossiers": [{"drug": "DRUGA", "event": event_a, "decision": dec_a}],
            },
            {
                "drug": "DRUGB",
                "as_of": "2019-06-30",
                "dossiers": [{"drug": "DRUGB", "event": event_b, "decision": dec_b}],
            },
        ]

    far = evaluate_negative_control_far(
        {
            "B1": _rec("alopecia", "INVESTIGATE", "vertigo", "INVESTIGATE"),
            "B3": _rec("alopecia", "INVESTIGATE", "vertigo", "MONITOR"),
            "B3F": _rec("alopecia", "MONITOR", "vertigo", "MONITOR"),
            "B3FM": _rec("alopecia", "MONITOR", "vertigo", "DISMISS"),
        },
        neg,
    )
    assert far["arms"]["B1"]["false_alarm_rate_evaluated"] == 1.0
    assert far["arms"]["B3"]["false_alarm_rate_evaluated"] == 0.5
    assert far["arms"]["B3F"]["false_alarm_rate_evaluated"] == 0.0
    assert far["arms"]["B3FM"]["false_alarm_rate_evaluated"] == 0.0
