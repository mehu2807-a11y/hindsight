"""Task 9 tests: exact workload funnel sum invariant and work-saved exclusion."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from hindsight.api import app as api_app_mod
from hindsight.orchestrator.funnel import aggregate_funnels, compute_run_funnel
from hindsight.orchestrator.journal import StepJournal


def test_workload_funnel_exact_sum_and_exclusions(
    tmp_path: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "funnel.db"  # type: ignore[operator]
    journal = StepJournal(create_engine(f"sqlite:///{db_path}"))
    monkeypatch.setattr(api_app_mod, "get_journal", lambda: journal)

    dossiers = [
        {"decision": "ALREADY_LABELED"},
        {"decision": "DISMISS", "override_attempt": True},
        {
            "decision": "DISMISS",
            "judge": {"reasons": [{"reason": "Likely confounding by indication"}]},
        },
        {"decision": "MONITOR"},
        {"decision": "INVESTIGATE"},
        {"decision": "NEEDS_HUMAN"},
        {"decision": "SKEPTIC_FAILED"},
        {"decision": "JUDGE_FAILED"},
    ]
    journal.create_run(
        "run_fn_1",
        as_of="2018-06-30",
        budget_tokens=1000,
        budget_cost_usd=1.0,
        arm="B3F",
    )
    journal.finish_run(
        "run_fn_1",
        "completed",
        {
            "dossiers": dossiers,
            "stage_a_dismissed_by_reason": {"product_issue": 2, "indication": 1},
            "not_reviewed_budget_cap": 5,
            "alerts_found_total": 16,
        },
    )

    f1 = compute_run_funnel(journal.get_run("run_fn_1") or {})
    assert f1["alerts_found"] == 16
    assert f1["already_labeled"] == 1
    assert f1["dismissed"] == 5  # 2 dossiers + 3 Stage A
    assert f1["dismissed_by_reason"] == {
        "commitment_override": 1,
        "confounding_by_indication": 1,
        "stage_a:indication": 1,
        "stage_a:product_issue": 2,
    }
    assert f1["monitored"] == 1
    assert f1["sent_to_human"] == 2
    assert f1["failed"] == 2
    assert f1["not_reviewed_budget_cap"] == 5
    assert (
        f1["already_labeled"]
        + f1["dismissed"]
        + f1["monitored"]
        + f1["sent_to_human"]
        + f1["failed"]
        + f1["not_reviewed_budget_cap"]
        == f1["alerts_found"]
    )
    assert f1["invariant_ok"] is True
    # failed (2) and not_reviewed_budget_cap (5) are NEVER counted as work saved
    assert f1["work_saved_count"] == 1 + 5

    agg = aggregate_funnels([f1])
    assert agg["run_ids"] == ["run_fn_1"]
    assert agg["invariant_ok"] is True

    client = TestClient(api_app_mod.app)
    r_one = client.get("/runs/run_fn_1/funnel")
    assert r_one.status_code == 200
    assert r_one.json()["alerts_found"] == 16
    assert r_one.json()["run_id"] == "run_fn_1"

    r_all = client.get("/funnel")
    assert r_all.status_code == 200
    body = r_all.json()
    assert body["run_ids"] == ["run_fn_1"]
    assert body["work_saved_count"] == 6
    assert body["invariant_ok"] is True


def test_workflow_replay_records_funnel_invariant(tmp_path: pytest.TempPathFactory) -> None:
    from hindsight.gateway.time_lock import TimeLockGateway
    from hindsight.llm.gateway import ModelGateway
    from hindsight.orchestrator.workflows import ReplayConfig, Workflow
    from hindsight.tests.test_characterization_replay import fixed_bundle, fixed_fake_adapter

    sub = tmp_path / "wf_funnel"  # type: ignore[operator]
    sub.mkdir(parents=True, exist_ok=True)
    gw = TimeLockGateway(str(sub / "gw.db"))
    eng = create_engine(f"sqlite:///{(sub / 'j.db').as_posix()}")
    journal = StepJournal(eng)
    wf = Workflow(
        gateway=gw,
        model_gateway=ModelGateway(adapter=fixed_fake_adapter()),
        journal=journal,
    )
    res = wf.replay(
        ReplayConfig(
            run_id="run_wf_funnel",
            drug_set=["CHARDRUG"],
            T="2018-06-30",
            arm="B3",
            lag_days=0,
            candidate_rule="all",
            a_min=1,
            alert_budget_k=1,
            enable_stage_a_filters=False,
        ),
        faers_bundle=fixed_bundle(),
    )
    f = compute_run_funnel(journal.get_run(str(res["run_id"])) or {})
    assert f["invariant_ok"] is True
    assert f["not_reviewed_budget_cap"] >= 1
    assert (
        f["already_labeled"]
        + f["dismissed"]
        + f["monitored"]
        + f["sent_to_human"]
        + f["failed"]
        + f["not_reviewed_budget_cap"]
        == f["alerts_found"]
    )
    assert f["work_saved_count"] == f["already_labeled"] + f["dismissed"]
    gw.close()
    eng.dispose()
