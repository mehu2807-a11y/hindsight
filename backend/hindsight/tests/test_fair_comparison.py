"""Tests for Innovation Step 3: frozen Skeptic, stripped objections, 5 seeds, drug bootstrap."""

from __future__ import annotations

import pathlib
from typing import Any

from sqlalchemy import create_engine

from hindsight.eval.fair_comparison import (
    DEFAULT_RANDOM_SEEDS,
    run_fair_comparison,
    strip_test_requests_from_objections,
    summarize_fair_comparison,
)
from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.llm.adapters import FakeAdapter
from hindsight.llm.gateway import ModelGateway
from hindsight.orchestrator.journal import StepJournal
from hindsight.orchestrator.workflows import Workflow


def test_strip_test_requests_from_objections() -> None:
    objs = [
        {
            "type": "confounding_by_indication",
            "severity": 3,
            "description": "indication",
            "evidence_ids": ["e1"],
            "test_request": {"test_name": "indication_matched_prr"},
            "commitment": {"field": "prr"},
        }
    ]
    cleaned = strip_test_requests_from_objections(objs)
    assert "test_request" not in cleaned[0]
    assert "commitment" not in cleaned[0]
    assert "test_request" in objs[0]  # original untouched


def test_fair_comparison_runs_5_seeds_reuses_frozen_skeptic_and_no_counter_tests(
    tmp_path: pathlib.Path,
) -> None:
    seen_advocate_prompts: list[str] = []
    seen_judge_prompts: list[str] = []

    class _SpyAdapter(FakeAdapter):
        def __init__(self) -> None:
            super().__init__(
                outputs={
                    "rebut": {
                        "rebuttals": [],
                        "overall_assessment": "ok",
                        "counter_tests": [],
                    },
                    "Return decision": {
                        "decision": "INVESTIGATE",
                        "confidence": "high",
                        "reasons": [],
                        "p_label_change_24m": 0.7,
                        "cited_test_evidence_ids": [],
                    },
                }
            )

        def complete(
            self,
            prompt: str,
            model_id: str,
            parameters: dict[str, Any],
            schema: dict[str, Any] | None = None,
            timeout_s: float = 30.0,
        ) -> dict[str, Any]:
            first_line = str(parameters.get("system", "")).splitlines()[0].lower()
            assert "skeptic" not in first_line, "Skeptic must NOT rerun during fair comparison!"
            if "advocate" in first_line:
                seen_advocate_prompts.append(prompt)
            elif "judge" in first_line:
                seen_judge_prompts.append(prompt)
            return super().complete(
                prompt, model_id, parameters, schema=schema, timeout_s=timeout_s
            )

    gw = TimeLockGateway(str(tmp_path / "gw.db"))
    engine = create_engine(f"sqlite:///{(tmp_path / 'j.db').as_posix()}")
    journal = StepJournal(engine)
    wf = Workflow(gateway=gw, model_gateway=ModelGateway(adapter=_SpyAdapter()), journal=journal)

    base_dossiers = [
        {
            "drug": "DRUGA",
            "event": "syncope",
            "as_of": "2018-06-30",
            "decision": "INVESTIGATE",
            "exclude_from_paired": False,
            "stats": {"evidence_id": "s1", "ic025": 1.2, "prr": 3.0, "counts": {"a": 5}},
            "features": {"evidence_id": "f1", "quarterly_counts": []},
            "label": {"status": "NOT_LABELED", "evidence_ids": []},
            "literature": {"evidence": []},
            "mechanism": {"plausibility": "possible", "evidence_ids": []},
            "skeptic": {
                "objections": [
                    {
                        "type": "confounding_by_indication",
                        "severity": 3,
                        "description": "check indication",
                        "evidence_ids": ["s1"],
                        "test_request": {
                            "test_name": "indication_matched_prr",
                            "params": {"indication": "myeloma"},
                        },
                    }
                ],
                "test_request": [
                    {"test_name": "indication_matched_prr", "params": {"indication": "myeloma"}},
                    {"test_name": "duplicate_robust", "params": {}},
                ],
            },
            "commitments": [{"custom": True}],
        }
    ]
    bundle = {
        "demo": [{"primaryid": i, "caseid": i, "fda_dt": "2018-01-10"} for i in range(1, 21)],
        "drug": [
            {
                "primaryid": i,
                "caseid": i,
                "drugname": "DRUGA" if i <= 10 else "OTHER",
                "role_cod": "PS",
            }
            for i in range(1, 21)
        ],
        "reac": [
            {"primaryid": i, "caseid": i, "pt": "Syncope" if i <= 5 else "Nausea"}
            for i in range(1, 21)
        ],
        "indi": [{"primaryid": i, "caseid": i, "indi_pt": "Myeloma"} for i in range(1, 21)],
    }

    cmp_res = run_fair_comparison(wf, base_dossiers, faers_bundle=bundle)
    assert cmp_res["seeds"] == list(DEFAULT_RANDOM_SEEDS)
    assert len(DEFAULT_RANDOM_SEEDS) == 5
    assert cmp_res["AGENT"][0]["k_i"] == 2
    assert len(cmp_res["ALL"][0]["test_names"]) == 7
    assert all(
        len(cmp_res["RANDOM_by_seed"][s][0]["test_names"]) == 2
        for s in DEFAULT_RANDOM_SEEDS
    )
    # test_request stripped from prompts AND counter_tests disabled!
    assert seen_advocate_prompts
    assert all("test_request" not in p for p in seen_advocate_prompts)
    assert all("counter_tests" not in p for p in seen_advocate_prompts)
    assert all("test_request" not in p for p in seen_judge_prompts)
    # Agent's own params & commitments reported separately
    own = cmp_res["agent_own_params_and_commitments"][0]
    assert own["agent_params"][0]["params"] == {"indication": "myeloma"}
    assert own["agent_commitments"] == [{"custom": True}]

    # Without reference set -> accuracy/paired diffs MUST be null!
    summ_no_ref = summarize_fair_comparison(cmp_res, positives=None)
    assert summ_no_ref["has_reference_set"] is False
    assert summ_no_ref["agent_minus_random_sensitivity"] is None
    assert summ_no_ref["agent_minus_random_false_alarms"] is None
    assert summ_no_ref["false_alarms_removed"] is None
    assert summ_no_ref["true_signals_lost"] is None

    # With reference set -> computes drug-level paired diffs averaging random seeds per drug first!
    summ_ref = summarize_fair_comparison(
        cmp_res,
        positives=[{"drug": "DRUGA", "pt_set": ["syncope"], "label_date": "2019-06-01"}],
    )
    assert summ_ref["has_reference_set"] is True
    assert summ_ref["agent_minus_random_sensitivity"] is not None
    assert summ_ref["agent_minus_random_false_alarms"] is not None
    gw.close()
    engine.dispose()
