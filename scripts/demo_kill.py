"""make demo-kill: kill a worker mid-step and prove byte-for-byte Merkle resume equivalence.

Supports:
  --backend postgres   Real 2-worker docker compose + `docker kill` proof (requires Docker/PG).
  --backend sqlite     Local multi-process subprocess kill-and-resume proof (no Docker required).
"""

from __future__ import annotations

import argparse
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from sqlalchemy import create_engine  # noqa: E402

from hindsight.llm.adapters import FakeAdapter  # noqa: E402
from hindsight.llm.cache import ResponseCache  # noqa: E402
from hindsight.llm.gateway import ModelGateway  # noqa: E402
from hindsight.orchestrator.journal import StepJournal  # noqa: E402
from hindsight.provenance.merkle import compute_merkle_root, receipt_leaf_hash  # noqa: E402
from hindsight.provenance.receipts import step_content_key  # noqa: E402

SAMPLE_CASE_PAYLOAD: dict[str, Any] = {
    "as_of": "2019-12-31",
    "lag_days": 0,
    "demo_rows": [
        {"primaryid": 10, "caseid": 1, "caseversion": 1, "fda_dt": "2019-06-01"},
        {"primaryid": 11, "caseid": 1, "caseversion": 2, "fda_dt": "2019-09-01"},
        {"primaryid": 99, "caseid": 2, "caseversion": 1, "fda_dt": "2020-02-01"},
    ],
    "deleted_caseids": [],
}


_FAKE_ROLE_MODELS: dict[str, dict[str, str]] = {
    "judge": {"provider": "fake", "model_id": "fake-deterministic"}
}


def _baseline_merkle_root(db_url: str, run_id: str, case_key: str, case_json: str) -> str:
    engine = create_engine(db_url)
    journal = StepJournal(engine)
    journal.create_run(
        run_id,
        "2019-12-31",
        100000,
        10.0,
        arm="B3",
        lag_days=0,
        config_sha256="demo_kill",
        role_models=_FAKE_ROLE_MODELS,
        mode="fake",
    )
    journal.enqueue_step(run_id, "case_view", case_key, step_version="1", input_json=case_json)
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
    out_raw = journal.get_step_output(run_id, "case_view", case_key)
    engine.dispose()
    assert out_raw is not None
    payload = json.loads(out_raw)
    stable = {"cases": payload["cases"], "dropped_future": payload["dropped_future"]}
    return compute_merkle_root([receipt_leaf_hash(stable)])


def run_demo_kill(
    work_dir: pathlib.Path | None = None,
    *,
    backend: str = "sqlite",
    database_url: str = "",
) -> dict[str, Any]:
    if backend == "postgres":
        return _run_postgres_docker_kill(database_url=database_url)
    if backend == "postgres-direct":
        return _run_postgres_direct_kill(database_url=database_url)

    with tempfile.TemporaryDirectory() as tmp:
        base = work_dir or pathlib.Path(tmp)
        db_url = database_url or f"sqlite:///{(base / 'demo_kill.db').as_posix()}"
        base_db_url = f"sqlite:///{(base / 'baseline.db').as_posix()}"
        cache = ResponseCache(dir=base / "llm_cache")
        adapter = FakeAdapter(outputs={"triage": {"signals": [], "fallback_used": False}})
        mg = ModelGateway(adapter=adapter, cache=cache)

        c1 = mg.call("triage DRUGX", model_id="fake-deterministic", as_of="2019-12-31")
        assert c1.cache_hit is False

        case_json = json.dumps(SAMPLE_CASE_PAYLOAD, sort_keys=True)
        case_key = step_content_key(
            step_name="case_view",
            step_version="1",
            inp=SAMPLE_CASE_PAYLOAD,
            config_sha256="demo_kill",
        )
        baseline_root = _baseline_merkle_root(base_db_url, "demo_baseline", case_key, case_json)

        engine = create_engine(db_url)
        journal = StepJournal(engine)
        run_id = "demo_kill_run"
        journal.create_run(
            run_id,
            "2019-12-31",
            100000,
            10.0,
            arm="B3",
            lag_days=0,
            config_sha256="demo_kill",
            role_models=_FAKE_ROLE_MODELS,
            mode="fake",
        )
        triage_key = step_content_key(
            step_name="triage",
            step_version="1",
            inp={"drug": "DRUGX"},
            config_sha256="demo_kill",
        )

        # Complete step 1
        sid1 = journal.claim_step(run_id, "triage", triage_key, lease_seconds=60.0)
        assert sid1 is not None
        journal.complete_step(sid1, json.dumps({"done": True}), 0.0, 5, model_id="fake", tokens=50)

        # Simulate Worker 1 claiming real registered case_view with short lease and dying
        sid2 = journal.claim_step(
            run_id,
            "case_view",
            case_key,
            lease_seconds=0.15,
            step_version="1",
            input_json=case_json,
        )
        assert sid2 is not None
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        time.sleep(0.05)
        proc.kill()
        proc.wait(timeout=5)
        print(f"Worker 1 (pid={proc.pid}) killed mid-step on step_id={sid2}.")

        # Wait past lease expiry and run Worker 2 CLI subprocess
        time.sleep(0.25)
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

        st1 = journal.step_status(run_id, "triage", triage_key)
        st2 = journal.step_status(run_id, "case_view", case_key)
        out2_raw = journal.get_step_output(run_id, "case_view", case_key)
        assert out2_raw is not None
        out2 = json.loads(out2_raw)
        assert "resumed_by_worker" not in out2
        stable2 = {"cases": out2["cases"], "dropped_future": out2["dropped_future"]}
        resumed_root = compute_merkle_root([receipt_leaf_hash(stable2)])
        assert resumed_root == baseline_root, f"{resumed_root} != {baseline_root}"

        c1_replay = mg.call("triage DRUGX", model_id="fake-deterministic", as_of="2019-12-31")
        assert st1 == "completed"
        assert st2 == "completed"
        assert c1_replay.cache_hit is True
        assert mg.stats.total_calls == 1
        cv_step = next(s for s in journal.list_steps(run_id) if s.step_name == "case_view")
        assert cv_step.attempt >= 2

        summary = {
            "backend": "sqlite_subprocess_fallback",
            "run_id": run_id,
            "killed_pid": proc.pid,
            "step1_status": st1,
            "step2_status": st2,
            "step2_attempts": cv_step.attempt,
            "step2_cases_returned": len(out2["cases"]),
            "step2_dropped_future": out2["dropped_future"],
            "baseline_merkle_root": baseline_root,
            "resumed_merkle_root": resumed_root,
            "merkle_equal": resumed_root == baseline_root,
            "upstream_llm_calls": mg.stats.total_calls,
            "cache_hits": mg.stats.cache_hits,
        }
        engine.dispose()
        print(json.dumps(summary, indent=2))
        return summary


def _run_postgres_docker_kill(*, database_url: str = "") -> dict[str, Any]:
    """Real 2-worker Postgres docker compose kill-and-resume proof."""
    if not shutil.which("docker"):
        raise RuntimeError(
            "docker binary not found on host; run on a Docker/Postgres host or use "
            "--backend sqlite for local subprocess verification."
        )
    pg_url = database_url or "postgresql+psycopg://hindsight:hindsight@127.0.0.1:5432/hindsight"
    compose = ROOT / "docker-compose.yml"
    subprocess.check_call(
        [
            "docker",
            "compose",
            "-f",
            str(compose),
            "up",
            "-d",
            "--scale",
            "worker=2",
            "postgres",
            "worker",
        ]
    )
    ids = (
        subprocess.check_output(
            ["docker", "compose", "-f", str(compose), "ps", "-q", "worker"]
        )
        .decode("utf-8")
        .splitlines()
    )
    if len(ids) < 2:
        raise RuntimeError(f"Expected 2 worker containers, found {len(ids)}")

    case_json = json.dumps(SAMPLE_CASE_PAYLOAD, sort_keys=True)
    case_key = step_content_key(
        step_name="case_view",
        step_version="1",
        inp=SAMPLE_CASE_PAYLOAD,
        config_sha256="pg_demo_kill",
    )
    with tempfile.TemporaryDirectory() as td:
        base_root = _baseline_merkle_root(
            f"sqlite:///{(pathlib.Path(td) / 'base.db').as_posix()}",
            "pg_baseline",
            case_key,
            case_json,
        )

    engine = create_engine(pg_url)
    journal = StepJournal(engine)
    run_id = f"pg_kill_{int(time.time())}"
    journal.create_run(
        run_id,
        "2019-12-31",
        100000,
        10.0,
        arm="B3",
        lag_days=0,
        config_sha256="pg_demo_kill",
        role_models=_FAKE_ROLE_MODELS,
        mode="fake",
    )
    sid = journal.claim_step(
        run_id, "case_view", case_key, lease_seconds=2.0, step_version="1", input_json=case_json
    )
    assert sid is not None
    victim = ids[0]
    subprocess.check_call(["docker", "kill", victim])
    # Surviving worker container reclaims after 2s lease expiry
    deadline = time.time() + 30.0
    out_raw: str | None = None
    while time.time() < deadline:
        out_raw = journal.get_step_output(run_id, "case_view", case_key)
        if out_raw is not None:
            break
        time.sleep(0.5)
    assert out_raw is not None, "Surviving Postgres worker did not finish expired step in 30s"
    out = json.loads(out_raw)
    stable = {"cases": out["cases"], "dropped_future": out["dropped_future"]}
    resumed_root = compute_merkle_root([receipt_leaf_hash(stable)])
    assert resumed_root == base_root
    engine.dispose()
    summary = {
        "backend": "postgres_docker_kill",
        "killed_container": victim,
        "run_id": run_id,
        "baseline_merkle_root": base_root,
        "resumed_merkle_root": resumed_root,
        "merkle_equal": True,
    }
    print(json.dumps(summary, indent=2))
    return summary


def _run_postgres_direct_kill(*, database_url: str = "") -> dict[str, Any]:
    """Real 2-process kill-and-resume proof against live PostgreSQL FOR UPDATE SKIP LOCKED."""
    pg_url = database_url or "postgresql+psycopg://hindsight:hindsight@127.0.0.1:5432/hindsight"
    case_json = json.dumps(SAMPLE_CASE_PAYLOAD, sort_keys=True)
    case_key = step_content_key(
        step_name="case_view",
        step_version="1",
        inp=SAMPLE_CASE_PAYLOAD,
        config_sha256="pg_direct_demo_kill",
    )
    triage_key = step_content_key(
        step_name="triage",
        step_version="1",
        inp={"drug": "DRUGX"},
        config_sha256="pg_direct_demo_kill",
    )
    with tempfile.TemporaryDirectory() as td:
        base = pathlib.Path(td)
        cache = ResponseCache(dir=base / "llm_cache")
        mg = ModelGateway(
            adapter=FakeAdapter(outputs={"triage": {"signals": [], "fallback_used": False}}),
            cache=cache,
        )
        c1 = mg.call("triage DRUGX", model_id="fake-deterministic", as_of="2019-12-31")
        assert c1.cache_hit is False

        baseline_root = _baseline_merkle_root(
            pg_url, f"pg_base_{int(time.time() * 1000)}", case_key, case_json
        )
        engine = create_engine(pg_url)
        journal = StepJournal(engine)
        run_id = f"pg_kill_{int(time.time() * 1000)}"
        journal.create_run(
            run_id,
            "2019-12-31",
            100000,
            10.0,
            arm="B3",
            lag_days=0,
            config_sha256="pg_direct_demo_kill",
            role_models=_FAKE_ROLE_MODELS,
            mode="fake",
        )

        sid1 = journal.claim_step(run_id, "triage", triage_key, lease_seconds=60.0)
        assert sid1 is not None
        journal.complete_step(sid1, json.dumps({"done": True}), 0.0, 5, model_id="fake", tokens=50)

        # Worker 1 claims case_view on Postgres with short lease, then gets OS-killed mid-step
        sid2 = journal.claim_step(
            run_id,
            "case_view",
            case_key,
            lease_seconds=0.3,
            step_version="1",
            input_json=case_json,
        )
        assert sid2 is not None
        victim = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        time.sleep(0.05)
        victim.kill()
        victim.wait(timeout=5)
        time.sleep(0.45)

        # Spawn 2 concurrent real OS worker processes against Postgres (SKIP LOCKED contention)
        cmd = [
            sys.executable,
            "-m",
            "hindsight.orchestrator.worker",
            "--run-id",
            run_id,
            "--database-url",
            pg_url,
            "--lease-seconds",
            "60",
            "--once",
        ]
        w1 = subprocess.Popen(cmd, cwd=str(BACKEND))
        w2 = subprocess.Popen(cmd, cwd=str(BACKEND))
        assert w1.wait(timeout=30) == 0
        assert w2.wait(timeout=30) == 0

        out_raw = journal.get_step_output(run_id, "case_view", case_key)
        assert out_raw is not None
        out = json.loads(out_raw)
        assert "resumed_by_worker" not in out
        stable = {"cases": out["cases"], "dropped_future": out["dropped_future"]}
        resumed_root = compute_merkle_root([receipt_leaf_hash(stable)])
        assert resumed_root == baseline_root

        c1_replay = mg.call("triage DRUGX", model_id="fake-deterministic", as_of="2019-12-31")
        assert c1_replay.cache_hit is True
        assert mg.stats.total_calls == 1
        cv_step = next(s for s in journal.list_steps(run_id) if s.step_name == "case_view")
        assert cv_step.attempt >= 2
        engine.dispose()

        summary = {
            "backend": "postgres_15_skip_locked_2workers",
            "run_id": run_id,
            "killed_pid": victim.pid,
            "step2_attempts": cv_step.attempt,
            "step2_cases_returned": len(out["cases"]),
            "step2_dropped_future": out["dropped_future"],
            "baseline_merkle_root": baseline_root,
            "resumed_merkle_root": resumed_root,
            "merkle_equal": resumed_root == baseline_root,
            "upstream_llm_calls": mg.stats.total_calls,
            "cache_hits": mg.stats.cache_hits,
        }
        print(json.dumps(summary, indent=2))
        return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Hindsight durable worker kill-and-resume demo")
    parser.add_argument(
        "--backend",
        choices=["sqlite", "postgres", "postgres-direct"],
        default="sqlite",
        help="sqlite needs no services; the postgres modes need a reachable database",
    )
    parser.add_argument("--database-url", default="")
    args = parser.parse_args(argv)
    run_demo_kill(backend=args.backend, database_url=args.database_url)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
