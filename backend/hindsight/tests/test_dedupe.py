"""Tests for FAERS parsers, deleted cases, Parquet/DuckDB as-of views, DailyMed, PubMed, SrLC."""

from __future__ import annotations

import pathlib
from datetime import date

from hindsight.data.cohort.definitions import make_split, mask_drug_text, replay_dates
from hindsight.data.faers.asof import AsOfViews
from hindsight.data.faers.dedupe import as_of_cases, parse_fda_dt
from hindsight.data.faers.parse import parse_deleted_cases, parse_lines, write_parquet_table
from hindsight.data.labels.dailymed import extract_spl_sections, parse_dailymed_date
from hindsight.data.pubmed.client import parse_pubmed_xml
from hindsight.data.srlc.extract import (
    SlrcEntry,
    build_reference_set_parquet,
    export_candidate_queue,
    extract_underlined_spans,
    parse_srlc_detail_page,
    parse_srlc_search_results,
)
from hindsight.data.umls.loader import UmlsIndex


def test_parse_fda_dt() -> None:
    assert parse_fda_dt("20190331") == date(2019, 3, 31)
    assert parse_fda_dt("03/31/2019") == date(2019, 3, 31)
    assert parse_fda_dt("2019-03-31") == date(2019, 3, 31)
    assert parse_fda_dt("") is None
    assert parse_fda_dt(None) is None


def test_as_of_cases_picks_highest_version_and_tiebreaks_primaryid() -> None:
    cases = [
        {"caseid": 1, "caseversion": 1, "primaryid": 100, "fda_dt": "20190101"},
        {"caseid": 1, "caseversion": 2, "primaryid": 100, "fda_dt": "20190301"},
        {"caseid": 2, "caseversion": 1, "primaryid": 200, "fda_dt": "20190201"},
        {"caseid": 2, "caseversion": 1, "primaryid": 250, "fda_dt": "20190215"},
    ]
    out = as_of_cases(cases, date(2019, 4, 1))
    by_id = {c.caseid: c for c in out}
    assert by_id[1].caseversion == 2
    assert by_id[2].primaryid == 250


def test_as_of_cases_excludes_future_and_lag_and_deleted() -> None:
    cases = [
        {"caseid": 1, "caseversion": 1, "primaryid": 100, "fda_dt": "20190601"},
        {"caseid": 2, "caseversion": 1, "primaryid": 200, "fda_dt": "20190101"},
        {"caseid": 3, "caseversion": 1, "primaryid": 300, "fda_dt": "20190301"},
    ]
    out = as_of_cases(cases, date(2019, 3, 31), lag_days=30, deleted_caseids={2})
    assert {c.caseid for c in out} == {3}


def test_parse_faers_lines_skips_header_and_logs_stray_or_short_rows() -> None:
    lines = [
        (
            "primaryid$caseid$caseversion$i_f_code$event_dt$init_fda_dt$"
            "fda_dt$rept_cod$occp_cod$age$sex$occr_country\n"
        ),
        "101$10$1$I$20190101$20190105$20190110$EXP$MD$54$F$US\n",
        "bad$short\n",
        "102$11$2$F$20190201$20190201$20190210$EXP$HP$60$M$US$EXTRA\n",
    ]
    res = parse_lines(lines, table="DEMO")
    assert res.accepted == 2
    assert res.rejected == 1
    assert res.rows[0]["primaryid"] == 101
    assert res.rows[1]["occr_country"] == "US$EXTRA"


def test_parse_indi_and_deleted_and_duckdb_asof(tmp_path: pathlib.Path) -> None:
    indi_lines = [
        "primaryid$caseid$indi_drug_seq$indi_pt\n",
        "101$10$1$Non-Small Cell Lung Cancer\n",
    ]
    res = parse_lines(indi_lines, table="INDI")
    assert res.rows[0]["indi_pt"] == "non-small cell lung cancer"

    deleted = parse_deleted_cases(["caseid\n", "10\n", "20$\n"])
    assert deleted == {10, 20}

    pq_root = tmp_path / "parquet"
    write_parquet_table(
        [
            {"primaryid": 100, "caseid": 10, "caseversion": 1, "fda_dt": "20190101"},
            {"primaryid": 200, "caseid": 20, "caseversion": 1, "fda_dt": "20190101"},
            {"primaryid": 300, "caseid": 30, "caseversion": 1, "fda_dt": "20190201"},
            {"primaryid": 301, "caseid": 30, "caseversion": 2, "fda_dt": "20190601"},
        ],
        pq_root / "demo" / "quarter=2019Q1" / "part.parquet",
    )
    write_parquet_table(
        [{"caseid": 10, "quarter": "2019Q1"}],
        pq_root / "deleted" / "quarter=2019Q1" / "part.parquet",
    )
    views = AsOfViews(str(tmp_path / "w.duckdb"))
    views.register_faers_tree(pq_root)
    rows = views.query_as_of_cases("2019-03-31")
    views.close()
    assert {r["caseid"] for r in rows} == {20, 30}
    c30 = next(r for r in rows if r["caseid"] == 30)
    assert c30["caseversion"] == 1


def test_dailymed_date_and_spl_xml() -> None:
    assert parse_dailymed_date("Nov 16, 2015") == "2015-11-16"
    assert parse_dailymed_date("2019-12-31") == "2019-12-31"
    xml = (
        '<document xmlns="urn:hl7-org:v3"><component><structuredBody><component><section>'
        '<code code="34084-4"/><title>6 ADVERSE REACTIONS</title>'
        "<text>Interstitial lung disease occurred.</text>"
        "</section></component></structuredBody></component></document>"
    )
    secs = extract_spl_sections(xml)
    assert "Adverse Reactions" in secs
    assert "Interstitial lung disease" in secs["Adverse Reactions"]


def test_pubmed_xml_parser_extracts_edat() -> None:
    xml = (
        "<PubmedArticleSet><PubmedArticle>"
        "<MedlineCitation><PMID>12345678</PMID><Article><Journal><JournalIssue>"
        "<PubDate><Year>2018</Year><Month>May</Month><Day>10</Day></PubDate>"
        "</JournalIssue></Journal><ArticleTitle>DrugX pneumonitis case report</ArticleTitle>"
        "<Abstract><AbstractText>Patient developed interstitial lung disease after DrugX."
        "</AbstractText></Abstract></Article></MedlineCitation>"
        '<PubmedData><History><PubMedPubDate PubStatus="entrez">'
        "<Year>2018</Year><Month>6</Month><Day>1</Day>"
        "</PubMedPubDate></History></PubmedData>"
        "</PubmedArticle></PubmedArticleSet>"
    )
    recs = parse_pubmed_xml(xml)
    assert len(recs) == 1
    assert recs[0]["pmid"] == "12345678"
    assert recs[0]["edat"] == "2018-06-01"
    assert recs[0]["source_date"] == "2018-06-01"


def test_srlc_extraction_and_human_approved_reference_set(tmp_path: pathlib.Path) -> None:
    html_search = (
        '<tr><td><a href="index.cfm?event=searchdetail.page&DrugNameID=270">'
        "<strong>TAGRISSO</strong></a></td>"
        "<td>OSIMERTINIB</td><td>208065</td><td>NDA</td><td>09/14/2026</td></tr>"
    )
    sr = parse_srlc_search_results(html_search)
    assert sr[0]["drug_name_id"] == "270"

    html_det = (
        '<h3 class="accordion-header">09/14/2026</a> <small>(SUPPL-35)</small></h3>'
        "<h4>6 Adverse Reactions</h4><p><u>Eosinophilic pneumonia</u></p>"
    )
    det = parse_srlc_detail_page(html_det, drug="OSIMERTINIB", drug_name_id="270")
    assert det[0]["label_date"] == "2026-09-14"
    assert det[0]["section"] == "Adverse Reactions"
    assert extract_underlined_spans(html_det) == ["Eosinophilic pneumonia"]

    qcsv = tmp_path / "queue.csv"
    pq_out = tmp_path / "ref.parquet"
    export_candidate_queue(
        [
            SlrcEntry(
                "OSIMERTINIB",
                "Eosinophilic pneumonia",
                "Adverse Reactions",
                "2026-09-14",
                "srlc:270",
                status="approved",
            ),
            SlrcEntry(
                "OSIMERTINIB",
                "Pending noise",
                "Adverse Reactions",
                "2026-09-14",
                "srlc:270",
                status="pending",
            ),
        ],
        qcsv,
    )
    n = build_reference_set_parquet(qcsv, pq_out)
    assert n == 1


def test_cohort_split_replay_dates_masking_and_umls(tmp_path: pathlib.Path) -> None:
    dev, test = make_split(
        ["D1", "D2", "D3", "D4", "D5", "D6", "D7", "D8", "D9", "D10"], dev_frac=0.3, seed=42
    )
    assert len(dev) == 3 and len(test) == 7
    assert not (set(dev) & set(test))

    dates = replay_dates("2015-11-13", end="2017-06-30")
    assert dates == ["2016-12-31", "2017-03-31", "2017-06-30"]
    assert (
        mask_drug_text(
            "Osimertinib (Tagrisso) is an EGFR inhibitor", "Osimertinib", "Drug-01", ["Tagrisso"]
        )
        == "Drug-01 (Drug-01) is an EGFR inhibitor"
    )

    umls_dir = tmp_path / "umls"
    umls_dir.mkdir()
    (umls_dir / "MRCONSO.RRF").write_text(
        "C0001|ENG|P|L1|PF|S1|Y|A1||SC1||RXNORM|IN|1721560|osimertinib|0|N|256|\n"
        "C0001|ENG|S|L2|PF|S2|N|A2||SC2||RXNORM|BN|1721565|Tagrisso|0|N|256|\n"
        "C0002|ENG|P|L3|PF|S3|Y|A3||SC3||MDR|PT|10022611|Interstitial lung disease|0|N|256|\n"
        "C0002|ENG|S|L4|PF|S4|N|A4||SC4||MDR|LLT|10064234|Pneumonitis interstitial|0|N|256|\n",
        encoding="utf-8",
    )
    idx = UmlsIndex.from_dir(umls_dir)
    assert idx.available
    assert idx.rxnorm_cui_by_name["osimertinib"] == "1721560"
    assert idx.canonical_pt("pneumonitis interstitial") == "interstitial lung disease"
    assert "pneumonitis interstitial" in idx.pt_synonyms("interstitial lung disease")
    assert "tagrisso" in idx.drug_synonyms("osimertinib")

    # Empty DELETED and REAC parquet files preserve DuckDB queryable columns
    empty_pq = tmp_path / "empty_parquet"
    write_parquet_table(
        [{"primaryid": 100, "caseid": 10, "caseversion": 1, "fda_dt": "20190101"}],
        empty_pq / "demo" / "quarter=2019Q1" / "part.parquet",
        table_name="DEMO",
    )
    write_parquet_table(
        [],
        empty_pq / "deleted" / "quarter=2019Q1" / "part.parquet",
        table_name="DELETED",
    )
    ev = AsOfViews(str(tmp_path / "empty_w.duckdb"))
    ev.register_faers_tree(empty_pq)
    out_rows = ev.query_as_of_cases("2019-03-31")
    ev.close()
    assert len(out_rows) == 1

    # Verify UMLS enrichment populates MedDRA synonyms into reference_set.parquet
    q2 = tmp_path / "q_umls.csv"
    pq2 = tmp_path / "ref_umls.parquet"
    export_candidate_queue(
        [
            SlrcEntry(
                "OSIMERTINIB",
                "Pneumonitis interstitial",
                "Adverse Reactions",
                "2026-09-14",
                "srlc:270",
                status="approved",
            )
        ],
        q2,
    )
    assert build_reference_set_parquet(q2, pq2, umls_index=idx) == 1

    # DuckDB full-FAERS population slice + review term override
    from hindsight.eval.reveal import decide_review_candidate
    from hindsight.stats.batch import compute_cohort_signals_with_context

    assert decide_review_candidate(q2, pq2, 0, "approved", event_term="Pneumonitis") == 1
    from hindsight.eval.reference import load_reference_set

    pos_loaded = load_reference_set(pq2)
    assert pos_loaded[0].pt_set and "pneumonitis" in pos_loaded[0].pt_set

    slice_pq = tmp_path / "slice_pq"
    write_parquet_table(
        [
            {"primaryid": 1, "caseid": 1, "caseversion": 1, "fda_dt": "20180101"},
            {"primaryid": 2, "caseid": 2, "caseversion": 1, "fda_dt": "20180102"},
            {"primaryid": 3, "caseid": 3, "caseversion": 1, "fda_dt": "20180103"},
            {"primaryid": 4, "caseid": 4, "caseversion": 1, "fda_dt": "20180104"},
        ],
        slice_pq / "demo" / "quarter=2018Q1" / "part.parquet",
        table_name="DEMO",
    )
    write_parquet_table(
        [
            {"primaryid": 1, "caseid": 1, "drug_seq": 1, "role_cod": "PS", "drugname": "IBRANCE"},
            {"primaryid": 2, "caseid": 2, "drug_seq": 1, "role_cod": "PS", "drugname": "ASPIRIN"},
            {"primaryid": 3, "caseid": 3, "drug_seq": 1, "role_cod": "PS", "drugname": "ASPIRIN"},
            {"primaryid": 4, "caseid": 4, "drug_seq": 1, "role_cod": "PS", "drugname": "STATIN"},
        ],
        slice_pq / "drug" / "quarter=2018Q1" / "part.parquet",
        table_name="DRUG",
    )
    write_parquet_table(
        [
            {"primaryid": 1, "caseid": 1, "pt": "neutropenia"},
            {"primaryid": 2, "caseid": 2, "pt": "neutropenia"},
            {"primaryid": 3, "caseid": 3, "pt": "headache"},
            {"primaryid": 4, "caseid": 4, "pt": "rash"},
        ],
        slice_pq / "reac" / "quarter=2018Q1" / "part.parquet",
        table_name="REAC",
    )
    sv = AsOfViews(":memory:")
    sv.register_faers_tree(slice_pq)
    sliced = sv.build_as_of_faers_bundle("2018-06-30", {"PALBOCICLIB": {"IBRANCE"}})
    sv.close()
    assert sliced["precomputed_marginals"]["n_total"] == 4
    assert len(sliced["demo"]) == 1
    ctx = compute_cohort_signals_with_context(
        "2018-06-30",
        sliced["demo"],
        sliced["drug"],
        sliced["reac"],
        ["PALBOCICLIB"],
        aliases={"PALBOCICLIB": {"IBRANCE"}},
        precomputed_marginals=sliced["precomputed_marginals"],
    )
    sig0 = ctx["signals_by_drug"]["PALBOCICLIB"][0]
    assert sig0["counts"] == {"a": 1, "b": 0, "c": 1, "d": 2, "n": 4}
