"""Integration test: 10-step replay workflow, evaluation arms, bundle verify, ledger, and API."""

from __future__ import annotations

import pathlib

from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from hindsight.api.app import app
from hindsight.eval.bundle import export_evidence_bundle, verify_evidence_bundle
from hindsight.eval.ground_truth import GroundTruthReader
from hindsight.eval.metrics import evaluate_arm_results, generate_evidence_md, paired_bootstrap_diff
from hindsight.eval.reference import Positive
from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.ledger.sealed import verify_predictions, write_predictions
from hindsight.llm.adapters import FakeAdapter
from hindsight.llm.cache import ResponseCache
from hindsight.llm.gateway import ModelGateway
from hindsight.orchestrator.journal import StepJournal
from hindsight.orchestrator.workflows import ReplayConfig, Workflow
from hindsight.tests.fixtures.synthetic_faers_sample import (
    SYNTHETIC_DEMO,
    SYNTHETIC_DRUG,
    SYNTHETIC_REAC,
)


def test_full_replay_pipeline_and_evidence_bundle(tmp_path: pathlib.Path) -> None:
    adapter = FakeAdapter(
        outputs={
            "triage": {
                "signals": [
                    {
                        "drug": "DRUGX",
                        "event": "nausea",
                        "reason": "IC025 signal",
                        "evidence_ids": [],
                        "priority_score": 1.0,
                    }
                ],
                "fallback_used": False,
            },
            "label": {"status": "NOT_LABELED", "section": "", "quote": "", "evidence_ids": []},
            "literature": {"queries": ["DRUGX nausea"], "evidence": [], "summary": "no literature"},
            "skeptic": {"objections": []},
            "mechanism": {
                "plausibility": "possible",
                "rationale": "class consistent",
                "quote": "",
                "evidence_ids": [],
            },
            "advocate": {"rebuttals": [], "overall_assessment": "worth monitoring"},
            "judge": {
                "decision": "INVESTIGATE",
                "confidence": "high",
                "reasons": [],
                "ic025": 0.5,
                "a": 1,
            },
        }
    )
    gw = TimeLockGateway(str(tmp_path / "gw.db"))
    cache = ResponseCache(dir=tmp_path / "cache")
    mg = ModelGateway(adapter=adapter, cache=cache)
    journal = StepJournal(
        create_engine(f"sqlite:///{tmp_path / 'j.db'}", connect_args={"check_same_thread": False})
    )
    wf = Workflow(gateway=gw, model_gateway=mg, journal=journal)

    bundle_data = {"demo": SYNTHETIC_DEMO, "drug": SYNTHETIC_DRUG, "reac": SYNTHETIC_REAC}
    res = wf.replay(
        ReplayConfig(
            drug_set=["DRUGX"],
            T="2019-12-31",
            alert_budget_k=5,
            lag_days=0,
            candidate_rule="all",
            a_min=1,
            run_id="int_run_1",
        ),
        faers_bundle=bundle_data,
        pubmed_by_pair={
            ("DRUGX", "nausea"): [
                {
                    "pmid": "111",
                    "edat": "2022-01-01",
                    "source_date": "2022-01-01",
                    "title": "Future",
                    "abstract": "Future",
                },
            ]
        },
    )
    assert res["status"] == "completed"
    assert res["dossier_count"] == 1
    assert res["time_lock_receipt"]["dropped_future"] >= 1
    dos = res["dossiers"][0]
    assert dos["decision"] == "INVESTIGATE"

    zip_path = tmp_path / "bundle.zip"
    export_evidence_bundle(dos, gw, model_calls=[], out_path=zip_path)
    check = verify_evidence_bundle(zip_path)
    assert check["valid"] is True
    # Co-suspect PRR should be computed end-to-end inside Workflow.replay
    assert "features" in dos
    co_list = dos["features"].get("top_co_suspects", [])
    assert not co_list or co_list[0].get("prr_for_event") is not None
    gw.close()


def test_eval_metrics_and_ledger_and_api(tmp_path: pathlib.Path) -> None:
    pos = [
        Positive(
            drug="DRUGX", pt_set=["nausea"], section="Adverse Reactions", label_date="2020-03-01"
        )
    ]
    replays = [
        {
            "drug": "DRUGX",
            "as_of": "2019-06-30",
            "wall_clock_s": 0.1,
            "dossiers": [{"drug": "DRUGX", "event": "nausea", "decision": "INVESTIGATE"}],
            "model_stats": {"total_cost_usd": 0.01},
            "verifier_rejections": 0,
        }
    ]
    m = evaluate_arm_results("B3", replays, pos, probe_known_map={("DRUGX", "nausea"): False}, k=10)
    assert m["sensitivity"] == 1.0
    assert m["precision_at_k_lower_bound"] == 1.0
    pb = paired_bootstrap_diff([1.0, 1.0], [0.0, 0.5])
    assert pb["mean_diff"] > 0

    md = generate_evidence_md({"B3": m}, manifest={"protocol_id": "test"})
    assert "What it doesn't show" in md

    pred_path = tmp_path / "predictions.json"
    info = write_predictions(
        pred_path,
        [{"drug": "DRUGX", "pt": "nausea", "decision": "INVESTIGATE"}],
        as_of="2026-09-30",
    )
    assert verify_predictions(pred_path, info["sha256"]) is True

    # GroundTruthReader allows srlc (isolated class), TimeLockGateway does not
    reader = GroundTruthReader.open_for_eval()
    kept, dropped = reader.srlc_entries(
        "2019-12-31",
        [
            {"source_date": "2019-01-01", "_content": "ok"},
            {"source_date": "2021-01-01", "_content": "future"},
        ],
    )
    assert len(kept) == 1
    assert dropped == 1
    assert not hasattr(TimeLockGateway(":memory:"), "slrc_entries")
    assert not hasattr(TimeLockGateway(":memory:"), "srlc_entries")

    client = TestClient(app)
    r_health = client.get("/health")
    assert r_health.status_code == 200
    assert r_health.json()["status"] == "ok"
    r_ov = client.get("/overview")
    assert r_ov.status_code == 200
    assert "cohort" in r_ov.json() and "faers" in r_ov.json()
    r_runs = client.get("/runs")
    assert r_runs.status_code == 200
    assert "runs" in r_runs.json()
    r_drugs = client.get("/drugs?split=dev&limit=5")
    assert r_drugs.status_code == 200
    assert "drugs" in r_drugs.json()
    # Synthetic drug blocked on timeline
    r_syn = client.get("/drugs/synthetic_drugx/timeline")
    assert r_syn.status_code == 400
    # Unauthenticated POST /runs rejected
    r_post = client.post("/runs", json={"drug_set": ["OSIMERTINIB"], "T": "2019-12-31"})
    assert r_post.status_code in (401, 403)


def test_real_umls_2026ab_index_integration_when_present() -> None:
    import time

    from hindsight.data.umls.loader import get_umls_index
    from hindsight.settings import settings

    if not settings.umls_data_dir:
        return
    idx = get_umls_index(settings.umls_data_dir)
    if not idx.available:
        return

    t0 = time.perf_counter()
    mi_syns = idx.pt_synonyms("myocardial infarction")
    smqs = idx.smq_groups("neutropenia")
    palbo_syns = idx.drug_synonyms("palbociclib")
    atezo_mechs = idx.drug_mechanisms("atezolizumab")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert elapsed_ms < 500.0
    assert "heart attack" in mi_syns
    assert any("SMQ" in s for s in smqs)
    assert "ibrance" in palbo_syns
    assert len(atezo_mechs) >= 1

    r_health = TestClient(app).get("/health")
    assert r_health.status_code == 200
    assert r_health.json()["umls_available"] is True
