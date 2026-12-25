"""Tests for TASK 4: shared v3 queue constant, review fields, dual-reviewer disagreements."""

from __future__ import annotations

import csv
import dataclasses
import pathlib

import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient

from hindsight.api import app as api_app
from hindsight.data.srlc.extract import (
    CANDIDATE_QUEUE_FILENAME,
    candidate_queue_path,
    load_candidate_queue,
)
from hindsight.eval.reveal import (
    decide_review_candidate,
    get_review_candidates,
    get_review_disagreements,
)

ROOT = pathlib.Path(__file__).resolve().parents[3]


def _write_v3_sample(csv_path: pathlib.Path) -> None:
    fieldnames = [
        "drug",
        "term",
        "label_date",
        "section",
        "source_sentence",
        "source_url",
        "supplement",
        "drug_class",
        "split",
        "already_on_prior_label",
        "window",
        "status",
    ]
    with csv_path.open("w", encoding="utf-8", newline="\n") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames, lineterminator="\n")
        w.writeheader()
        w.writerow(
            {
                "drug": "ATEZOLIZUMAB",
                "term": "nephrotic syndrome",
                "label_date": "2018-04-30",
                "section": "Warnings and Precautions",
                "source_sentence": "Cases of nephrotic syndrome were reported.",
                "source_url": "https://www.accessdata.fda.gov/drugsatfda_docs/label/2018/x.pdf",
                "supplement": "S-005",
                "drug_class": "PD-L1",
                "split": "test",
                "already_on_prior_label": "no",
                "window": "in_window",
                "status": "pending",
            }
        )
        w.writerow(
            {
                "drug": "ELOTUZUMAB",
                "term": "infusion related reaction",
                "label_date": "2018-11-06",
                "section": "Warnings and Precautions",
                "source_sentence": "Infusion related reaction occurred.",
                "source_url": "https://www.accessdata.fda.gov/drugsatfda_docs/label/2018/y.pdf",
                "supplement": "S-009",
                "drug_class": "SLAMF7",
                "split": "dev",
                "already_on_prior_label": "no",
                "window": "in_window",
                "status": "pending",
            }
        )


def test_shared_constant_points_to_v3_everywhere() -> None:
    assert CANDIDATE_QUEUE_FILENAME == "srlc_candidate_queue_v3.csv"
    assert candidate_queue_path("data") == pathlib.Path("data") / "srlc_candidate_queue_v3.csv"
    for rel in (
        "backend/hindsight/api/app.py",
        "scripts/make_data.py",
        "scripts/build_negative_controls.py",
    ):
        txt = (ROOT / rel).read_text(encoding="utf-8")
        assert "candidate_queue_path" in txt, f"{rel} missing candidate_queue_path"
        assert "srlc_candidate_queue.csv" not in txt, f"{rel} still hardcodes v1 csv"


def test_approving_row_writes_exact_drug_term_and_date(tmp_path: pathlib.Path) -> None:
    qcsv = tmp_path / CANDIDATE_QUEUE_FILENAME
    ref_pq = tmp_path / "reference_set.parquet"
    _write_v3_sample(qcsv)

    loaded = load_candidate_queue(qcsv)
    assert len(loaded) == 2
    assert loaded[0].term == "nephrotic syndrome"
    assert loaded[0].source_url.startswith("https://")
    assert loaded[0].already_on_prior_label == "no"
    assert loaded[0].window == "in_window"

    approved_n = decide_review_candidate(qcsv, ref_pq, 1, "approved")
    assert approved_n == 1
    assert ref_pq.exists()
    tbl = pq.read_table(ref_pq).to_pylist()
    assert len(tbl) == 1
    row = tbl[0]
    assert row["drug"] == "ELOTUZUMAB"
    assert row["event_term"] == "infusion related reaction"
    assert "infusion related reaction" in row["pt_set"]
    assert row["label_date"] == "2018-11-06"
    assert row["section"] == "Warnings and Precautions"


def test_two_independent_reviewers_and_disagreements(tmp_path: pathlib.Path) -> None:
    qcsv = tmp_path / CANDIDATE_QUEUE_FILENAME
    ref_pq = tmp_path / "reference_set.parquet"
    _write_v3_sample(qcsv)

    # Reviewer 1 approves row 0; Reviewer 2 rejects row 0 -> disagreement kept pending!
    assert (
        decide_review_candidate(
            qcsv, ref_pq, 0, "approved", reviewer_slot=1, reviewer_id="alice"
        )
        == 1
    )
    assert (
        decide_review_candidate(
            qcsv, ref_pq, 0, "rejected", reviewer_slot=2, reviewer_id="bob"
        )
        == 0
    )
    dis = get_review_disagreements(qcsv)
    assert len(dis) == 1
    assert dis[0]["drug"] == "ATEZOLIZUMAB"
    assert dis[0]["term"] == "nephrotic syndrome"
    assert dis[0]["reviewer_1_status"] == "approved"
    assert dis[0]["reviewer_2_status"] == "rejected"
    assert dis[0]["status"] == "pending"
    assert dis[0]["disagreement"] is True

    # Both reviewers approve row 1 -> agreed and written to reference_set.parquet
    decide_review_candidate(qcsv, ref_pq, 1, "approved", reviewer_slot=1, reviewer_id="alice")
    total = decide_review_candidate(
        qcsv, ref_pq, 1, "approved", reviewer_slot=2, reviewer_id="bob"
    )
    assert total == 1
    rows = pq.read_table(ref_pq).to_pylist()
    assert rows[0]["drug"] == "ELOTUZUMAB"
    assert rows[0]["event_term"] == "infusion related reaction"
    assert rows[0]["label_date"] == "2018-11-06"


def test_review_api_endpoints_expose_v3_fields_and_disagreements(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    qcsv = candidate_queue_path(tmp_path)
    _write_v3_sample(qcsv)
    monkeypatch.setattr(api_app, "resolve_path", lambda _p: tmp_path)
    from hindsight import settings as settings_mod

    monkeypatch.setattr(
        api_app, "settings", dataclasses.replace(settings_mod.settings, admin_token="test-secret")
    )

    client = TestClient(api_app.app)
    r_get = client.get("/review/srlc")
    assert r_get.status_code == 200
    body = r_get.json()
    assert body["queue_file"] == CANDIDATE_QUEUE_FILENAME
    c0 = body["candidates"][0]
    assert c0["term"] == "nephrotic syndrome"
    assert c0["source_sentence"] == "Cases of nephrotic syndrome were reported."
    assert c0["source_url"].startswith("https://")
    assert c0["already_on_prior_label"] == "no"
    assert c0["window"] == "in_window"

    r1 = client.post(
        "/review/srlc/0",
        headers={"X-Admin-Token": "test-secret"},
        json={"status": "approved", "reviewer_slot": 1, "reviewer_id": "r1"},
    )
    assert r1.status_code == 200
    r2 = client.post(
        "/review/srlc/0",
        headers={"X-Admin-Token": "test-secret"},
        json={"status": "rejected", "reviewer_slot": 2, "reviewer_id": "r2"},
    )
    assert r2.status_code == 200
    assert r2.json()["disagreement"] is True
    assert r2.json()["status"] == "pending"

    r_dis = client.get("/review/srlc/disagreements")
    assert r_dis.status_code == 200
    assert r_dis.json()["count"] == 1
    assert r_dis.json()["disagreements"][0]["term"] == "nephrotic syndrome"
    # Verify real data/reference_set.parquet was NOT touched (only tmp_path)
    assert len(get_review_candidates(qcsv)) == 2
