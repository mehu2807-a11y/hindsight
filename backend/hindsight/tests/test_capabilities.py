"""Capability separation tests for GroundTruthReader, EvidenceStore, AuditLog, and tests_stat."""

from __future__ import annotations

import pathlib

import pytest

from hindsight.eval.ground_truth import GroundTruthReader
from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.tests_stat import falsification
from hindsight.timelock.audit import AuditLog
from hindsight.timelock.evidence import EvidenceStore
from hindsight.timelock.view import AsOfView


def test_ground_truth_reader_isolated_from_replay_gateway() -> None:
    # No shared inheritance with TimeLockGateway or AsOfView
    assert not issubclass(GroundTruthReader, TimeLockGateway)
    assert not issubclass(GroundTruthReader, AsOfView)
    assert not hasattr(TimeLockGateway, "srlc_entries")
    assert not hasattr(TimeLockGateway, "slrc_entries")

    # Direct construction outside eval factory raises
    with pytest.raises(RuntimeError, match="capability boundary"):
        GroundTruthReader()

    reader = GroundTruthReader.open_for_eval()
    kept, dropped = reader.srlc_entries(
        "2019-06-30",
        [
            {"drug": "A", "source_date": "2019-01-01"},
            {"drug": "A", "source_date": "2020-01-01"},
            {"drug": "A"},
        ],
    )
    assert len(kept) == 1
    assert dropped == 2


def test_evidence_store_and_audit_log_standalone(tmp_path: pathlib.Path) -> None:
    ev = EvidenceStore(str(tmp_path / "ev.db"))
    aud = AuditLog(str(tmp_path / "aud.db"))
    try:
        eid_fut = ev.store_computed("stats:future", "2021-01-01", {"val": 99})
        assert ev.get(eid_fut, as_of="2019-06-30") is None
        assert ev.get(eid_fut, as_of="2021-01-01") is not None

        aud.record("r1", "case_view", "asof_view", "lag=90", "2019-06-30", 5, 0)
        rcp = aud.receipt("r1", dropped_future_second_line=0)
        assert rcp["gateway_calls"] == 1
        assert rcp["dropped_future_second_line"] == 0
    finally:
        ev.close()
        aud.close()


def test_all_seven_falsification_modules_importable() -> None:
    for name in (
        "indication_matched_prr",
        "exclude_cosuspect",
        "reporter_stratified",
        "dechallenge_rechallenge",
        "time_to_onset",
        "duplicate_robust",
        "stimulated_reporting",
    ):
        assert callable(getattr(falsification, name))
