"""Arch Task 3 tests: no silent FakeAdapter in worker, fail missing details/keys, resume."""

from __future__ import annotations

import dataclasses
import pathlib
from typing import Any

from sqlalchemy import create_engine

from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.llm.adapters import FakeAdapter
from hindsight.llm.gateway import ModelGateway
from hindsight.orchestrator import worker as worker_mod
from hindsight.orchestrator.journal import StepJournal
from hindsight.orchestrator.workflows import ReplayConfig, Workflow
from hindsight.settings import settings
from hindsight.tests.test_characterization_replay import fixed_bundle, fixed_fake_adapter


def test_worker_fails_missing_run_details(tmp_path: pathlib.Path) -> None:
    engine = create_engine(f"sqlite:///{(tmp_path / 'j.db').as_posix()}")
    journal = StepJournal(engine)
    journal.enqueue_step("missing_run", "case_view", "ih1", input_json="{}")
    rec = journal.claim_next_pending("missing_run")
    assert rec is not None
    ok = worker_mod.execute_journal_step(journal, rec, replay_mode=False)
    assert ok is False
    failed = journal.list_steps("missing_run")[0]
    assert failed.status == "failed"
    assert "missing_run_details" in (failed.error or "")

    # Run present with empty as_of -> fails clearly with no 2019-12-31 default
    journal.create_run("blank_meta", "", 1000, 1.0, arm="")
    journal.enqueue_step("blank_meta", "case_view", "ih2", input_json="{}")
    rec2 = journal.claim_next_pending("blank_meta")
    assert rec2 is not None
    ok2 = worker_mod.execute_journal_step(journal, rec2, replay_mode=False)
    assert ok2 is False
    assert "missing_run_details" in (journal.list_steps("blank_meta")[0].error or "")
    engine.dispose()


def test_worker_fails_missing_api_key_for_live_run(
    tmp_path: pathlib.Path, monkeypatch: Any
) -> None:
    monkeypatch.setattr(
        worker_mod,
        "settings",
        dataclasses.replace(settings, google_api_key=""),
    )
    engine = create_engine(f"sqlite:///{(tmp_path / 'j2.db').as_posix()}")
    journal = StepJournal(engine)
    journal.create_run(
        "live_no_key",
        "2018-06-30",
        10000,
        1.0,
        arm="B3",
        lag_days=90,
        config_sha256="abc123",
        role_models={"judge": {"provider": "google", "model_id": "gemini-3.1-flash-lite"}},
        mode="live",
    )
    journal.enqueue_step("live_no_key", "case_view", "ih_live", input_json="{}")
    rec = journal.claim_next_pending("live_no_key")
    assert rec is not None
    ok = worker_mod.execute_journal_step(journal, rec, replay_mode=False)
    assert ok is False
    st = journal.list_steps("live_no_key")[0]
    assert st.status == "failed"
    assert "missing_api_key:google" in (st.error or "")
    engine.dispose()


def test_killed_run_resumes_without_second_model_call_on_completed_steps(
    tmp_path: pathlib.Path,
) -> None:
    gw = TimeLockGateway(str(tmp_path / "gw.db"))
    engine = create_engine(f"sqlite:///{(tmp_path / 'j3.db').as_posix()}")
    journal = StepJournal(engine)
    base = fixed_fake_adapter()

    class _FailJudgeOnce(FakeAdapter):
        fail_judge = True

        def __init__(self) -> None:
            super().__init__(outputs=base.outputs)

        def complete(
            self,
            prompt: str,
            model_id: str,
            parameters: dict[str, Any],
            schema: dict[str, Any] | None = None,
            timeout_s: float = 30.0,
        ) -> dict[str, Any]:
            if self.fail_judge and "return decision" in prompt.lower():
                raise RuntimeError("simulated crash")
            return super().complete(
                prompt, model_id, parameters, schema=schema, timeout_s=timeout_s
            )

    proxy = _FailJudgeOnce()
    adapter = proxy
    cfg = ReplayConfig(
        run_id="r_resume_no_dup",
        drug_set=["CHARDRUG"],
        T="2018-06-30",
        arm="B3",
        lag_days=0,
        candidate_rule="all",
        a_min=1,
        enable_stage_a_filters=False,
        config_sha256="cfg_sha_test",
    )
    wf1 = Workflow(gateway=gw, model_gateway=ModelGateway(adapter=proxy), journal=journal)
    wf1.replay(cfg, faers_bundle=fixed_bundle())
    run_rec = journal.get_run("r_resume_no_dup")
    assert run_rec is not None
    assert run_rec["lag_days"] == 0
    assert run_rec["config_sha256"] == "cfg_sha_test"
    assert "judge" in run_rec["role_models"]

    calls_before_resume = len(adapter.calls)
    skeptic_calls_before = sum(
        1 for c in adapter.calls if "objections" in c["prompt"].lower()
    )
    proxy.fail_judge = False
    wf2 = Workflow(gateway=gw, model_gateway=ModelGateway(adapter=proxy), journal=journal)
    res2 = wf2.replay(cfg, faers_bundle=fixed_bundle())
    assert res2["judge_failed_count"] == 0
    skeptic_calls_after = sum(
        1 for c in adapter.calls if "objections" in c["prompt"].lower()
    )
    assert skeptic_calls_after == skeptic_calls_before
    # Only the failed judge step(s) made new calls on resume!
    assert len(adapter.calls) > calls_before_resume
    assert len(adapter.calls) - calls_before_resume == 2
    gw.close()
    engine.dispose()
