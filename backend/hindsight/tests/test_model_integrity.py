"""Tests for Step 0: served modelVersion integrity, journal/bundle capture, and hash gates."""

from __future__ import annotations

import importlib.util
import pathlib
from typing import Any

import pytest
from sqlalchemy import create_engine

from hindsight.core.config import load_final_config, verify_config_hash
from hindsight.eval.bundle import export_evidence_bundle, verify_evidence_bundle
from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.llm.adapters import FakeAdapter, documented_cutoff_for_model
from hindsight.llm.gateway import ModelGateway, ModelMismatchError
from hindsight.orchestrator.journal import StepJournal
from hindsight.orchestrator.worker import StepResult, Worker

ROOT = pathlib.Path(__file__).resolve().parents[3]
FINAL_YAML = ROOT / "configs" / "final.yaml"
AMENDMENT_MD = ROOT / "PROTOCOL_AMENDMENT.md"


def _load_script(name: str, rel: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_gateway_fails_on_served_model_mismatch() -> None:
    ad = FakeAdapter(served_model="gemini-3.5-flash-lite")
    mg = ModelGateway(adapter=ad, enforce_model_match=True)
    with pytest.raises(ModelMismatchError, match="gemini-2.5-flash"):
        mg.call("hello", model_id="gemini-2.5-flash")
    assert mg.stats.errors == 1
    assert mg.history[-1].served_model == "gemini-3.5-flash-lite"


def test_served_model_recorded_in_journal_and_bundle_verified(tmp_path: pathlib.Path) -> None:
    eng = create_engine(
        f"sqlite:///{(tmp_path / 'j.db').as_posix()}", connect_args={"check_same_thread": False}
    )
    journal = StepJournal(eng)
    journal.create_run("r_mi", "2020-01-01", 1000, 1.0)
    worker = Worker(journal, "r_mi")
    worker.run_step(
        "judge:DRUGX:rash",
        "ih_1",
        lambda: StepResult(
            data={"decision": "MONITOR"},
            model_id="gemini-4-hydrogen",
            served_model="gemini-4-hydrogen",
            tokens=100,
            cost_usd=0.001,
        ),
    )
    steps = journal.list_steps("r_mi")
    assert steps[0].model_id == "gemini-4-hydrogen"
    assert steps[0].served_model == "gemini-4-hydrogen"
    eng.dispose()

    gw = TimeLockGateway(":memory:")
    dos = {
        "dossier_id": "d_mi",
        "run_id": "r_mi",
        "as_of": "2020-01-01",
        "evidence_ids": [],
    }
    good_zip = tmp_path / "good.zip"
    export_evidence_bundle(
        dos,
        gw,
        model_calls=[{"model_id": "gemini-4-hydrogen", "served_model": "gemini-4-hydrogen"}],
        out_path=good_zip,
    )
    assert verify_evidence_bundle(good_zip)["valid"] is True

    bad_zip = tmp_path / "bad.zip"
    export_evidence_bundle(
        dos,
        gw,
        model_calls=[{"model_id": "gemini-2.5-flash", "served_model": "gemini-3.5-flash-lite"}],
        out_path=bad_zip,
    )
    chk = verify_evidence_bundle(bad_zip)
    assert chk["valid"] is False
    assert any("served model mismatch" in e for e in chk["errors"])
    gw.close()


def test_make_ledger_and_tune_dev_refuse_config_hash_mismatch(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tampered = tmp_path / "bad.yaml"
    tampered.write_text(
        FINAL_YAML.read_text(encoding="utf-8").replace("a_min: 3", "a_min: 42"), encoding="utf-8"
    )
    ml = _load_script("ml_hash_test", "scripts/make_ledger.py")
    assert (
        ml.main(["--config", str(tampered), "--amendment", str(AMENDMENT_MD)]) == 1
    )
    assert "mismatch" in capsys.readouterr().out.lower()

    td = _load_script("td_hash_test", "scripts/tune_dev.py")
    assert (
        td.main(["--config", str(tampered), "--amendment", str(AMENDMENT_MD)]) == 1
    )
    assert "mismatch" in capsys.readouterr().out.lower()


def test_documented_cutoffs_and_final_yaml_matches_amendment() -> None:
    assert documented_cutoff_for_model("gemini-4-hydrogen") == "2026-03-31"
    assert documented_cutoff_for_model("gemini-3.5-flash-lite") == "2026-03-31"
    assert documented_cutoff_for_model("gemini-3.1-flash-lite") == "2025-01-31"
    cfg = load_final_config(FINAL_YAML)
    ok, msg = verify_config_hash(cfg.sha256, AMENDMENT_MD)
    assert ok and msg == ""
