"""Tests verifying configs/final.yaml wiring, ReplayConfig defaults, and test-split hash gate."""

from __future__ import annotations

import importlib.util
import json
import pathlib
from dataclasses import fields
from typing import Any

import pytest

from hindsight.core.config import (
    load_final_config,
    parse_protocol_amendment_sha256,
    verify_config_hash,
)
from hindsight.orchestrator.workflows import EvalConfig, ReplayConfig

ROOT = pathlib.Path(__file__).resolve().parents[3]
FINAL_YAML = ROOT / "configs" / "final.yaml"
AMENDMENT_MD = ROOT / "PROTOCOL_AMENDMENT.md"


def _load_script_module(name: str, rel_path: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, ROOT / rel_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_replay_config_defaults_match_final_yaml() -> None:
    cfg = load_final_config(FINAL_YAML)
    expected = cfg.replay_kwargs()
    defaults = {
        f.name: f.default for f in fields(ReplayConfig) if f.name in expected
    }
    assert defaults == expected
    assert EvalConfig(protocol_id="hindsight_v1", arm="B3").lag_days == expected["lag_days"]
    assert (
        EvalConfig(protocol_id="hindsight_v1", arm="B3").alert_budget_k
        == expected["alert_budget_k"]
    )


def test_protocol_amendment_hash_matches_final_yaml() -> None:
    cfg = load_final_config(FINAL_YAML)
    amend_sha = parse_protocol_amendment_sha256(AMENDMENT_MD)
    assert amend_sha == cfg.sha256
    ok, msg = verify_config_hash(cfg.sha256, AMENDMENT_MD)
    assert ok and msg == ""


def test_make_eval_refuses_test_split_on_hash_mismatch(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    make_eval = _load_script_module("make_eval_test_mod", "scripts/make_eval.py")
    tampered = tmp_path / "tampered.yaml"
    tampered.write_text(
        FINAL_YAML.read_text(encoding="utf-8").replace("a_min: 3", "a_min: 99"),
        encoding="utf-8",
    )
    monkeypatch.setenv("PROTOCOL_FROZEN_COMMIT", "deadbeef")
    rc = make_eval.main(
        [
            "--split",
            "test",
            "--config",
            str(tampered),
            "--amendment",
            str(AMENDMENT_MD),
            "--replay-mode",
            "--out-dir",
            str(tmp_path / "out"),
        ]
    )
    out = capsys.readouterr().out
    assert rc == 1
    assert "SHA-256 mismatch" in out


def test_make_eval_writes_config_sha256_to_manifest(tmp_path: pathlib.Path) -> None:
    make_eval = _load_script_module("make_eval_manifest_mod", "scripts/make_eval.py")
    cfg = load_final_config(FINAL_YAML)
    out_dir = tmp_path / "results_out"
    rc = make_eval.main(
        [
            "--split",
            "dev",
            "--config",
            str(FINAL_YAML),
            "--replay-mode",
            "--skip-live-apis",
            "--arms",
            "B0",
            "--max-drugs",
            "1",
            "--max-dates",
            "1",
            "--out-dir",
            str(out_dir),
        ]
    )
    assert rc == 0
    manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["config_sha256"] == cfg.sha256
    assert manifest["lag_days"] == cfg.data["lag_days"]
    assert manifest["alert_budget_k"] == cfg.data["alert_budget_k"]
