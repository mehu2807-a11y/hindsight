"""Tests for TASK 1: no silent fake runs, served_model integrity, and claims_check guard."""

from __future__ import annotations

import dataclasses
import json
import pathlib
import sys

import pytest

from hindsight.llm.adapters import FakeAdapter

ROOT = pathlib.Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import claims_check, make_eval  # noqa: E402


def test_fake_adapter_always_reports_fake_deterministic_by_default() -> None:
    ad = FakeAdapter(outputs={"ping": {"ok": True}})
    r1 = ad.complete("ping", model_id="gemini-4-hydrogen", parameters={})
    r2 = ad.complete("unmatched", model_id="gemini-4-hydrogen", parameters={})
    assert r1["served_model"] == "fake-deterministic"
    assert r2["served_model"] == "fake-deterministic"

    explicit = FakeAdapter(served_model="gemini-3.5-flash-lite")
    r3 = explicit.complete("x", model_id="gemini-3.5-flash-lite", parameters={})
    assert r3["served_model"] == "gemini-3.5-flash-lite"


def test_make_eval_refuses_silent_fake_without_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    empty = dataclasses.replace(
        make_eval.settings,
        google_api_key="",
        anthropic_api_key="",
        openai_api_key="",
        replay_mode=False,
    )
    monkeypatch.setattr(make_eval, "settings", empty)
    rc = make_eval.main(["--split", "dev", "--arms", "B3"])
    assert rc == 1


def test_claims_check_rejects_fake_deterministic_in_manifest(tmp_path: pathlib.Path) -> None:
    mpath = tmp_path / "manifest.json"
    mpath.write_text(
        json.dumps({"status": "complete", "served_models": ["fake-deterministic"]}),
        encoding="utf-8",
    )
    errs = claims_check.check_claims(manifest_path=mpath, docs=[])
    assert any("fake-deterministic" in e for e in errs)
