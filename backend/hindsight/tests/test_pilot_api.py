"""Committed pilot results are served as-is, without unmeasured accuracy numbers."""

from __future__ import annotations

import csv
import dataclasses
import json
import pathlib
from typing import Any

from fastapi.testclient import TestClient

from hindsight.api import app as api_app
from hindsight.api import deps
from hindsight.api.pilot import load_pilot, pilot_signals_for_drug
from hindsight.settings import settings

RESULTS = pathlib.Path(__file__).resolve().parents[3] / "results"


def test_pilot_matches_committed_files_and_hides_accuracy() -> None:
    body = TestClient(api_app.app).get("/pilot").json()
    assert body["available"] is True
    assert "not an accuracy result" in body["note"]
    for arm in body["arms"]:
        path = RESULTS / "pilot_v2" / "hindsight_v1" / arm["arm"] / "items.csv"
        with path.open(encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        assert arm["signals"] == len(rows) == sum(arm["decisions"].values())
        shown = {(i["drug"], i["event"], i["as_of"]): i["decisions"] for i in body["items"]}
        assert all(
            shown[(r["drug"], r["event"], r["as_of"])][arm["arm"]] == r["decision"] for r in rows
        )
    dumped = json.dumps(body["arms"])
    for banned in ("sensitivity", "precision", "false_alarms", "lead_time"):
        assert banned not in dumped


def test_pilot_missing_results_is_empty_not_invented(tmp_path: pathlib.Path) -> None:
    out = load_pilot(tmp_path)
    assert out["available"] is False
    assert out["arms"] == [] and out["items"] == []
    assert pilot_signals_for_drug(tmp_path, "PANOBINOSTAT LACTATE") == {}


def test_timeline_labels_pilot_signals() -> None:
    signals = pilot_signals_for_drug(RESULTS, "panobinostat lactate")
    assert set(signals) == {"2016-03-31", "2016-06-30"}
    assert all(s["dossier_id"] is None for sigs in signals.values() for s in sigs)
    body = TestClient(api_app.app).get("/drugs/PANOBINOSTAT LACTATE/timeline").json()
    if body["signals_source"] == "pilot_v2":  # journal may be populated on a dev machine
        for point in body["flags"]:
            assert (point["top_ic025"] is None) == (not point["signals"])


def test_demo_snapshot_serves_real_run_without_touching_tracked_files(monkeypatch: Any) -> None:
    src = RESULTS.parent / "data" / "demo"
    before = {p.name: p.read_bytes() for p in src.glob("*.db")}
    monkeypatch.setattr(deps, "_JOURNAL", None)
    monkeypatch.setattr(deps, "_GATEWAY", None)
    monkeypatch.setattr(deps, "_DEMO_DIR", None)
    empty = dataclasses.replace(settings, database_url="sqlite:///:memory:", replay_mode=True)
    monkeypatch.setattr(deps, "settings", empty)
    client = TestClient(api_app.app)
    body = client.get("/dossiers").json()
    assert body["demo_snapshot"] is True
    assert body["pagination"]["total"] == 10
    dossier = body["dossiers"][0]
    assert client.get(f"/runs/{dossier['run_id']}/trace").json()["steps"]
    assert client.get(f"/evidence/{dossier['evidence_ids'][0]}").status_code == 200
    assert client.get(f"/dossiers/{dossier['dossier_id']}/bundle").status_code == 200
    timeline = client.get("/drugs/PANOBINOSTAT LACTATE/timeline").json()
    assert timeline["signals_source"] == "pilot_v2"  # demo run is never mixed into the pilot
    assert {p.name: p.read_bytes() for p in src.glob("*.db")} == before
