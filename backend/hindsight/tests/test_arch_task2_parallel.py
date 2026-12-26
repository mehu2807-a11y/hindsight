"""Arch Task 2 tests: parallel replay SQLite guard, per-provider Retry-After, N=1 == N=4."""

from __future__ import annotations

import pathlib
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx
from sqlalchemy import create_engine

from hindsight.eval.runner import run_evaluation
from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.llm.cache import ResponseCache
from hindsight.llm.gateway import ModelGateway, SharedRateLimiter
from hindsight.orchestrator.journal import StepJournal
from hindsight.orchestrator.workflows import EvalConfig, Workflow
from hindsight.tests.test_characterization_replay import fixed_bundle, fixed_fake_adapter

ROOT = pathlib.Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import make_eval  # noqa: E402


def test_make_eval_refuses_parallel_replays_on_sqlite(
    tmp_path: pathlib.Path, capsys: Any
) -> None:
    rc = make_eval.main(
        [
            "--split",
            "dev",
            "--arms",
            "B1",
            "--parallel-replays",
            "4",
            "--journal-url",
            f"sqlite:///{(tmp_path / 'j.db').as_posix()}",
            "--out-dir",
            str(tmp_path / "out"),
        ]
    )
    out = capsys.readouterr().out
    assert rc == 1
    assert "refused on SQLite" in out


def test_shared_rate_limiter_honors_retry_after_and_cache_atomic_writes(
    tmp_path: pathlib.Path,
) -> None:
    lim = SharedRateLimiter(max_rpm=6000.0)
    lim.record_retry_after(0.15)
    t0 = time.monotonic()
    lim.acquire()
    assert time.monotonic() - t0 >= 0.12

    # Provider-keyed rate limiter reacts to 429 Retry-After headers
    class _429OnceAdapter:
        provider = "google"
        stated_training_cutoff = "2025-01-31"

        def complete(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
            req = httpx.Request("POST", "https://example.invalid")
            resp = httpx.Response(429, headers={"Retry-After": "1"}, request=req)
            raise httpx.HTTPStatusError("429", request=req, response=resp)

    g_lim = SharedRateLimiter(max_rpm=6000.0)
    mg = ModelGateway(
        adapter=_429OnceAdapter(),
        rate_limiters_by_provider={"google": g_lim},
    )
    mc = mg.call("hello", "gemini-3.1-flash-lite")
    assert mc.error is not None
    assert g_lim._next_allowed > time.monotonic() + 0.5

    # Concurrent atomic cache writes never corrupt JSON
    cache = ResponseCache(dir=tmp_path / "cache")

    def _write(i: int) -> None:
        cache.set("shared_key", {"v": i, "text": "x" * 200}, model_id="m")

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(_write, range(40)))
    loaded = cache.get("shared_key")
    assert isinstance(loaded, dict) and "v" in loaded


def test_parallel_n1_equals_n4_normalized(tmp_path: pathlib.Path) -> None:
    bundle = fixed_bundle()
    cohort = [
        {"ingredient": "CHARDRUG", "approval_date": "2018-01-01", "replay_dates": ["2018-06-30"]},
        {"ingredient": "DRUGB", "approval_date": "2018-01-01", "replay_dates": ["2018-06-30"]},
        {"ingredient": "DRUGC", "approval_date": "2018-01-01", "replay_dates": ["2018-06-30"]},
        {"ingredient": "DRUGD", "approval_date": "2018-01-01", "replay_dates": ["2018-06-30"]},
    ]

    def _run(tag: str, workers: int) -> list[tuple[Any, ...]]:
        sub = tmp_path / tag
        sub.mkdir()
        gw = TimeLockGateway(str(sub / "gw.db"))
        engine = create_engine(f"sqlite:///{(sub / 'j.db').as_posix()}")
        journal = StepJournal(engine)
        mg = ModelGateway(
            adapter=fixed_fake_adapter(),
            cache=ResponseCache(dir=sub / "cache"),
            rate_limiter=SharedRateLimiter(max_rpm=60000.0),
        )
        wf = Workflow(gateway=gw, model_gateway=mg, journal=journal)
        res = run_evaluation(
            wf,
            EvalConfig(protocol_id="p_n", arm="B3F", dev_or_test="dev", lag_days=0),
            cohort_drugs=cohort,
            faers_bundle=bundle,
            out_dir=sub / "out",
            replay_overrides={
                "candidate_rule": "all",
                "a_min": 1,
                "enable_stage_a_filters": False,
            },
            return_replay_records=True,
            max_workers=workers,
        )
        gw.close()
        engine.dispose()
        return [
            (
                r["drug"],
                r["as_of"],
                r["status"],
                tuple(
                    (
                        d["drug"],
                        d["event"],
                        d["decision"],
                        d.get("verdict_raw"),
                        d.get("verdict_enforced"),
                    )
                    for d in r["dossiers"]
                ),
            )
            for r in res["_replay_records"]
        ]

    assert _run("n1", 1) == _run("n4", 4)
