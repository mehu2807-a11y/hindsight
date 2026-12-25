"""Tests for TASK 5: pilot-derived budgets, SharedRateLimiter, parallel==sequential, timings."""

from __future__ import annotations

import pathlib
import time
from typing import Any

from sqlalchemy import create_engine

from hindsight.eval.runner import run_evaluation
from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.llm.adapters import FakeAdapter
from hindsight.llm.gateway import ModelGateway, SharedRateLimiter
from hindsight.orchestrator.journal import StepJournal
from hindsight.orchestrator.workflows import EvalConfig, Workflow
from hindsight.settings import Settings


def _bundle(drug_a: str, drug_b: str) -> dict[str, Any]:
    return {
        "demo": [
            {"primaryid": 1, "caseid": 1, "fda_dt": "2018-01-10"},
            {"primaryid": 2, "caseid": 2, "fda_dt": "2018-01-15"},
            {"primaryid": 3, "caseid": 3, "fda_dt": "2018-01-20"},
        ],
        "drug": [
            {"primaryid": 1, "caseid": 1, "drugname": drug_a, "role_cod": "PS"},
            {"primaryid": 2, "caseid": 2, "drugname": drug_b, "role_cod": "PS"},
            {"primaryid": 3, "caseid": 3, "drugname": "OTHER", "role_cod": "PS"},
        ],
        "reac": [
            {"primaryid": 1, "caseid": 1, "pt": "Syncope"},
            {"primaryid": 2, "caseid": 2, "pt": "Rash"},
            {"primaryid": 3, "caseid": 3, "pt": "Nausea"},
        ],
    }


def _make_adapter() -> FakeAdapter:
    return FakeAdapter(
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
                "confidence": "medium",
                "reasons": [],
                "p_label_change_24m": 0.2,
                "cited_test_evidence_ids": [],
            },
        }
    )


def test_default_budgets_match_pilot_plus_50pct_headroom() -> None:
    s = Settings()
    assert s.budget_tokens == 28_000_000
    assert s.budget_cost_usd == 16.0


def test_shared_rate_limiter_paces_calls() -> None:
    # 1200 RPM -> 0.05s minimum interval between consecutive calls
    limiter = SharedRateLimiter(max_rpm=1200.0)
    t0 = time.monotonic()
    limiter.acquire()
    limiter.acquire()
    limiter.acquire()
    elapsed = time.monotonic() - t0
    assert elapsed >= 0.09


def test_parallel_replay_matches_sequential_output_and_records_timings(
    tmp_path: pathlib.Path,
) -> None:
    cohort = [
        {"ingredient": "DRUGB", "approval_date": "2018-01-01", "replay_dates": ["2018-06-30"]},
        {"ingredient": "DRUGA", "approval_date": "2018-01-01", "replay_dates": ["2018-06-30"]},
        {"ingredient": "DRUGC", "approval_date": "2018-01-01", "replay_dates": ["2018-06-30"]},
    ]
    bundle = _bundle("DRUGA", "DRUGB")

    def _run(name: str, workers: int) -> dict[str, Any]:
        sub = tmp_path / name
        sub.mkdir()
        gw = TimeLockGateway(str(sub / "gw.db"))
        engine = create_engine(f"sqlite:///{(sub / 'j.db').as_posix()}")
        journal = StepJournal(engine)
        limiter = SharedRateLimiter(max_rpm=6000.0)
        mg = ModelGateway(adapter=_make_adapter(), rate_limiter=limiter)
        wf = Workflow(gateway=gw, model_gateway=mg, journal=journal)
        res = run_evaluation(
            wf,
            EvalConfig(protocol_id="p_par", arm="B3", dev_or_test="dev", lag_days=0),
            cohort_drugs=cohort,
            faers_bundle=bundle,
            out_dir=sub / "out",
            replay_overrides={"candidate_rule": "all", "a_min": 1, "enable_stage_a_filters": False},
            return_replay_records=True,
            max_workers=workers,
        )
        gw.close()
        engine.dispose()
        return res

    seq = _run("seq", workers=1)
    par = _run("par", workers=3)

    def _norm(m: dict[str, Any]) -> list[tuple[Any, ...]]:
        out = []
        for rec in m["_replay_records"]:
            d_sig = [
                (d["drug"], d["event"], d["as_of"], d["decision"], d["confidence"], d["dossier_id"])
                for d in rec["dossiers"]
            ]
            out.append((rec["run_id"], rec["drug"], rec["as_of"], rec["status"], tuple(d_sig)))
        return out

    assert _norm(par) == _norm(seq)
    assert par["n_replays"] == 3
    assert par["n_dossiers"] == seq["n_dossiers"]
    assert par["arm_valid"] is True
    assert "judge" in par["timing_by_role_ms"]
    assert "case_view" in par["timing_by_role_ms"]
