"""make demo-kill: start a durable run, SIGKILL a worker mid-step, and verify resume without dupes.
"""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from sqlalchemy import create_engine  # noqa: E402

from hindsight.core.ids import input_hash  # noqa: E402
from hindsight.llm.adapters import FakeAdapter  # noqa: E402
from hindsight.llm.cache import ResponseCache  # noqa: E402
from hindsight.llm.gateway import ModelGateway  # noqa: E402
from hindsight.orchestrator.journal import StepJournal  # noqa: E402


def run_demo_kill(work_dir: pathlib.Path | None = None) -> dict[str, object]:
    with tempfile.TemporaryDirectory() as tmp:
        base = work_dir or pathlib.Path(tmp)
        db_url = f"sqlite:///{(base / 'demo_kill.db').as_posix()}"
        cache = ResponseCache(dir=base / "llm_cache")
        adapter = FakeAdapter(outputs={"triage": {"signals": [], "fallback_used": False}})
        mg = ModelGateway(adapter=adapter, cache=cache)

        # Populate step 1 LLM response in cache before worker 1 gets killed on step 2
        c1 = mg.call("triage DRUGX", model_id="fake", as_of="2019-12-31")
        assert c1.cache_hit is False

        engine = create_engine(db_url)
        journal = StepJournal(engine)
        run_id = "demo_kill_run"
        journal.create_run(run_id, "2019-12-31", 100000, 10.0)
        h1 = input_hash(run_id, "step1")
        h2 = input_hash(run_id, "step2")

        # Complete step 1
        sid1 = journal.claim_step(run_id, "triage", h1, lease_seconds=60.0)
        assert sid1 is not None
        journal.complete_step(sid1, json.dumps({"done": True}), 0.0, 5, model_id="fake", tokens=50)

        # Simulate Worker 1 claiming step 2 with short lease and dying via subprocess kill
        sid2 = journal.claim_step(run_id, "judge", h2, lease_seconds=0.15)
        assert sid2 is not None
        proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
        )
        time.sleep(0.05)
        proc.kill()
        proc.wait(timeout=5)
        print(f"Worker 1 (pid={proc.pid}) killed mid-step on step_id={sid2}.")

        # Wait past lease expiry (0.15s) and launch Worker 2 CLI to reclaim and complete step 2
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

        # Verify step 2 completed and cached LLM call produces 0 duplicate upstream calls
        st1 = journal.step_status(run_id, "triage", h1)
        st2 = journal.step_status(run_id, "judge", h2)
        c1_replay = mg.call("triage DRUGX", model_id="fake", as_of="2019-12-31")
        assert st1 == "completed"
        assert st2 == "completed"
        assert c1_replay.cache_hit is True
        assert mg.stats.total_calls == 1
        steps = journal.list_steps(run_id)
        judge_step = next(s for s in steps if s.step_name == "judge")
        assert judge_step.attempt >= 2

        summary = {
            "run_id": run_id,
            "killed_pid": proc.pid,
            "step1_status": st1,
            "step2_status": st2,
            "step2_attempts": judge_step.attempt,
            "upstream_llm_calls": mg.stats.total_calls,
            "cache_hits": mg.stats.cache_hits,
        }
        engine.dispose()
        print(json.dumps(summary, indent=2))
        return summary


def main() -> int:
    run_demo_kill()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
