"""Tests for TASK 3: SrLC candidate queue v3 filters, prior label check, and windows."""

from __future__ import annotations

import csv
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.rebuild_srlc_candidates import (  # noqa: E402
    compute_window,
    drop_nested_short_terms,
    extract_spl_indications,
    is_trial_population_only,
    map_or_drop_generic_term,
    rebuild_candidates_v3,
)


def test_generic_term_mapping_requires_explicit_change() -> None:
    vocab = {
        "weight increased",
        "weight decreased",
        "blood pressure increased",
        "lipase increased",
        "amylase increased",
        "drug-induced liver injury",
        "infusion related reaction",
        "injection site reaction",
    }
    assert map_or_drop_generic_term("weight", "weight increased by 5%", vocab) == "weight increased"
    assert map_or_drop_generic_term("weight", "weight loss reported", vocab) == "weight decreased"
    assert map_or_drop_generic_term("weight", "Monitor patient weight.", vocab) is None
    assert (
        map_or_drop_generic_term("adverse reaction", "discontinued for adverse reaction", vocab)
        is None
    )
    assert map_or_drop_generic_term("scan", "negative scan observed", vocab) is None
    assert map_or_drop_generic_term("chemotherapy", "prior chemotherapy", vocab) is None
    assert (
        map_or_drop_generic_term("blood pressure", "elevated blood pressure occurred", vocab)
        == "blood pressure increased"
    )
    assert map_or_drop_generic_term("lipase", "elevated lipase levels", vocab) == "lipase increased"
    assert (
        map_or_drop_generic_term("injury", "cases of drug-induced liver injury", vocab)
        == "drug-induced liver injury"
    )
    assert (
        map_or_drop_generic_term("infusion", "life-threatening infusion-related reactions", vocab)
        == "infusion related reaction"
    )
    assert (
        map_or_drop_generic_term("injection", "injection site reaction occurred", vocab)
        == "injection site reaction"
    )


def test_trial_population_only_filter() -> None:
    assert is_trial_population_only("infant", "For infant patients within Study 1.") is True
    assert (
        is_trial_population_only(
            "renal impairment", "Clinical trials in adults with moderate renal impairment."
        )
        is True
    )
    assert (
        is_trial_population_only(
            "renal impairment", "Serious including fatal renal impairment can occur."
        )
        is False
    )


def test_nested_short_term_dedup_keeps_longer() -> None:
    rows = [
        {"drug": "DRUGA", "label_date": "2018-01-01", "term": "hepatitis", "split": "dev"},
        {
            "drug": "DRUGA",
            "label_date": "2018-01-01",
            "term": "autoimmune hepatitis",
            "split": "dev",
        },
        {"drug": "DRUGA", "label_date": "2019-01-01", "term": "rash", "split": "dev"},
    ]
    kept, rem = drop_nested_short_terms(rows)
    assert {(r["label_date"], r["term"]) for r in kept} == {
        ("2018-01-01", "autoimmune hepatitis"),
        ("2019-01-01", "rash"),
    }
    assert rem["dev"] == 1


def test_window_classification_and_spl_indications_extract() -> None:
    assert compute_window("2015-10-01", "2015-01-08") == "before_first_replay"
    assert compute_window("2017-06-15", "2015-01-08") == "in_window"
    assert compute_window("2022-03-01", "2015-01-08") == "after_window"

    xml = """<document xmlns="urn:hl7-org:v3">
      <section>
        <code code="34067-9" displayName="INDICATIONS &amp; USAGE SECTION"/>
        <text>Indicated for the treatment of multiple myeloma.</text>
      </section>
    </document>"""
    assert "multiple myeloma" in extract_spl_indications(xml).lower()


def test_rebuild_candidates_v3_end_to_end_synthetic(tmp_path: pathlib.Path) -> None:
    details = tmp_path / "details.json"
    details.write_text(
        json.dumps(
            {
                "drugs": [
                    {
                        "ingredient": "DRUGA",
                        "split": "dev",
                        "drug_class": "kinase",
                        "supplements": [
                            {
                                "supplement_date": "2017-05-10",
                                "label_pdf_url": "https://example.invalid/a.pdf",
                                "supplement": "S-001",
                                "sections": [
                                    {
                                        "section": "Warnings and Precautions",
                                        "plain_text": (
                                            "Autoimmune hepatitis and multiple myeloma and "
                                            "weight increased occurred. Infant patients studied. "
                                            "Negative scan noted."
                                        ),
                                        "underlined": [
                                            "hepatitis",
                                            "autoimmune hepatitis",
                                            "multiple myeloma",
                                            "weight",
                                            "infant",
                                            "scan",
                                        ],
                                    }
                                ],
                            }
                        ],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    split = tmp_path / "split.json"
    split.write_text(
        json.dumps(
            {
                "dev": ["DRUGA"],
                "test": [],
                "cohort": [{"ingredient": "DRUGA", "approval_date": "2015-01-08", "setid": ""}],
            }
        ),
        encoding="utf-8",
    )
    out_csv = tmp_path / "v3.csv"
    res = rebuild_candidates_v3(
        srlc_details_path=details,
        reac_dir=None,
        out_csv=out_csv,
        split_path=split,
        vocab_override={
            "hepatitis",
            "autoimmune hepatitis",
            "multiple myeloma",
            "weight",
            "weight increased",
            "infant",
            "scan",
        },
        faers_indis_override={"DRUGA": {"multiple myeloma"}},
        label_indis_override={"DRUGA": "Indicated for multiple myeloma."},
        prior_status_override={
            ("DRUGA", "autoimmune hepatitis", "2017-05-10"): "no",
            ("DRUGA", "weight increased", "2017-05-10"): "yes",
        },
        use_dailymed=False,
    )
    assert res["total_clean_rows"] == 2
    assert res["removed_by_filter"]["indication"]["dev"] == 1
    assert res["removed_by_filter"]["trial_population"]["dev"] == 1
    assert res["removed_by_filter"]["generic_removed"]["dev"] == 1
    assert res["removed_by_filter"]["generic_mapped"]["dev"] == 1
    assert res["removed_by_filter"]["nested_short_term"]["dev"] == 1

    with out_csv.open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    by_term = {r["term"]: r for r in rows}
    assert set(by_term.keys()) == {"autoimmune hepatitis", "weight increased"}
    assert by_term["autoimmune hepatitis"]["already_on_prior_label"] == "no"
    assert by_term["autoimmune hepatitis"]["window"] == "in_window"
    assert by_term["autoimmune hepatitis"]["status"] == "pending"
    assert by_term["weight increased"]["already_on_prior_label"] == "yes"
    assert by_term["weight increased"]["status"] == "pending"
