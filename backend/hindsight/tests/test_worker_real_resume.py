"""Tests proving worker main() executes real registered steps after lease expiry."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import time

from sqlalchemy import create_engine

from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.orchestrator.journal import StepJournal
from hindsight.pipeline.context import StepContext
from hindsight.pipeline.registry import get_step
from hindsight.pipeline.steps import register_all_steps

BACKEND = pathlib.Path(__file__).resolve().parents[2]


def test_second_process_executes_abandoned_step_for_real(tmp_path: pathlib.Path) -> None:
    register_all_steps()
    db_url = f"sqlite:///{(tmp_path / 'w.db').as_posix()}"
    engine = create_engine(db_url)
    journal = StepJournal(engine)
    journal.create_run("r_resume", "2019-06-30", 10000, 1.0, lag_days=30, mode="fake")

    inp = {
        "as_of": "2019-06-30",
        "lag_days": 30,
        "demo_rows": [
            {"primaryid": 1, "caseid": 1, "caseversion": 1, "fda_dt": "2019-01-10"},
            {"primaryid": 2, "caseid": 1, "caseversion": 2, "fda_dt": "2019-05-01"},
            {"primaryid": 3, "caseid": 2, "caseversion": 1, "fda_dt": "2019-06-15"},
        ],
        "deleted_caseids": [],
    }
    in_json = json.dumps(inp, sort_keys=True)
    sid = journal.claim_step(
        "r_resume",
        "case_view",
        "ih_cv",
        lease_seconds=0.1,
        step_version="1",
        input_json=in_json,
    )
    assert sid is not None
    # Simulate worker 1 dying and lease expiring
    time.sleep(0.2)

    subprocess.check_call(
        [
            sys.executable,
            "-m",
            "hindsight.orchestrator.worker",
            "--run-id",
            "r_resume",
            "--database-url",
            db_url,
            "--lease-seconds",
            "60",
            "--once",
        ],
        cwd=str(BACKEND),
    )

    out_raw = journal.get_step_output("r_resume", "case_view", "ih_cv")
    assert out_raw is not None
    resumed_out = json.loads(out_raw)
    assert "resumed_by_worker" not in resumed_out

    # Direct uninterrupted execution must match byte-for-byte on computed cases/evidence
    gw = TimeLockGateway(":memory:")
    direct = get_step("case_view").execute(
        StepContext(run_id="r_resume", as_of="2019-06-30", lag_days=30, gateway=gw),
        in_json,
    )
    gw.close()
    assert json.dumps(resumed_out, sort_keys=True) == json.dumps(
        direct.model_dump(), sort_keys=True, default=str
    )
    assert len(resumed_out["cases"]) == 1
    assert resumed_out["cases"][0]["primaryid"] == 2
    assert resumed_out["dropped_future"] == 1
    engine.dispose()


def test_worker_fails_unregistered_step_instead_of_placeholder(tmp_path: pathlib.Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'w2.db').as_posix()}"
    engine = create_engine(db_url)
    journal = StepJournal(engine)
    journal.create_run("r_bad", "2019-06-30", 1000, 1.0)
    journal.enqueue_step("r_bad", "does_not_exist", "ih_bad", step_version="1", input_json="{}")

    subprocess.check_call(
        [
            sys.executable,
            "-m",
            "hindsight.orchestrator.worker",
            "--run-id",
            "r_bad",
            "--database-url",
            db_url,
            "--once",
        ],
        cwd=str(BACKEND),
    )
    assert journal.step_status("r_bad", "does_not_exist", "ih_bad") == "failed"
    assert journal.get_step_output("r_bad", "does_not_exist", "ih_bad") is None
    engine.dispose()
