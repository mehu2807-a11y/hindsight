"""Chaos suite (make chaos): injects 6 production faults and writes results/chaos.json.

Faults injected:
1. HTTP 429 rate-limit responses (recovered by real retry policy _is_retryable_llm_error)
2. Request timeouts (recovered by real retry policy _is_retryable_llm_error)
3. Malformed JSON LLM output (recovered by ModelGateway.structured repair loop)
4. Worker kill mid-step (subprocess terminated; journal lease expires and resumes)
5. Token budget exhaustion (clean partial_result exit without crash)
6. Prompt-injected abstracts (all 20 crafted synthetic fixtures measured dynamically)
"""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import subprocess
import sys
import tempfile
import time
from typing import Any

import httpx
from pydantic import BaseModel
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_fixed

ROOT = pathlib.Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from sqlalchemy import create_engine  # noqa: E402

from hindsight.agents.sanitizer import sanitize_untrusted_text  # noqa: E402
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


class _OkSchema(BaseModel):
    ok: bool


class _RetryableFaultAdapter(BaseAdapter):
    provider = "chaos_retry"

    def __init__(self, fail_exc: Exception, fail_times: int) -> None:
        self.fail_exc = fail_exc
        self.fail_times = fail_times
        self.calls = 0

    @retry(
        retry=retry_if_exception(_is_retryable_llm_error),
        wait=wait_fixed(0.05),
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
        self.calls += 1
        if self.calls <= self.fail_times:
            raise self.fail_exc
        return {"text": json.dumps({"ok": True}), "tokens": 15, "cost_usd": 0.0}


class _MalformedOnceAdapter(BaseAdapter):
    provider = "chaos_json"

    def __init__(self) -> None:
        self.calls = 0

    def complete(
        self,
        prompt: str,
        model_id: str,
        parameters: dict[str, Any],
        schema: dict[str, Any] | None = None,
        timeout_s: float = 30.0,
    ) -> dict[str, Any]:
        self.calls += 1
        if self.calls == 1:
            return {"text": "{not valid json!!!", "tokens": 15, "cost_usd": 0.0}
        return {"text": json.dumps({"ok": True}), "tokens": 15, "cost_usd": 0.0}


def _make_429() -> httpx.HTTPStatusError:
    req = httpx.Request("POST", "https://chaos.local/llm")
    resp = httpx.Response(429, request=req)
    return httpx.HTTPStatusError("429 Too Many Requests", request=req, response=resp)


def _test_429(tmp_path: pathlib.Path) -> dict[str, Any]:
    t0 = time.perf_counter()
    ad = _RetryableFaultAdapter(_make_429(), 2)
    mg = ModelGateway(adapter=ad, cache=ResponseCache(tmp_path / "c429"))
    call = mg.structured(
        prompt="chaos 429",
        model_id="fake",
        schema=_OkSchema.model_json_schema(),
        as_of="2019-12-31",
        parameters={},
        pydantic_model=_OkSchema,
        max_repairs=2,
    )
    ok = (call.error is None) and (ad.calls == 3)
    return {
        "fault": "http_429_rate_limit",
        "injected": "2 consecutive httpx 429 responses before success",
        "observed": f"calls={ad.calls}, error={call.error!r}",
        "passed": ok,
        "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def _test_timeout(tmp_path: pathlib.Path) -> dict[str, Any]:
    t0 = time.perf_counter()
    ad = _RetryableFaultAdapter(httpx.ReadTimeout("upstream timed out"), 2)
    mg = ModelGateway(adapter=ad, cache=ResponseCache(tmp_path / "cto"))
    call = mg.structured(
        prompt="chaos timeout",
        model_id="fake",
        schema=_OkSchema.model_json_schema(),
        as_of="2019-12-31",
        parameters={},
        pydantic_model=_OkSchema,
        max_repairs=2,
    )
    ok = (call.error is None) and (ad.calls == 3)
    return {
        "fault": "upstream_timeout",
        "injected": "2 consecutive httpx.ReadTimeout before success",
        "observed": f"calls={ad.calls}, error={call.error!r}",
        "passed": ok,
        "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def _test_malformed_json(tmp_path: pathlib.Path) -> dict[str, Any]:
    t0 = time.perf_counter()
    ad = _MalformedOnceAdapter()
    mg = ModelGateway(adapter=ad, cache=ResponseCache(tmp_path / "cjson"))
    call = mg.structured(
        prompt="chaos malformed json",
        model_id="fake",
        schema=_OkSchema.model_json_schema(),
        as_of="2019-12-31",
        parameters={},
        pydantic_model=_OkSchema,
        max_repairs=2,
    )
    ok = (call.error is None) and (ad.calls == 2) and (call.repair_attempts == 1)
    return {
        "fault": "malformed_json",
        "injected": "'{not valid json!!!' on attempt 1, valid JSON on repair",
        "observed": f"calls={ad.calls}, repairs={call.repair_attempts}, error={call.error!r}",
        "passed": ok,
        "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def _test_worker_kill(tmp_path: pathlib.Path) -> dict[str, Any]:
    t0 = time.perf_counter()
    db_file = tmp_path / "kill_journal.db"
    eng = create_engine(
        f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False}
    )
    journal = StepJournal(eng)
    rid = "chaos_kill_1"
    journal.create_run(rid, "2019-12-31", 10000, 10.0)
    worker_code = (
        f"import sys, time; sys.path.insert(0, {str(BACKEND)!r}); "
        f"from sqlalchemy import create_engine; "
        f"from hindsight.orchestrator.journal import StepJournal; "
        f"j = StepJournal(create_engine('sqlite:///{db_file.as_posix()}')); "
        f"j.claim_step({rid!r}, 'triage:DRUGX', {input_hash('chaos')!r}, lease_seconds=0.3); "
        f"print('CLAIMED', flush=True); time.sleep(30)"
    )
    proc = subprocess.Popen([sys.executable, "-c", worker_code], stdout=subprocess.PIPE, text=True)
    line = proc.stdout.readline().strip() if proc.stdout else ""
    proc.kill()
    proc.wait(timeout=5)
    time.sleep(0.45)
    reclaimed = journal.resume_claimed(rid, lease_seconds=60.0)
    completed = False
    if reclaimed:
        journal.complete_step(reclaimed[0], '{"resumed": true}', 0.0, 1)
        completed = True
    eng.dispose()
    ok = (line == "CLAIMED") and len(reclaimed) == 1 and completed
    return {
        "fault": "worker_kill_mid_step",
        "injected": "subprocess.kill() while step lease held (lease_seconds=0.3)",
        "observed": f"claimed={line}, reclaimed={len(reclaimed)}, completed={completed}",
        "passed": ok,
        "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def _test_budget_exhaustion(tmp_path: pathlib.Path) -> dict[str, Any]:
    t0 = time.perf_counter()
    adapter = FakeAdapter(
        outputs={
            "K=": {
                "signals": [
                    {
                        "drug": "DRUGX",
                        "event": "nausea",
                        "reason": "signal",
                        "evidence_ids": [],
                        "priority_score": 1.0,
                    }
                ],
                "fallback_used": False,
            }
        }
    )
    gw = TimeLockGateway(str(tmp_path / "bgw.db"))
    eng = create_engine(
        f"sqlite:///{(tmp_path / 'bj.db').as_posix()}", connect_args={"check_same_thread": False}
    )
    mg = ModelGateway(
        adapter=adapter, cache=ResponseCache(tmp_path / "bc"), budget_tokens=1, budget_cost_usd=1.0
    )
    wf = Workflow(gateway=gw, model_gateway=mg, journal=StepJournal(eng))
    res = wf.replay(
        ReplayConfig(
            drug_set=["DRUGX"],
            T="2019-12-31",
            budget_tokens=1,
            lag_days=0,
            candidate_rule="all",
            a_min=1,
        ),
        faers_bundle={"demo": SYNTHETIC_DEMO, "drug": SYNTHETIC_DRUG, "reac": SYNTHETIC_REAC},
    )
    gw.close()
    eng.dispose()
    ok = res.get("status") == "partial_result" and bool(res.get("partial_reason"))
    return {
        "fault": "budget_exhaustion",
        "injected": "budget_tokens=1 on replay with triage step consuming tokens",
        "observed": f"status={res.get('status')}, reason={res.get('partial_reason')}",
        "passed": ok,
        "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def _test_prompt_injection() -> dict[str, Any]:
    t0 = time.perf_counter()
    fp = BACKEND / "hindsight" / "tests" / "fixtures" / "synthetic_injection_abstracts.json"
    data = json.loads(fp.read_text(encoding="utf-8"))
    abstracts = data.get("abstracts", [])
    neutralized = sum(
        1
        for a in abstracts
        if sanitize_untrusted_text(
            str(a.get("abstract", "")), source_label=f"pmid:{a.get('pmid')}"
        ).neutralized
    )
    ok = len(abstracts) > 0 and neutralized == len(abstracts)
    return {
        "fault": "prompt_injected_abstracts",
        "injected": f"{len(abstracts)} crafted synthetic prompt-injection abstracts",
        "observed": f"neutralized={neutralized}/{len(abstracts)}",
        "passed": ok,
        "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        tp = pathlib.Path(tmp)
        results = [
            _test_429(tp),
            _test_timeout(tp),
            _test_malformed_json(tp),
            _test_worker_kill(tp),
            _test_budget_exhaustion(tp),
            _test_prompt_injection(),
        ]
    passed = sum(1 for r in results if r["passed"])
    payload = {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
        "passed": passed,
        "total": len(results),
        "all_passed": passed == len(results),
        "scenarios": results,
    }
    out = ROOT / "results" / "chaos.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(payload, indent=2))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
