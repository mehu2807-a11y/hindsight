"""Tests for Step 6: dev-only isotonic calibrator, logistic baseline, and calibration metrics."""

from __future__ import annotations

import pathlib

import pytest

from hindsight.eval.calibration import (
    IsotonicCalibrator,
    LogisticBaseline,
    brier_score,
    evaluate_calibration,
    log_loss,
)


def test_isotonic_calibrator_refuses_test_drugs_and_is_monotone(tmp_path: pathlib.Path) -> None:
    with pytest.raises(RuntimeError):
        IsotonicCalibrator.fit(
            [0.2, 0.8],
            [0, 1],
            drugs=["PALBOCICLIB"],
            test_drugs={"PALBOCICLIB"},
        )

    probs = [0.1, 0.2, 0.3, 0.4, 0.6, 0.7, 0.8, 0.9]
    labels = [0, 0, 1, 0, 1, 0, 1, 1]
    cal = IsotonicCalibrator.fit(
        probs,
        labels,
        drugs=["DEV1"] * len(probs),
        test_drugs={"TEST1"},
    )
    preds = [cal.predict(p) for p in probs]
    assert all(preds[i] <= preds[i + 1] for i in range(len(preds) - 1))

    out_path = tmp_path / "calibrator.json"
    sha1 = cal.save(out_path)
    loaded, sha2 = IsotonicCalibrator.load(out_path)
    assert sha1 == sha2
    assert [loaded.predict(p) for p in probs] == preds


def test_calibration_metrics_and_logistic_baseline() -> None:
    raw = [0.9, 0.8, 0.7, 0.2, 0.1, 0.3]
    cal_p = [0.8, 0.7, 0.6, 0.2, 0.1, 0.2]
    labels = [1, 1, 0, 0, 0, 0]
    ics = [3.5, 2.8, 1.5, -0.2, -1.0, 0.1]
    a_cnts = [50, 30, 15, 4, 3, 5]

    base = LogisticBaseline.fit(ics, a_cnts, labels)
    assert base.predict(4.0, 60) > base.predict(-1.0, 3)

    report = evaluate_calibration(raw, cal_p, labels, ics, a_cnts)
    assert 0.0 <= report["calibrated_isotonic"]["brier"] <= 1.0
    assert report["calibrated_isotonic"]["brier"] <= report["raw"]["brier"]
    assert report["calibrated_isotonic"]["ece"] >= 0.0
    assert report["calibrated_isotonic"]["bins"]
    assert 0.0 < brier_score(raw, labels) < 1.0
    assert log_loss(raw, labels) > 0.0
