"""Tests for Phase 2/3a fixes: per-replay model_stats delta, probe_status casing,
TWD/AUPRC/p50/p95/rejection_rate, items.csv, objective J, grouped CV, and one-SE rule.
"""

from __future__ import annotations

import pathlib

import pytest

from hindsight.eval.metrics import evaluate_arm_results
from hindsight.eval.objective import (
    ObjectiveWeights,
    assert_dev_only,
    check_guardrails,
    compute_objective_j,
    make_grouped_folds,
    select_one_se,
)
from hindsight.eval.runner import _write_items_csv


def test_assert_dev_only_blocks_test_drugs() -> None:
    assert_dev_only(["DRUG_A", "drug_b"], {"DRUG_C"})
    with pytest.raises(RuntimeError, match="TEST-SET CONTAMINATION BLOCKED"):
        assert_dev_only(["DRUG_A", "drug_c"], {"DRUG_C"})


def test_objective_j_and_one_se_rule() -> None:
    w = ObjectiveWeights(
        w_sens=0.5,
        w_twd=0.3,
        w_prec_lb=0.2,
        lambda_cost=0.1,
        cost_target_usd=0.05,
    )
    j_no_pen = compute_objective_j(0.6, 0.5, 0.25, cost_per_replay_usd=0.04, weights=w)
    assert j_no_pen == pytest.approx(0.5 * 0.6 + 0.3 * 0.5 + 0.2 * 0.25)
    j_pen = compute_objective_j(0.6, 0.5, 0.25, cost_per_replay_usd=0.10, weights=w)
    assert j_pen == pytest.approx(j_no_pen - 0.1)

    trials = [
        {
            "id": "complex",
            "j_mean": 0.52,
            "j_se": 0.05,
            "cost_per_replay_usd": 0.20,
            "complexity": 3,
            "guardrails_ok": True,
        },
        {
            "id": "simple",
            "j_mean": 0.49,
            "j_se": 0.04,
            "cost_per_replay_usd": 0.02,
            "complexity": 1,
            "guardrails_ok": True,
        },
        {
            "id": "invalid",
            "j_mean": 0.99,
            "j_se": 0.01,
            "cost_per_replay_usd": 0.01,
            "complexity": 1,
            "guardrails_ok": False,
        },
    ]
    chosen = select_one_se(trials)
    assert chosen is not None and chosen["id"] == "simple"

    ok, fails = check_guardrails(0, 0, 0, 0.01, 10.0)
    assert ok and not fails
    bad, b_fails = check_guardrails(1, 0, 0, 0.99, 130.0)
    assert not bad and len(b_fails) == 3


def test_grouped_folds_holdout_disjoint() -> None:
    drugs = [f"DRUG_{i:02d}" for i in range(20)]
    tune_folds, check_fold = make_grouped_folds(drugs, n_folds=5, seed=42, holdout_check_fold=True)
    assert len(tune_folds) == 4
    assert len(check_fold) == 4
    seen = [d for f in tune_folds for d in f] + check_fold
    assert sorted(seen) == sorted(drugs)


def test_twd_auprc_latency_and_items_csv(tmp_path: pathlib.Path) -> None:
    positives = [
        {"drug": "DRUG_A", "pt_set": ["Rash"], "label_date": "2019-06-30"},
        {"drug": "DRUG_A", "pt_set": ["Nausea"], "label_date": "2019-06-30"},
    ]
    records = [
        {
            "drug": "DRUG_A",
            "as_of": "2018-06-30",
            "wall_clock_s": 2.0,
            "verifier_rejections": 1,
            "model_stats": {"total_cost_usd": 0.01, "total_calls": 4},
            "dossiers": [
                {
                    "drug": "DRUG_A",
                    "event": "rash",
                    "decision": "INVESTIGATE",
                    "confidence": "high",
                    "priority_score": [3, 3, 2.0, 10],
                    "stats": {"ic025": 2.0, "prr": 4.0, "counts": {"a": 10}},
                    "evidence_ids": ["e1"],
                },
                {
                    "drug": "DRUG_A",
                    "event": "headache",
                    "decision": "DISMISS",
                    "confidence": "low",
                    "priority_score": [1, 1, 0.2, 5],
                    "stats": {"ic025": 0.2, "prr": 1.1, "counts": {"a": 5}},
                    "evidence_ids": [],
                },
            ],
        }
    ]
    m = evaluate_arm_results(
        "B3",
        records,
        positives,
        probe_known_map={("DRUG_A", "rash"): True},
        k=2,
    )
    assert m["sensitivity"] == 0.5
    assert m["twd"] == pytest.approx(365.0 / 730.0 / 2.0, abs=1e-4)
    assert m["precision_at_k_lower_bound"] == 1.0
    assert m["auprc_lower_bound"] == 1.0
    assert m["verifier_rejection_rate"] == 0.25
    assert m["latency_p50_s"] == 2.0
    assert m["probe_known"]["detected"] == 1
    assert m["probe_unknown"]["n_positives"] == 1

    csv_p = tmp_path / "items.csv"
    _write_items_csv(csv_p, records, positives, k=2)
    text = csv_p.read_text(encoding="utf-8")
    assert "rash" in text and "labeled_after_as_of" in text
