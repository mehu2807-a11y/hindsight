"""Tests for TASK 1: retry with jitter + Retry-After, FAILED steps re-run on restart, role rates."""

from __future__ import annotations

import datetime as dt
import email.utils
import pathlib
from typing import Any

import httpx
import pytest
from sqlalchemy import create_engine

from hindsight.eval.metrics import evaluate_arm_results
from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.llm.adapters import (
    FakeAdapter,
    GoogleAdapter,
    call_with_retry,
    parse_retry_after_seconds,
)
from hindsight.llm.gateway import ModelGateway, ModelMismatchError
from hindsight.orchestrator.journal import StepJournal
from hindsight.orchestrator.workflows import ReplayConfig, Workflow


def _http_error(status_code: int, headers: dict[str, str] | None = None) -> httpx.HTTPStatusError:
    req = httpx.Request("POST", "https://example.invalid/generate")
    resp = httpx.Response(status_code, headers=headers or {}, request=req)
    return httpx.HTTPStatusError(
        f"Client error '{status_code}'", request=req, response=resp
    )


def _bundle() -> dict[str, Any]:
    return {
        "demo": [
            {"primaryid": 1, "caseid": 1, "fda_dt": "2018-01-10"},
            {"primaryid": 2, "caseid": 2, "fda_dt": "2018-01-15"},
        ],
        "drug": [
            {"primaryid": 1, "caseid": 1, "drugname": "TESTDRUG", "role_cod": "PS"},
            {"primaryid": 2, "caseid": 2, "drugname": "OTHERDRUG", "role_cod": "PS"},
        ],
        "reac": [
            {"primaryid": 1, "caseid": 1, "pt": "Syncope"},
            {"primaryid": 2, "caseid": 2, "pt": "Nausea"},
        ],
    }


def test_parse_retry_after_numeric_http_date_and_clamp() -> None:
    assert parse_retry_after_seconds({"Retry-After": "12"}, max_wait=65.0) == 12.0
    assert parse_retry_after_seconds({"retry-after": "999"}, max_wait=65.0) == 65.0
    assert parse_retry_after_seconds({"retry-after": "not-a-date"}) is None
    assert parse_retry_after_seconds({}) is None

    future = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=15)
    parsed = parse_retry_after_seconds({"Retry-After": email.utils.format_datetime(future)})
    assert parsed is not None
    assert 10.0 <= parsed <= 20.0


def test_call_with_retry_retries_429_5xx_timeout_with_retry_after_and_jitter() -> None:
    sleeps: list[float] = []
    errors: list[Exception] = [
        _http_error(429, headers={"Retry-After": "7"}),
        _http_error(503),
        httpx.ReadTimeout("timed out"),
    ]
    calls = 0

    def _fn() -> str:
        nonlocal calls
        calls += 1
        if errors:
            raise errors.pop(0)
        return "ok"

    res = call_with_retry(
        _fn,
        max_attempts=5,
        multiplier=2.0,
        min_wait=1.0,
        max_wait=65.0,
        sleep_fn=sleeps.append,
        rng_fn=lambda: 0.5,
    )
    assert res == "ok"
    assert calls == 4
    # First sleep honors Retry-After=7 (+ 0.5*0.5 jitter = 7.25)
    assert sleeps[0] == pytest.approx(7.25)
    # Subsequent sleeps follow exponential backoff with equal jitter (0.5 + 0.5*0.5 = 0.75)
    assert sleeps[1] == pytest.approx(4.0 * 0.75)
    assert sleeps[2] == pytest.approx(8.0 * 0.75)


def test_call_with_retry_jitter_varies_and_non_retryable_fails_fast() -> None:
    low_sleeps: list[float] = []
    high_sleeps: list[float] = []
    for bag, rval in ((low_sleeps, 0.0), (high_sleeps, 1.0)):
        seq: list[Exception] = [_http_error(429)]

        def _fn(s: list[Exception] = seq) -> str:
            if s:
                raise s.pop(0)
            return "ok"

        def _rng(v: float = rval) -> float:
            return v

        got = call_with_retry(_fn, max_attempts=3, sleep_fn=bag.append, rng_fn=_rng)
        assert got == "ok"
    assert high_sleeps[0] > low_sleeps[0]

    calls_400 = 0

    def _bad_req() -> str:
        nonlocal calls_400
        calls_400 += 1
        raise _http_error(400)

    with pytest.raises(httpx.HTTPStatusError):
        call_with_retry(_bad_req, max_attempts=4, sleep_fn=lambda _x: None)
    assert calls_400 == 1

    calls_mm = 0

    def _mismatch() -> str:
        nonlocal calls_mm
        calls_mm += 1
        raise ModelMismatchError("wrong served model")

    with pytest.raises(ModelMismatchError):
        call_with_retry(_mismatch, max_attempts=4, sleep_fn=lambda _x: None)
    assert calls_mm == 1


def test_google_adapter_retries_429_respecting_retry_after(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    attempts = 0
    adapter = GoogleAdapter(api_key="test-key", max_attempts=3, sleep_fn=sleeps.append)

    class _FakeResp:
        def __init__(
            self,
            status_code: int,
            body: dict[str, Any],
            headers: dict[str, str] | None = None,
        ):
            self.status_code = status_code
            self._body = body
            self.headers = headers or {}
            self.request = httpx.Request("POST", "https://generativelanguage.googleapis.com/x")

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise httpx.HTTPStatusError(
                    f"HTTP {self.status_code}", request=self.request, response=self  # type: ignore[arg-type]
                )

        def json(self) -> dict[str, Any]:
            return self._body

    class _FakeClient:
        is_closed = False

        def post(self, *args: Any, **kwargs: Any) -> _FakeResp:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                return _FakeResp(429, {}, headers={"Retry-After": "9"})
            return _FakeResp(
                200,
                {
                    "modelVersion": "gemini-3.1-flash-lite",
                    "candidates": [{"content": {"parts": [{"text": "hello"}]}}],
                    "usageMetadata": {
                        "promptTokenCount": 5,
                        "candidatesTokenCount": 2,
                        "totalTokenCount": 7,
                    },
                },
            )

    monkeypatch.setattr(adapter, "_get_client", lambda _t: _FakeClient())
    out = adapter.complete("hi", "gemini-3.1-flash-lite", {"max_tokens": 16})
    assert out["text"] == "hello"
    assert attempts == 2
    assert len(sleeps) == 1
    assert 9.0 <= sleeps[0] <= 9.5


class _FailJudgeOnceWith429Adapter(FakeAdapter):
    def __init__(self) -> None:
        super().__init__(
            outputs={
                "triage": {"signals": []},
                "mechanism": {
                    "plausibility": "possible",
                    "rationale": "ok",
                    "quote": "",
                    "evidence_ids": [],
                },
                "List typed objections": {"objections": [], "test_request": []},
                "Optional counter_tests": {
                    "rebuttals": [],
                    "overall_assessment": "ok",
                    "counter_tests": [],
                },
                "Return decision": {
                    "decision": "INVESTIGATE",
                    "confidence": "medium",
                    "reasons": [],
                    "p_label_change_24m": 0.4,
                    "cited_test_evidence_ids": [],
                },
            }
        )
        self.fail_judge = True

    def complete(
        self,
        prompt: str,
        model_id: str,
        parameters: dict[str, Any],
        schema: dict[str, Any] | None = None,
        timeout_s: float = 30.0,
    ) -> dict[str, Any]:
        if self.fail_judge and "return decision" in prompt.lower():
            raise _http_error(429)
        return super().complete(prompt, model_id, parameters, schema=schema, timeout_s=timeout_s)


def test_judge_429_marks_step_failed_and_succeeds_on_restart(tmp_path: pathlib.Path) -> None:
    j_uri = f"sqlite:///{(tmp_path / 'journal.db').as_posix()}"
    engine = create_engine(j_uri)
    journal = StepJournal(engine)
    gw = TimeLockGateway(str(tmp_path / "gw.db"))
    adapter = _FailJudgeOnceWith429Adapter()

    # Run 1: Judge fails with 429 -> journal step is FAILED (not completed), dossier is JUDGE_FAILED
    wf1 = Workflow(gateway=gw, model_gateway=ModelGateway(adapter=adapter), journal=journal)
    cfg = ReplayConfig(
        run_id="run_retry_judge",
        drug_set=["TESTDRUG"],
        T="2018-06-30",
        arm="B3",
        lag_days=0,
        candidate_rule="all",
        a_min=1,
        enable_stage_a_filters=False,
    )
    res1 = wf1.replay(cfg, faers_bundle=_bundle())
    assert res1["dossiers"][0]["decision"] == "JUDGE_FAILED"
    assert res1["judge_failed_count"] == 1
    assert res1["role_failures"].get("judge") == 1
    judge_steps_1 = [
        s for s in journal.list_steps("run_retry_judge") if s.step_name.startswith("judge:")
    ]
    assert len(judge_steps_1) == 1
    assert judge_steps_1[0].status == "failed"
    assert judge_steps_1[0].attempt == 1
    assert "429" in (judge_steps_1[0].error or "")

    # Confirm arm_valid is False because judge failure rate > 0.02
    m1 = evaluate_arm_results("B3", [{**res1, "drug": "TESTDRUG", "wall_clock_s": 0.1}], [])
    assert m1["arm_valid"] is False
    assert m1["role_failure_rates"]["judge"] == 1.0

    # Run 2 (restart on same journal): 429 cleared -> FAILED step re-runs and succeeds!
    adapter.fail_judge = False
    wf2 = Workflow(gateway=gw, model_gateway=ModelGateway(adapter=adapter), journal=journal)
    res2 = wf2.replay(cfg, faers_bundle=_bundle())
    assert res2["judge_failed_count"] == 0
    assert res2["dossiers"][0]["decision"] != "JUDGE_FAILED"
    assert res2["role_failures"] == {}
    judge_steps_2 = [
        s for s in journal.list_steps("run_retry_judge") if s.step_name.startswith("judge:")
    ]
    assert len(judge_steps_2) == 1
    assert judge_steps_2[0].status == "completed"
    assert judge_steps_2[0].attempt == 2
    assert judge_steps_2[0].error is None

    m2 = evaluate_arm_results("B3", [{**res2, "drug": "TESTDRUG", "wall_clock_s": 0.1}], [])
    assert m2["arm_valid"] is True
    assert m2["role_failure_rates"]["judge"] == 0.0
    gw.close()
    engine.dispose()


@pytest.mark.parametrize(
    "role", ["triage", "label", "literature", "skeptic", "mechanism", "advocate"]
)
def test_any_role_failure_rate_above_two_percent_invalidates_arm(role: str) -> None:
    replays = [
        {
            "drug": "DRUGA",
            "as_of": "2019-06-30",
            "wall_clock_s": 0.1,
            "model_stats": {"total_cost_usd": 0.0, "total_calls": 10},
            "role_attempts": {role: 10, "judge": 10},
            "role_failures": {role: 1, "judge": 0},
            "dossiers": [
                {"drug": "DRUGA", "event": "syncope", "decision": "MONITOR"},
            ],
        }
    ]
    m = evaluate_arm_results("B3", replays, [])
    assert m["role_failure_rates"][role] == 0.1
    assert m["arm_valid"] is False
    assert f"{role}_failure_rate_0.1000_exceeds_0.02" in str(m["invalid_reason"])


class _FailRoleAdapter(FakeAdapter):
    def __init__(self, target_substr: str) -> None:
        super().__init__(
            outputs={
                "triage": {"signals": []},
                "mechanism": {
                    "plausibility": "possible",
                    "rationale": "ok",
                    "quote": "",
                    "evidence_ids": [],
                },
                "List typed objections": {"objections": [], "test_request": []},
                "Optional counter_tests": {
                    "rebuttals": [],
                    "overall_assessment": "ok",
                    "counter_tests": [],
                },
                "Return decision": {
                    "decision": "MONITOR",
                    "confidence": "low",
                    "reasons": [],
                    "p_label_change_24m": 0.1,
                    "cited_test_evidence_ids": [],
                },
            }
        )
        self._target = target_substr.lower()
        self.should_fail = True

    def complete(
        self,
        prompt: str,
        model_id: str,
        parameters: dict[str, Any],
        schema: dict[str, Any] | None = None,
        timeout_s: float = 30.0,
    ) -> dict[str, Any]:
        sys_low = str(parameters.get("system", "")).lower()
        if self.should_fail and (self._target in sys_low or self._target in prompt.lower()):
            raise _http_error(502)
        return super().complete(prompt, model_id, parameters, schema=schema, timeout_s=timeout_s)


def test_non_judge_role_failure_marks_step_failed_and_reruns(tmp_path: pathlib.Path) -> None:
    j_uri = f"sqlite:///{(tmp_path / 'j_sk.db').as_posix()}"
    engine = create_engine(j_uri)
    journal = StepJournal(engine)
    gw = TimeLockGateway(str(tmp_path / "gw_sk.db"))
    adapter = _FailRoleAdapter("skeptic")
    cfg = ReplayConfig(
        run_id="run_sk_retry",
        drug_set=["TESTDRUG"],
        T="2018-06-30",
        arm="B3",
        lag_days=0,
        candidate_rule="all",
        a_min=1,
        enable_stage_a_filters=False,
    )
    wf1 = Workflow(gateway=gw, model_gateway=ModelGateway(adapter=adapter), journal=journal)
    res1 = wf1.replay(cfg, faers_bundle=_bundle())
    assert res1["role_failures"].get("skeptic") == 1
    sk_1 = [s for s in journal.list_steps("run_sk_retry") if s.step_name.startswith("skeptic:")]
    assert sk_1[0].status == "failed"

    adapter.should_fail = False
    wf2 = Workflow(gateway=gw, model_gateway=ModelGateway(adapter=adapter), journal=journal)
    res2 = wf2.replay(cfg, faers_bundle=_bundle())
    assert res2["role_failures"] == {}
    sk_2 = [s for s in journal.list_steps("run_sk_retry") if s.step_name.startswith("skeptic:")]
    assert sk_2[0].status == "completed"
    assert sk_2[0].attempt == 2
    gw.close()
    engine.dispose()
