"""Tests for FAERS THER table ingestion, Parquet roundtrip, and as-of deduplication."""

from __future__ import annotations

import pathlib

from hindsight.data.faers.asof import AsOfViews
from hindsight.data.faers.normalize import normalize_drug
from hindsight.data.faers.parse import parse_lines, write_parquet_table


def test_parse_ther_lines_and_parquet_roundtrip(tmp_path: pathlib.Path) -> None:
    lines = [
        "primaryid$caseid$dsg_drug_seq$start_dt$end_dt$dur$dur_cod\n",
        "1001$100$1$20180101$20180110$10$DAY\n",
        "1002$100$1$20180101$20180120$20$DAY\n",
        "bad$missing\n",
    ]
    parsed = parse_lines(lines, table="THER")
    assert parsed.accepted == 2
    assert parsed.rejected == 1
    assert parsed.rows[0]["dsg_drug_seq"] == 1
    assert parsed.rows[0]["start_dt"] == "20180101"
    assert parsed.rows[0]["dur_cod"] == "DAY"

    pq_file = tmp_path / "ther" / "quarter=2018Q1" / "part.parquet"
    write_parquet_table(parsed.rows, pq_file, table_name="THER")
    assert pq_file.exists() and pq_file.stat().st_size > 12


def test_ther_as_of_dedupe_follows_winning_caseversion_and_excludes_deleted(
    tmp_path: pathlib.Path,
) -> None:
    demo_rows = [
        {"primaryid": 1001, "caseid": 100, "caseversion": 1, "fda_dt": "20180115"},
        {"primaryid": 1002, "caseid": 100, "caseversion": 2, "fda_dt": "20180520"},
        {"primaryid": 2001, "caseid": 200, "caseversion": 1, "fda_dt": "20180201"},
        {"primaryid": 3001, "caseid": 300, "caseversion": 1, "fda_dt": "20190801"},
    ]
    ther_rows = [
        {
            "primaryid": 1001,
            "caseid": 100,
            "dsg_drug_seq": 1,
            "start_dt": "20180101",
            "end_dt": "20180110",
            "dur": "10",
            "dur_cod": "DAY",
        },
        {
            "primaryid": 1002,
            "caseid": 100,
            "dsg_drug_seq": 1,
            "start_dt": "20180101",
            "end_dt": "20180515",
            "dur": "135",
            "dur_cod": "DAY",
        },
        {
            "primaryid": 2001,
            "caseid": 200,
            "dsg_drug_seq": 1,
            "start_dt": "20180115",
            "end_dt": None,
            "dur": None,
            "dur_cod": None,
        },
        {
            "primaryid": 3001,
            "caseid": 300,
            "dsg_drug_seq": 1,
            "start_dt": "20190701",
            "end_dt": None,
            "dur": None,
            "dur_cod": None,
        },
    ]
    pq_root = tmp_path / "pq"
    write_parquet_table(demo_rows, pq_root / "demo" / "quarter=2018Q1" / "part.parquet", "DEMO")
    write_parquet_table(ther_rows, pq_root / "ther" / "quarter=2018Q1" / "part.parquet", "THER")
    write_parquet_table(
        [{"caseid": 200, "quarter": "2018Q2"}],
        pq_root / "deleted" / "quarter=2018Q2" / "part.parquet",
        "DELETED",
    )

    views = AsOfViews(":memory:")
    reg = views.register_faers_tree(pq_root)
    assert "ther" in reg

    # At 2018-03-31: only v1 (1001) of case 100; case 200 deleted; case 300 future
    t1 = views.query_as_of_ther("2018-03-31")
    assert [r["primaryid"] for r in t1] == [1001]

    # At 2018-06-30: v2 (1002) supersedes v1 (1001); case 200 deleted; case 300 future
    t2 = views.query_as_of_ther("2018-06-30")
    assert [r["primaryid"] for r in t2] == [1002]
    assert t2[0]["dur"] == "135"

    # At 2019-12-31: v2 (1002) + case 300 (3001)
    t3 = views.query_as_of_ther("2019-12-31")
    assert sorted(r["primaryid"] for r in t3) == [1002, 3001]
    views.close()


def test_normalize_drug_preserves_dechal_rechal() -> None:
    row = normalize_drug(
        {
            "primaryid": "10",
            "caseid": "1",
            "drug_seq": "1",
            "role_cod": "PS",
            "drugname": "drugx",
            "prod_ai": "drugx",
            "dechal": "y",
            "rechal": "n",
        }
    )
    assert row["dechal"] == "Y"
    assert row["rechal"] == "N"
