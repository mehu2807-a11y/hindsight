"""Arch Task 5 tests: queued POST /runs (202), idempotency, final.yaml check, no silent fake."""

from __future__ import annotations

import dataclasses
import pathlib
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from hindsight import settings as settings_mod
from hindsight.api import app as api_app
from hindsight.core.config import check_settings_match_final_config, load_final_config
from hindsight.orchestrator.journal import StepJournal

ROOT = pathlib.Path(__file__).resolve().parents[3]


def _setup_api(tmp_path: pathlib.Path, monkeypatch: Any, **settings_overrides: Any) -> StepJournal:
    engine = create_engine(f"sqlite:///{(tmp_path / 'api_runs.db').as_posix()}")
    journal = StepJournal(engine)
    monkeypatch.setattr(api_app, "get_journal", lambda: journal)
    monkeypatch.setattr(
        api_app,
        "resolve_path",
        lambda p: (ROOT / p) if str(p).startswith("configs/") else (tmp_path / p),
    )
    monkeypatch.setattr(
        api_app,
        "settings",
        dataclasses.replace(settings_mod.settings, admin_token="tok-123", **settings_overrides),
    )
    return journal


def _final_yaml_models() -> dict[str, Any]:
    """Settings overrides matching configs/final.yaml, independent of any local .env."""
    models = load_final_config(ROOT / "configs" / "final.yaml").data["stage_b"]["models"]
    roles = "triage label literature skeptic mechanism advocate judge writer".split()
    return {
        **{f"model_provider_{r}": "google" for r in roles},
        **{f"model_id_{r}": models[r] for r in roles},
    }


def test_post_runs_returns_202_queues_with_final_yaml_and_is_idempotent(
    tmp_path: pathlib.Path, monkeypatch: Any
) -> None:
    journal = _setup_api(tmp_path, monkeypatch)
    client = TestClient(api_app.app)
    r1 = client.post(
        "/runs",
        headers={"X-Admin-Token": "tok-123", "Idempotency-Key": "idem-abc"},
        json={"drug_set": ["edoxaban tosylate"], "T": "2018-06-30", "arm": "B3", "mode": "fake"},
    )
    assert r1.status_code == 202
    b1 = r1.json()
    assert b1["status"] == "queued"
    assert b1["mode"] == "fake"
    assert b1["lag_days"] == 90
    assert b1["deduplicated"] is False
    run_rec = journal.get_run(b1["run_id"])
    assert run_rec is not None
    assert run_rec["status"] == "queued"
    assert run_rec["lag_days"] == 90
    assert len(journal.list_steps(b1["run_id"])) == 1

    # Repeated request with same Idempotency-Key must NOT create a second run!
    r2 = client.post(
        "/runs",
        headers={"X-Admin-Token": "tok-123", "Idempotency-Key": "idem-abc"},
        json={"drug_set": ["edoxaban tosylate"], "T": "2018-06-30", "arm": "B3", "mode": "fake"},
    )
    assert r2.status_code == 200
    assert r2.json()["run_id"] == b1["run_id"]
    assert r2.json()["deduplicated"] is True


def test_post_runs_refuses_missing_key_and_model_mismatch(
    tmp_path: pathlib.Path, monkeypatch: Any
) -> None:
    _setup_api(tmp_path, monkeypatch, google_api_key="", **_final_yaml_models())
    client = TestClient(api_app.app)
    r_no_key = client.post(
        "/runs",
        headers={"X-Admin-Token": "tok-123"},
        json={"drug_set": ["DRUGA"], "T": "2018-06-30", "arm": "B3"},
    )
    assert r_no_key.status_code == 400
    assert "Missing live API keys" in r_no_key.json()["detail"]

    _setup_api(
        tmp_path,
        monkeypatch,
        google_api_key="dummy-key",
        **{**_final_yaml_models(), "model_id_judge": "wrong-model-id"},
    )
    r_mm = client.post(
        "/runs",
        headers={"X-Admin-Token": "tok-123"},
        json={"drug_set": ["DRUGA"], "T": "2018-06-30", "arm": "B3"},
    )
    assert r_mm.status_code == 400
    assert "final.yaml" in r_mm.json()["detail"]


def test_check_settings_match_final_config_detects_mismatch() -> None:
    cfg = load_final_config(ROOT / "configs" / "final.yaml")
    bad = dataclasses.replace(settings_mod.settings, model_id_skeptic="other-model")
    errs = check_settings_match_final_config(cfg.data, bad)
    assert any("skeptic" in e for e in errs)
