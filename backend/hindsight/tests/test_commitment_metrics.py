"""Tests for Innovation Step 4: binding-prediction metrics with counts, denominators, 95% CIs."""

from __future__ import annotations

from hindsight.eval.metrics import compute_commitment_metrics


def test_compute_commitment_metrics_without_reference_set() -> None:
    replays = [
        {
            "drug": "DRUGA",
            "as_of": "2018-06-30",
            "dossiers": [
                {
                    "drug": "DRUGA",
                    "event": "syncope",
                    "as_of": "2018-06-30",
                    "decision": "MONITOR",
                    "verdict_raw": "INVESTIGATE",
                    "verdict_enforced": "MONITOR",
                    "override_attempt": True,
                    "commitments": [
                        {"status": "FAILED"},
                        {"status": "SURVIVED"},
                        {"status": "NOT_EVALUABLE"},
                    ],
                },
                {
                    "drug": "DRUGA",
                    "event": "rash",
                    "as_of": "2018-06-30",
                    "decision": "MONITOR",
                    "verdict_raw": "MONITOR",
                    "verdict_enforced": "MONITOR",
                    "override_attempt": False,
                    "commitments": [{"status": "SURVIVED"}],
                },
            ],
        }
    ]
    res = compute_commitment_metrics(replays, positives=None)
    assert res["commitments_total"] == 4
    assert res["failed_count"] == 1
    assert res["survived_count"] == 2
    assert res["not_evaluable_count"] == 1
    assert res["commitment_failure_rate"]["numerator"] == 1
    assert res["commitment_failure_rate"]["denominator"] == 3
    assert res["override_rate"]["numerator"] == 1
    assert res["override_rate"]["denominator"] == 1
    assert res["override_rate"]["rate"] == 1.0
    assert res["verdicts_changed_by_enforcement"]["numerator"] == 1
    assert res["verdicts_changed_by_enforcement"]["denominator"] == 2
    assert res["false_alarms_removed"] is None
    assert res["true_signals_lost"] is None


def test_compute_commitment_metrics_with_reference_set() -> None:
    replays = [
        {
            "drug": "DRUGA",
            "as_of": "2018-06-30",
            "dossiers": [
                {
                    "drug": "DRUGA",
                    "event": "syncope",
                    "as_of": "2018-06-30",
                    "decision": "MONITOR",
                    "verdict_raw": "INVESTIGATE",
                    "verdict_enforced": "MONITOR",
                    "override_attempt": True,
                    "commitments": [{"status": "FAILED"}],
                },
                {
                    "drug": "DRUGA",
                    "event": "false_ev",
                    "as_of": "2018-06-30",
                    "decision": "MONITOR",
                    "verdict_raw": "INVESTIGATE",
                    "verdict_enforced": "MONITOR",
                    "override_attempt": True,
                    "commitments": [{"status": "FAILED"}],
                },
            ],
        }
    ]
    pos = [{"drug": "DRUGA", "pt_set": ["syncope"], "label_date": "2019-06-01"}]
    res = compute_commitment_metrics(replays, positives=pos)
    assert res["true_signals_lost"] == 1
    assert res["false_alarms_removed"] == 1
