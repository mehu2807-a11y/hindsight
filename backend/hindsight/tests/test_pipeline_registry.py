"""Unit tests for the pipeline step registry, StepContext, and journal metadata columns."""

from __future__ import annotations

import json
import pathlib

from pydantic import BaseModel
from sqlalchemy import create_engine

from hindsight.orchestrator.journal import StepJournal
from hindsight.pipeline import StepContext, get_step, list_steps, step
from hindsight.pipeline.registry import _REGISTRY


class _AddIn(BaseModel):
    x: int
    y: int


class _AddOut(BaseModel):
    total: int


def test_step_decorator_registers_typed_io() -> None:
    saved = dict(_REGISTRY)
    _REGISTRY.clear()
    try:

        @step("unit_add", version="2")
        def run_add(ctx: StepContext, inp: _AddIn) -> _AddOut:
            return _AddOut(total=inp.x + inp.y)

        spec = get_step("unit_add")
        assert spec.version == "2"
        assert spec.input_model is _AddIn
        assert spec.output_model is _AddOut
        assert len(list_steps()) == 1

        ctx = StepContext(run_id="r1", as_of="2019-06-30")
        out = spec.execute(ctx, json.dumps({"x": 7, "y": 5}))
        assert isinstance(out, _AddOut)
        assert out.total == 12
    finally:
        _REGISTRY.clear()
        _REGISTRY.update(saved)


def test_journal_persists_step_version_and_input_json(tmp_path: pathlib.Path) -> None:
    engine = create_engine(f"sqlite:///{(tmp_path / 'j.db').as_posix()}")
    journal = StepJournal(engine)
    journal.create_run("r1", "2019-06-30", 1000, 1.0)
    journal.enqueue_step(
        "r1",
        "unit_add",
        "hash1",
        step_version="2",
        input_json=json.dumps({"x": 3, "y": 4}),
    )
    claimed = journal.claim_next_pending(run_id="r1", lease_seconds=30.0)
    assert claimed is not None
    assert claimed.step_version == "2"
    assert json.loads(claimed.input_json) == {"x": 3, "y": 4}
    listed = journal.list_steps("r1")
    assert listed[0].step_version == "2"
    assert json.loads(listed[0].input_json) == {"x": 3, "y": 4}
    engine.dispose()
