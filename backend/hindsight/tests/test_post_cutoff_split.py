"""Unit tests for pre-cutoff vs post-cutoff reference-set split."""

from __future__ import annotations

from typing import Any

from hindsight.eval.metrics import evaluate_arm_results, generate_evidence_md
from hindsight.eval.reference import (
    Positive,
    cutoff_split_tag,
    split_pre_post_cutoff,
    tag_positives_by_cutoff,
)
from hindsight.llm.adapters import documented_cutoff_for_model


def test_cutoff_tagging_boundary() -> None:
    cutoff = documented_cutoff_for_model("gemini-4-hydrogen")
    assert cutoff == "2026-03-31"
    assert cutoff_split_tag("2026-03-31", cutoff) == "pre_cutoff"
    assert cutoff_split_tag("2026-04-01", cutoff) == "post_cutoff"
    assert cutoff_split_tag("", cutoff) == "unknown"


def test_split_and_tag_positives() -> None:
    positives = [
        Positive(drug="A", pt_set=["syncope"], section="Warnings", label_date="2024-11-01"),
        Positive(drug="B", pt_set=["rash"], section="Adverse", label_date="2026-03-31"),
        Positive(drug="C", pt_set=["sepsis"], section="Boxed", label_date="2026-05-15"),
    ]
    pre, post = split_pre_post_cutoff(positives, "2026-03-31")
    assert [p.drug for p in pre] == ["A", "B"]
    assert [p.drug for p in post] == ["C"]
    tagged = tag_positives_by_cutoff(positives, "2026-03-31")
    assert [t["cutoff_split"] for t in tagged] == ["pre_cutoff", "pre_cutoff", "post_cutoff"]


def test_evaluate_arm_results_reports_pre_and_post_cutoff() -> None:
    positives = [
        Positive(drug="DRUGA", pt_set=["syncope"], section="Warnings", label_date="2025-06-01"),
        Positive(drug="DRUGB", pt_set=["rash"], section="Adverse", label_date="2026-06-01"),
    ]
    replays: list[dict[str, Any]] = [
        {
            "drug": "DRUGA",
            "as_of": "2025-01-01",
            "wall_clock_s": 0.1,
            "model_stats": {"total_cost_usd": 0.01, "total_calls": 2},
            "dossiers": [
                {
                    "drug": "DRUGA",
                    "event": "syncope",
                    "decision": "INVESTIGATE",
                    "priority_score": [3, 3, 1.2, 5],
                }
            ],
        },
        {
            "drug": "DRUGB",
            "as_of": "2026-01-01",
            "wall_clock_s": 0.1,
            "model_stats": {"total_cost_usd": 0.01, "total_calls": 2},
            "dossiers": [
                {
                    "drug": "DRUGB",
                    "event": "headache",
                    "decision": "MONITOR",
                    "priority_score": [2, 1, 0.1, 3],
                }
            ],
        },
    ]
    metrics = evaluate_arm_results(
        "B3F",
        replays,
        positives,
        k=10,
        judge_cutoff_date="2026-03-31",
    )
    assert metrics["judge_cutoff_date"] == "2026-03-31"
    assert metrics["pre_cutoff"]["n_positives"] == 1
    assert metrics["pre_cutoff"]["sensitivity"] == 1.0
    assert metrics["post_cutoff"]["n_positives"] == 1
    assert metrics["post_cutoff"]["sensitivity"] == 0.0

    md = generate_evidence_md({"B3F": metrics})
    assert "Pre-Cutoff vs Post-Cutoff Sens@K" in md
    assert "2026-03-31" in md
