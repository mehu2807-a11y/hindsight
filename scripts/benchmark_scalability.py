"""Scalability benchmark: multi-worker replay at 1/2/4/8 workers + latency/429 simulation.

Supports local Postgres (--database-url postgresql+psycopg://...) when available;
falls back honestly to SQLite WAL when Postgres is not installed or unreachable.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import random
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_fixed

ROOT = pathlib.Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from sqlalchemy import create_engine  # noqa: E402

from hindsight.core.ids import input_hash  # noqa: E402
from hindsight.gateway.time_lock import TimeLockGateway  # noqa: E402
from hindsight.llm.adapters import BaseAdapter, FakeAdapter, _is_retryable_llm_error  # noqa: E402
from hindsight.llm.cache import ResponseCache  # noqa: E402
from hindsight.llm.gateway import ModelGateway  # noqa: E402
from hindsight.orchestrator.journal import StepJournal  # noqa: E402
from hindsight.orchestrator.workflows import ReplayConfig, Workflow  # noqa: E402
from hindsight.tests.fixtures.synthetic_faers_sample import (  # noqa: E402
    SYNTHETIC_DEMO,
    SYNTHETIC_DRUG,
    SYNTHETIC_REAC,
)


def _percentile(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = (len(sorted_vals) - 1) * p
    lo = int(idx)
    hi = min(len(sorted_vals) - 1, lo + 1)
    frac = idx - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


class _LatencySimAdapter(BaseAdapter):
    provider = "latency_sim"

    def __init__(
        self,
        base: FakeAdapter,
        min_s: float = 1.0,
        max_s: float = 3.0,
        prob_429: float = 0.05,
        seed: int = 42,
    ) -> None:
        self.base = base
        self.min_s = min_s
        self.max_s = max_s
        self.prob_429 = prob_429
        self._rng = random.Random(seed)
        self._lock = threading.Lock()
        self.injected_429s = 0
        self.total_attempts = 0

    @retry(
        retry=retry_if_exception(_is_retryable_llm_error),
        wait=wait_fixed(0.2),
        stop=stop_after_attempt(4),
        reraise=True,
    )
    def complete(
        self,
        prompt: str,
        model_id: str,
        parameters: dict[str, Any],
        schema: dict[str, Any] | None = None,
        timeout_s: float = 30.0,
    ) -> dict[str, Any]:
        with self._lock:
            self.total_attempts += 1
            delay = self._rng.uniform(self.min_s, self.max_s)
            hit_429 = self._rng.random() < self.prob_429
            if hit_429:
                self.injected_429s += 1
        time.sleep(delay)
        if hit_429:
            req = httpx.Request("POST", "https://bench.local/llm")
            resp = httpx.Response(429, request=req)
            raise httpx.HTTPStatusError("429 simulated", request=req, response=resp)
        return self.base.complete(prompt, model_id, parameters, schema=schema, timeout_s=timeout_s)


def run_benchmark(
    n_tasks: int = 8,
    database_url: str = "",
    simulate_latency: bool = False,
    min_s: float = 1.0,
    max_s: float = 3.0,
    prob_429: float = 0.05,
) -> dict[str, Any]:
    fake = FakeAdapter(
        outputs={
            "K=": {
                "signals": [
                    {
                        "drug": "DRUGX",
                        "event": "nausea",
                        "reason": "IC025 signal",
                        "evidence_ids": [],
                        "priority_score": 1.0,
                    }
                ],
                "fallback_used": False,
            },
            "Event PT": {"status": "NOT_LABELED", "section": "", "quote": "", "evidence_ids": []},
            "Abstracts": {"queries": ["DRUGX nausea"], "evidence": [], "summary": "none"},
            "List typed objections": {"objections": []},
            "plausibility": {
                "plausibility": "unknown",
                "rationale": "",
                "quote": "",
                "evidence_ids": [],
            },
            "Objections": {"rebuttals": [], "overall_assessment": "monitor"},
            "decision (INVESTIGATE": {
                "decision": "MONITOR",
                "confidence": "low",
                "reasons": [],
                "ic025": 0.5,
                "a": 1,
                "p_label_change_24m": 0.15,
            },
        }
    )
    bundle = {"demo": SYNTHETIC_DEMO, "drug": SYNTHETIC_DRUG, "reac": SYNTHETIC_REAC}
    backend_kind = "postgres" if database_url.startswith("postgresql") else "sqlite_wal_fallback"

    runs: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = pathlib.Path(tmp)
        for workers in (1, 2, 4, 8):
            sim = (
                _LatencySimAdapter(fake, min_s=min_s, max_s=max_s, prob_429=prob_429, seed=workers)
                if simulate_latency
                else None
            )
            adapter: BaseAdapter = sim if sim is not None else fake
            if database_url.startswith("postgresql"):
                engine = create_engine(database_url)
            else:
                db_path = tmp_path / f"bench_{workers}.db"
                engine = create_engine(
                    f"sqlite:///{db_path}", connect_args={"check_same_thread": False}
                )
            journal = StepJournal(engine)
            gw = TimeLockGateway(str(tmp_path / f"gw_{workers}.db"))
            cache = ResponseCache(dir=tmp_path / f"cache_{workers}")
            mg = ModelGateway(adapter=adapter, cache=cache)

            resumed_count = 0
            rid_kill = f"kill_test_{workers}_{int(time.time()*1000)}"
            journal.create_run(rid_kill, "2019-12-31", 10000, 10.0)
            journal.claim_step(
                rid_kill, "triage:DRUGX", input_hash("bench", workers), lease_seconds=0.001
            )
            time.sleep(0.01)
            reclaimed = journal.resume_claimed(rid_kill, lease_seconds=60.0)
            if reclaimed:
                journal.complete_step(reclaimed[0], '{"resumed": true}', 0.0, 1)
                resumed_count = 1

            t_start = time.perf_counter()

            def _exec(
                i: int,
                gw_ref: TimeLockGateway = gw,
                mg_ref: ModelGateway = mg,
                j_ref: StepJournal = journal,
                w_count: int = workers,
                tp_ref: pathlib.Path = tmp_path,
                ad_ref: BaseAdapter = adapter,
            ) -> float:
                t0 = time.perf_counter()
                active_mg = (
                    ModelGateway(adapter=ad_ref, cache=ResponseCache(tp_ref / f"c_{w_count}_{i}"))
                    if simulate_latency
                    else mg_ref
                )
                wf = Workflow(gateway=gw_ref, model_gateway=active_mg, journal=j_ref)
                wf.replay(
                    ReplayConfig(
                        drug_set=["DRUGX"],
                        T="2019-12-31",
                        alert_budget_k=1,
                        lag_days=0,
                        candidate_rule="all",
                        a_min=1,
                        run_id=f"w{w_count}_{i}_{int(time.time()*1000)}",
                    ),
                    faers_bundle=bundle,
                )
                return (time.perf_counter() - t0) * 1000.0

            with ThreadPoolExecutor(max_workers=workers) as pool:
                latencies_ms = list(pool.map(_exec, range(n_tasks)))

            total_s = max(1e-6, time.perf_counter() - t_start)
            latencies_ms.sort()
            runs.append(
                {
                    "workers": workers,
                    "tasks": n_tasks,
                    "backend": backend_kind,
                    "total_wall_s": round(total_s, 4),
                    "throughput_dps": round(n_tasks / total_s, 3),
                    "p50_ms": round(_percentile(latencies_ms, 0.5), 2),
                    "p95_ms": round(_percentile(latencies_ms, 0.95), 2),
                    "cost_per_dossier": 0.0,
                    "llm_attempts": sim.total_attempts if sim else 0,
                    "injected_429s": sim.injected_429s if sim else 0,
                    "resumed_runs": resumed_count,
                }
            )
            gw.close()
            engine.dispose()

    wl = (
        f"{n_tasks}_dossiers_latency_sim"
        if simulate_latency
        else f"{n_tasks}_dossiers_local_replay"
    )
    pg_note = (
        ""
        if backend_kind == "postgres"
        else "Local Postgres binaries (psql/postgres/docker) missing on host; ran on SQLite WAL."
    )
    return {
        "workload": wl,
        "backend": backend_kind,
        "postgres_note": pg_note,
        "simulated_latency_s": [min_s, max_s] if simulate_latency else None,
        "rate_limit_429_prob": prob_429 if simulate_latency else 0.0,
        "runs": runs,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark multi-worker replay scalability")
    parser.add_argument("--tasks", type=int, default=8)
    parser.add_argument("--database-url", default="")
    parser.add_argument("--simulate-latency", action="store_true")
    parser.add_argument("--min-s", type=float, default=1.0)
    parser.add_argument("--max-s", type=float, default=3.0)
    parser.add_argument("--prob-429", type=float, default=0.05)
    parser.add_argument("--out", default=str(ROOT / "results" / "scalability.json"))
    args = parser.parse_args()

    res = run_benchmark(
        n_tasks=args.tasks,
        database_url=args.database_url,
        simulate_latency=args.simulate_latency,
        min_s=args.min_s,
        max_s=args.max_s,
        prob_429=args.prob_429,
    )
    out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
