"""Tests for the centralized reveal guard (sealed run + T + 24 months <= data_end_date)."""

from __future__ import annotations

import json
import pathlib

from hindsight.eval.reveal import can_reveal_run, reveal_label_changes, reveal_label_changes_checked


def test_can_reveal_run_enforces_sealed_and_24m_window() -> None:
    assert can_reveal_run(
        is_sealed=False, as_of="2019-06-30", data_end_date="2026-09-30"
    ) == (False, "run_not_sealed")

    ok, reason = can_reveal_run(
        is_sealed=True, as_of="2025-03-31", data_end_date="2026-09-30"
    )
    assert ok is False
    assert reason == "outcome_window_open_until_2027-03-31"

    assert can_reveal_run(
        is_sealed=True, as_of="2024-09-30", data_end_date="2026-09-30"
    ) == (True, "allowed")


def test_reveal_label_changes_fail_closed(tmp_path: pathlib.Path) -> None:
    ref = tmp_path / "reference_set.json"
    ref.write_text(
        json.dumps(
            [
                {
                    "drug": "DRUGA",
                    "pt_set": ["syncope"],
                    "section": "Warnings",
                    "label_date": "2020-05-01",
                }
            ]
        ),
        encoding="utf-8",
    )
    # Fail closed when called without sealed + mature arguments
    assert reveal_label_changes(ref, "DRUGA") == []
    rows_open, rsn_open = reveal_label_changes_checked(
        ref, "DRUGA", is_sealed=True, as_of="2025-06-30", data_end_date="2026-09-30"
    )
    assert rows_open == []
    assert rsn_open.startswith("outcome_window_open_until_")

    # Allowed when sealed and 24-month outcome window has closed
    rows_ok, rsn_ok = reveal_label_changes_checked(
        ref, "DRUGA", is_sealed=True, as_of="2019-06-30", data_end_date="2026-09-30"
    )
    assert rsn_ok == "allowed"
    assert len(rows_ok) == 1
    assert rows_ok[0]["drug"] if "drug" in rows_ok[0] else rows_ok[0]["section"] == "Warnings"
