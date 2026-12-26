"""Arch Task 6 tests: per-step receipts, Merkle root, timing split, Compose hardening."""

from __future__ import annotations

import pathlib

from sqlalchemy import create_engine

from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.llm.gateway import ModelGateway
from hindsight.orchestrator.journal import StepJournal
from hindsight.orchestrator.workflows import ReplayConfig, Workflow
from hindsight.provenance.merkle import compute_merkle_root
from hindsight.tests.test_characterization_replay import fixed_bundle, fixed_fake_adapter

ROOT = pathlib.Path(__file__).resolve().parents[3]


def test_completed_steps_emit_receipts_merkle_root_and_timings(tmp_path: pathlib.Path) -> None:
    gw = TimeLockGateway(str(tmp_path / "gw.db"))
    engine = create_engine(f"sqlite:///{(tmp_path / 'j.db').as_posix()}")
    journal = StepJournal(engine)
    wf = Workflow(
        gateway=gw,
        model_gateway=ModelGateway(adapter=fixed_fake_adapter()),
        journal=journal,
    )
    res = wf.replay(
        ReplayConfig(
            run_id="r_receipts",
            drug_set=["CHARDRUG"],
            T="2018-06-30",
            arm="B3",
            lag_days=0,
            candidate_rule="all",
            a_min=1,
            enable_stage_a_filters=False,
        ),
        faers_bundle=fixed_bundle(),
    )
    steps = journal.list_steps("r_receipts")
    completed = [s for s in steps if s.status == "completed"]
    assert completed
    assert all(len(s.receipt_hash) == 64 for s in completed)
    assert all(s.queue_ms >= 0 and s.model_ms >= 0 and s.tool_ms >= 0 for s in completed)
    expected_root = compute_merkle_root([s.receipt_hash for s in completed])
    assert res["receipt_count"] == len(completed)
    assert res["merkle_root"] == expected_root
    gw.close()
    engine.dispose()


def test_docker_compose_requires_password_and_hides_5432() -> None:
    txt = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "POSTGRES_PASSWORD: hindsight" not in txt
    assert "hindsight:hindsight@postgres" not in txt
    assert '"5432:5432"' not in txt
    assert "POSTGRES_PASSWORD:?" in txt
