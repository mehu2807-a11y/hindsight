"""Tests for Innovation Step 5: NAMES_ONLY memorization check arm sends zero evidence."""

from __future__ import annotations

import pathlib
from typing import Any

from sqlalchemy import create_engine

from hindsight.eval.arms import ALL_ARMS, ARM_NAMES_ONLY
from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.llm.adapters import FakeAdapter
from hindsight.llm.gateway import ModelGateway
from hindsight.orchestrator.journal import StepJournal
from hindsight.orchestrator.workflows import ReplayConfig, Workflow


def test_names_only_arm_sends_zero_evidence_and_skips_other_agents(
    tmp_path: pathlib.Path,
) -> None:
    assert ARM_NAMES_ONLY in ALL_ARMS
    judge_prompts: list[str] = []
    called_roles: list[str] = []

    class _SpyAdapter(FakeAdapter):
        def __init__(self) -> None:
            super().__init__(
                outputs={
                    "triage": {"signals": []},
                    "No evidence is provided": {
                        "decision": "INVESTIGATE",
                        "confidence": "medium",
                        "reasons": [],
                        "p_label_change_24m": 0.65,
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
            called_roles.append(first_line)
            if "judge" in first_line:
                judge_prompts.append(prompt)
            return super().complete(
                prompt, model_id, parameters, schema=schema, timeout_s=timeout_s
            )

    gw = TimeLockGateway(str(tmp_path / "gw.db"))
    engine = create_engine(f"sqlite:///{(tmp_path / 'j.db').as_posix()}")
    journal = StepJournal(engine)
    wf = Workflow(gateway=gw, model_gateway=ModelGateway(adapter=_SpyAdapter()), journal=journal)
    res = wf.replay(
        ReplayConfig(
            drug_set=["PALBOCICLIB"],
            T="2018-06-30",
            arm="NAMES_ONLY",
            lag_days=0,
            candidate_rule="all",
            a_min=1,
            enable_stage_a_filters=False,
        ),
        faers_bundle={
            "demo": [
                {"primaryid": 1, "caseid": 1, "fda_dt": "2018-01-10"},
                {"primaryid": 2, "caseid": 2, "fda_dt": "2018-01-15"},
            ],
            "drug": [
                {"primaryid": 1, "caseid": 1, "drugname": "PALBOCICLIB", "role_cod": "PS"},
                {"primaryid": 2, "caseid": 2, "drugname": "OTHER", "role_cod": "PS"},
            ],
            "reac": [
                {"primaryid": 1, "caseid": 1, "pt": "Pneumonitis"},
                {"primaryid": 2, "caseid": 2, "pt": "Nausea"},
            ],
        },
    )
    assert len(res["dossiers"]) == 1
    assert res["dossiers"][0]["names_only"] is True
    assert res["dossiers"][0]["evidence_ids"] == []
    assert len(judge_prompts) == 1
    jp = judge_prompts[0]
    assert "Drug: PALBOCICLIB" in jp
    assert "Event: pneumonitis" in jp
    assert "No evidence is provided" in jp
    assert "Stats:" not in jp
    assert "Label:" not in jp
    assert "Lit:" not in jp
    assert "Mech:" not in jp
    assert not any(
        role in line for line in called_roles for role in ("skeptic", "advocate", "label", "mech")
    )
    gw.close()
    engine.dispose()
