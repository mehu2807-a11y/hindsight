"""Tests for EvidenceAliasTable, compact serializers, slim schemas, and Gemini pricing."""

from __future__ import annotations

import pytest

from hindsight.agents.compact import (
    EvidenceAliasTable,
    compact_features,
    compact_stats,
    slim_json_schema,
)
from hindsight.llm.cost import estimate_cost_usd


def test_evidence_alias_roundtrip_and_passthrough() -> None:
    sha1 = "a" * 64
    sha2 = "b" * 64
    tbl = EvidenceAliasTable()
    assert tbl.alias(sha1) == "E1"
    assert tbl.alias(sha1) == "E1"
    assert tbl.alias(sha2) == "E2"
    assert tbl.expand("E1") == sha1
    assert tbl.expand("E2") == sha2
    # Full hash passthrough preserves backwards compatibility with FakeAdapter tests
    assert tbl.expand("c" * 64) == "c" * 64

    payload = {
        "evidence_id": "E1",
        "items": [{"evidence_ids": ["E2", "c" * 64], "note": "keep E1 text"}],
    }
    expanded = tbl.expand_structure(payload)
    assert expanded["evidence_id"] == sha1
    assert expanded["items"][0]["evidence_ids"] == [sha2, "c" * 64]
    assert expanded["items"][0]["note"] == "keep E1 text"


def test_compact_stats_features_and_slim_schema() -> None:
    tbl = EvidenceAliasTable()
    sha = "d" * 64
    st = compact_stats(
        {
            "counts": {"a": 12, "b": 88, "c": 100},
            "prr": 3.456789123,
            "ic025": 1.234567,
            "evans_signal": True,
            "ic_signal": True,
            "evidence_id": sha,
        },
        tbl,
    )
    assert sha not in st
    assert '"e":"E1"' in st and "3.457" in st

    ft = compact_features(
        {
            "case_count": 12,
            "indication_overlap": {"share": 0.416666},
            "duplicate_clusters": {"share": 0.05},
            "quarterly_counts": [{"quarter": f"2018Q{i}", "a": i} for i in range(1, 5)],
            "top_co_suspects": [{"drug": "DRUG_B", "count": 5, "prr_for_event": 2.12345}],
            "evidence_id": sha,
        },
        tbl,
    )
    assert sha not in ft and '"e":"E1"' in ft and "DRUG_B" in ft

    slim = slim_json_schema(
        {
            "title": "Foo",
            "type": "object",
            "properties": {"x": {"title": "X", "type": "string", "default": ""}},
        }
    )
    assert slim is not None and "title" not in slim and "title" not in slim["properties"]["x"]


def test_verified_gemini_pricing_rates() -> None:
    # gemini-2.5-flash: $0.30/1M in, $2.50/1M out
    assert estimate_cost_usd(2000, "gemini-2.5-flash", 1000, 1000) == pytest.approx(0.0028)
    # gemini-3.1-flash-lite-preview: $0.25/1M in, $1.50/1M out
    assert estimate_cost_usd(2000, "gemini-3.1-flash-lite-preview", 1000, 1000) == pytest.approx(
        0.00175
    )
