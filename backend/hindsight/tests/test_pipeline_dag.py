"""Tests for YAML pipeline DAG configs, cycle validation, and zero-LLM B1 invariant."""

from __future__ import annotations

import pathlib

import pytest
from sqlalchemy import create_engine

from hindsight.eval.arms import ALL_ARMS
from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.llm.adapters import FakeAdapter
from hindsight.llm.gateway import ModelGateway
from hindsight.orchestrator.journal import StepJournal
from hindsight.orchestrator.workflows import ReplayConfig, Workflow
from hindsight.pipeline.dag import (
    DagNode,
    PipelineDAG,
    list_pipeline_dags,
    load_pipeline_dag,
)
from hindsight.pipeline.registry import list_steps
from hindsight.pipeline.steps import register_all_steps


def test_every_arm_has_valid_dag_yaml_and_registered_steps() -> None:
    register_all_steps()
    registered = {spec.name for spec in list_steps()}
    for arm in ALL_ARMS:
        dag = load_pipeline_dag(arm)
        ordered = dag.topological_order()
        assert ordered
        for node in ordered:
            assert node.name in registered, f"Arm {arm} references unregistered step {node.name!r}"

    dags = {d.arm: d for d in list_pipeline_dags()}
    assert dags["B0"].uses_llm() is False
    assert dags["B1"].uses_llm() is False
    assert dags["B3F"].has_node("falsify") is True
    assert dags["B3F"].node_params("falsify")["mode"] == "agent"
    assert dags["B3F_ALL"].node_params("falsify")["mode"] == "all"
    assert dags["B3F_RAND"].node_params("falsify")["mode"] == "rand"
    assert dags["B3FM"].has_node("lessons") is True
    assert dags["B3F_ABSTAIN"].node_params("judge")["enable_dual_judge"] is True


def test_dag_rejects_cycles_and_missing_deps() -> None:
    cyclic = PipelineDAG(
        arm="BAD",
        description="cycle",
        nodes=(
            DagNode("a", after=("b",)),
            DagNode("b", after=("a",)),
        ),
    )
    with pytest.raises(ValueError, match="cycle"):
        cyclic.topological_order()

    missing = PipelineDAG(
        arm="BAD2",
        description="missing",
        nodes=(DagNode("a", after=("nope",)),),
    )
    with pytest.raises(ValueError, match="unknown"):
        missing.topological_order()


def test_b1_arm_never_calls_model_gateway(tmp_path: pathlib.Path) -> None:
    adapter = FakeAdapter()
    mg = ModelGateway(adapter=adapter)
    j_uri = f"sqlite:///{(tmp_path / 'j.db').as_posix()}"
    wf = Workflow(
        gateway=TimeLockGateway(str(tmp_path / "g.db")),
        model_gateway=mg,
        journal=StepJournal(create_engine(j_uri)),
    )
    res = wf.replay(
        ReplayConfig(
            drug_set=["TESTDRUG"],
            T="2018-06-30",
            arm="B1",
            lag_days=0,
            a_min=1,
        ),
        faers_bundle={
            "demo": [
                {"primaryid": 1, "caseid": 1, "fda_dt": "2018-01-10"},
                {"primaryid": 2, "caseid": 2, "fda_dt": "2018-01-12"},
            ],
            "drug": [
                {"primaryid": 1, "caseid": 1, "drugname": "TESTDRUG", "role_cod": "PS"},
                {"primaryid": 2, "caseid": 2, "drugname": "OTHERDRUG", "role_cod": "PS"},
            ],
            "reac": [
                {"primaryid": 1, "caseid": 1, "pt": "Syncope"},
                {"primaryid": 2, "caseid": 2, "pt": "Nausea"},
            ],
        },
    )
    assert res["arm"] == "B1"
    assert len(adapter.calls) == 0
    assert mg.stats.total_calls == 0
