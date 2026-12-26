"""RUN 3 tests for scripts/tune_dev.py: 108-grid default, multi-date scoring,
untouched check-fold scoring once after selection, and dev-only guard.
"""

from __future__ import annotations

import pathlib
import sys
from dataclasses import dataclass
from typing import Any

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import tune_dev  # noqa: E402


@dataclass(frozen=True)
class _FakePositive:
    drug: str
    pt_set: list[str]
    label_date: str


def test_default_grid_is_108_combinations() -> None:
    grid = tune_dev.build_stage_a_grid()
    assert len(grid) == 108
    assert len(set(grid)) == 108


def test_collect_dev_replay_dates_spans_multiple_quarters_and_guards_test() -> None:
    cohort_dev = [
        {"ingredient": "DEVDRUG_A", "approval_date": "2015-03-10"},
        {"ingredient": "DEVDRUG_B", "approval_date": "2016-01-15"},
    ]
    dmap = tune_dev.collect_dev_replay_dates(cohort_dev, test_drugs={"TESTDRUG_Z"})
    assert len(dmap["DEVDRUG_A"]) > 1
    assert "2018-06-30" in dmap["DEVDRUG_A"]
    assert "2019-12-31" in dmap["DEVDRUG_A"]
    assert "2016-06-30" in dmap["DEVDRUG_A"]
    with pytest.raises(RuntimeError, match="TEST-SET CONTAMINATION BLOCKED"):
        tune_dev.collect_dev_replay_dates(
            [{"ingredient": "TESTDRUG_Z", "approval_date": "2016-01-01"}],
            test_drugs={"TESTDRUG_Z"},
        )


def test_check_fold_excluded_from_selection_and_scored_once_after() -> None:
    dev_drugs = [f"DEV_{i:02d}" for i in range(15)]
    dates = ["2017-06-30", "2018-06-30"]
    dates_by_drug = dict.fromkeys(dev_drugs, dates)

    # Build synthetic signals where early detection on 2017-06-30 matters (multi-date!)
    signals_by_date: dict[str, dict[str, list[dict[str, Any]]]] = {
        "2017-06-30": {},
        "2018-06-30": {},
    }
    dev_positives: list[_FakePositive] = []
    for d in dev_drugs:
        signals_by_date["2017-06-30"][d] = [
            {
                "event": "rash",
                "counts": {"a": 4},
                "prr": 2.5,
                "chi2": 5.0,
                "ic025": 0.4,
            }
        ]
        signals_by_date["2018-06-30"][d] = [
            {
                "event": "rash",
                "counts": {"a": 8},
                "prr": 3.5,
                "chi2": 10.0,
                "ic025": 1.2,
            }
        ]
        dev_positives.append(_FakePositive(drug=d, pt_set=["rash"], label_date="2019-06-30"))

    # Spy on evaluate_arm_results calls so we verify check fold is scored strictly ONCE at the end
    orig_eval = tune_dev.evaluate_arm_results
    call_log: list[tuple[str, set[str]]] = []

    def _spy_eval(
        arm: str, recs: list[dict[str, Any]], pos: list[Any], **kw: Any
    ) -> dict[str, Any]:
        call_log.append((arm, {str(r["drug"]) for r in recs}))
        return orig_eval(arm, recs, pos, **kw)

    tune_dev.evaluate_arm_results = _spy_eval  # type: ignore[assignment]
    try:
        rows, best, check_score, check_fold = tune_dev.run_stage_a_tuning(
            dev_drugs=dev_drugs,
            test_drugs={"TEST_X"},
            dates_by_drug=dates_by_drug,
            signals_by_date=signals_by_date,
            dev_positives=dev_positives,
            grid=tune_dev.build_stage_a_grid(max_trials=6),
            k=5,
            sig_time_s=0.1,
        )
    finally:
        tune_dev.evaluate_arm_results = orig_eval  # type: ignore[assignment]

    assert len(rows) == 6
    assert best is not None
    assert check_score is not None
    assert len(check_fold) > 0
    # Verify check fold never appeared in any tuning fold evaluation
    cset = set(check_fold)
    tuning_calls = [(arm, ds) for arm, ds in call_log if arm == "StageA"]
    check_calls = [(arm, ds) for arm, ds in call_log if arm == "StageA_check_fold"]
    assert tuning_calls
    assert all(ds.isdisjoint(cset) for _, ds in tuning_calls)
    assert len(check_calls) == 1
    assert check_calls[0][1] == cset
    assert check_score["trial_id"] == best["trial_id"]
    assert check_score["n_replays"] == len(check_fold) * len(dates)
    assert check_score["sens_at_k"] > 0.0
    assert "n_dates=2" in str(rows[0]["notes"])
