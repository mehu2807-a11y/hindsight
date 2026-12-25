"""Tests for the 50-attempt adversarial Leak Hunter suite."""

from __future__ import annotations

import pathlib

from hindsight.eval.leak_hunter import run_leak_hunter


def test_leak_hunter_blocks_all_50_attempts(tmp_path: pathlib.Path) -> None:
    report = run_leak_hunter(tmp_path)
    assert report["total_attempts"] == 50
    assert report["succeeded"] == 0, [
        a for a in report["attempts"] if a["outcome"] == "succeeded"
    ]
    assert report["blocked"] == 50
