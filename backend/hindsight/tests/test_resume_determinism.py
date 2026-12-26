"""Resume-equivalence, zero-double-spend, and determinism tests."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import time

from sqlalchemy import create_engine

from hindsight.orchestrator.journal import StepJournal
from hindsight.provenance.merkle import compute_merkle_root, receipt_leaf_hash
from hindsight.provenance.receipts import step_content_key

BACKEND = pathlib.Path(__file__).resolve().parents[2]


def _run_cv_chain(db_path: pathlib.Path, *, simulate_crash: bool) -> tuple[str, int]:
    db_url = f"sqlite:///{db_path.as_posix()}"
    engine = create_engine(db_url)
    journal = StepJournal(engine)
    run_id = "det_run"
    journal.create_run(
        run_id,
        "2019-06-30",
        10000,
        1.0,
        arm="B3",
        lag_days=30,
        config_sha256="fixed_cfg",
        role_models={"judge": {"provider": "fake", "model_id": "fake-deterministic"}},
        mode="fake",
    )

    payload = {
        "as_of": "2019-06-30",
        "lag_days": 30,
        "demo_rows": [
            {"primaryid": 1, "caseid": 1, "caseversion": 1, "fda_dt": "2019-01-10"},
            {"primaryid": 2, "caseid": 1, "caseversion": 2, "fda_dt": "2019-05-01"},
            {"primaryid": 3, "caseid": 2, "caseversion": 1, "fda_dt": "2019-06-15"},
        ],
        "deleted_caseids": [],
    }
    in_json = json.dumps(payload, sort_keys=True)
    key = step_content_key(
        step_name="case_view",
        step_version="1",
        inp=payload,
        config_sha256="fixed_cfg",
    )
    if simulate_crash:
        sid = journal.claim_step(
            run_id, "case_view", key, lease_seconds=0.1, step_version="1", input_json=in_json
        )
        assert sid is not None
        time.sleep(0.2)
    else:
        journal.enqueue_step(run_id, "case_view", key, step_version="1", input_json=in_json)

    subprocess.check_call(
        [
            sys.executable,
            "-m",
            "hindsight.orchestrator.worker",
            "--run-id",
            run_id,
            "--database-url",
            db_url,
            "--lease-seconds",
            "60",
            "--once",
        ],
        cwd=str(BACKEND),
    )
    raw = journal.get_step_output(run_id, "case_view", key)
    assert raw is not None
    parsed = json.loads(raw)
    step = journal.list_steps(run_id)[0]
    engine.dispose()
    stable = {"cases": parsed["cases"], "dropped_future": parsed["dropped_future"]}
    return (compute_merkle_root([receipt_leaf_hash(stable)]), step.attempt)


def test_resume_equivalence_and_determinism(tmp_path: pathlib.Path) -> None:
    root_clean_1, att1 = _run_cv_chain(tmp_path / "clean1.db", simulate_crash=False)
    root_clean_2, att2 = _run_cv_chain(tmp_path / "clean2.db", simulate_crash=False)
    root_resumed, att_r = _run_cv_chain(tmp_path / "crash.db", simulate_crash=True)
    assert att1 == 1 and att2 == 1
    assert att_r == 2
    assert root_clean_1 == root_clean_2
    assert root_resumed == root_clean_1
