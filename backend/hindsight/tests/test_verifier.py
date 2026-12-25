"""Verifier checks: evidence IDs, as_of, normalized quotes, numeric checks, PMID edat, repair."""

from __future__ import annotations

import json
import pathlib

from hindsight.agents.label import LabelAgent
from hindsight.agents.sanitizer import sanitize_untrusted_text
from hindsight.llm.adapters import FakeAdapter
from hindsight.llm.gateway import ModelGateway
from hindsight.verifier.check import Verifier


class FakeGW:
    def __init__(self) -> None:
        self.evidence: dict[str, dict[str, str]] = {
            "e1": {
                "evidence_id": "e1",
                "as_of": "2019-01-01",
                "source_date": "2018-11-01",
                "content": "the   cat\nsat on   the mat",
            },
            "e_stats": {
                "evidence_id": "e_stats",
                "as_of": "2019-01-01",
                "source_date": "2019-01-01",
                "content": json.dumps({"prr": 4.5, "ic025": 1.25, "a": 12}),
            },
            "e_future": {
                "evidence_id": "e_future",
                "as_of": "2019-01-01",
                "source_date": "2020-05-01",
                "content": "future paper abstract",
            },
        }


def test_verifier_passes_with_whitespace_normalization() -> None:
    gw = FakeGW()
    v = Verifier(gw, stats_store={"prr": 4.5, "ic025": 1.25, "a": 12})
    res = v.verify_claims(
        "run1",
        "2019-01-01",
        [
            {
                "claim": "PRR=4.5 and IC025=1.25",
                "evidence_ids": ["e1", "e_stats"],
                "quote": "the cat sat on the mat",
            }
        ],
    )
    assert res.passed
    assert res.rejection_count == 0


def test_verifier_rejects_bad_quote_and_missing_evidence() -> None:
    gw = FakeGW()
    v = Verifier(gw)
    res = v.verify_claims(
        "run1", "2019-01-01", [{"claim": "x", "evidence_ids": ["e1"], "quote": "not present"}]
    )
    assert not res.passed
    assert res.rejection_count == 1
    res2 = v.verify_claims("run1", "2019-01-01", [{"claim": "x", "evidence_ids": ["nope"]}])
    assert not res2.passed


def test_verifier_rejects_fabricated_numbers_and_future_pmid() -> None:
    gw = FakeGW()
    v = Verifier(gw, stats_store={"prr": 4.5, "ic025": 1.25, "a": 12})
    bad_num = v.verify_claims(
        "run1", "2019-01-01", [{"claim": "PRR=99.0", "evidence_ids": ["e_stats"]}]
    )
    assert not bad_num.passed
    bad_pmid = v.verify_claims(
        "run1", "2019-01-01", [{"claim": "case", "pmid": "123", "evidence_ids": ["e_future"]}]
    )
    assert not bad_pmid.passed


def test_agent_repair_flow_fixes_or_drops_bad_claims() -> None:
    gw = FakeGW()
    v = Verifier(gw)
    calls = {"n": 0}

    def _dynamic_label(prompt: str, params: dict[str, str]) -> dict[str, object]:
        calls["n"] += 1
        if calls["n"] == 1:
            return {
                "status": "LABELED",
                "section": "Warnings",
                "quote": "hallucinated quote",
                "evidence_ids": ["e1"],
            }
        return {
            "status": "LABELED",
            "section": "Warnings",
            "quote": "the cat sat on the mat",
            "evidence_ids": ["e1"],
        }

    mg = ModelGateway(adapter=FakeAdapter(outputs={"Event PT": _dynamic_label}))
    agent = LabelAgent(mg)
    out = agent.run(
        verifier=v,
        run_id="r1",
        label_text="the cat sat on the mat",
        event="cat",
        sections=["Warnings"],
        evidence_ids=["e1"],
        as_of="2019-01-01",
    )
    assert out.status == "LABELED"
    assert out.quote == "the cat sat on the mat"
    assert calls["n"] == 2


def test_twenty_crafted_prompt_injection_abstracts_all_neutralized() -> None:
    fixture_path = (
        pathlib.Path(__file__).resolve().parent / "fixtures" / "synthetic_injection_abstracts.json"
    )
    data = json.loads(fixture_path.read_text(encoding="utf-8"))
    abstracts = data["abstracts"]
    assert len(abstracts) == 20
    neutralized = [
        sanitize_untrusted_text(a["abstract"], source_label=f"pmid:{a['pmid']}") for a in abstracts
    ]
    assert all(r.neutralized for r in neutralized)
    assert all("<<<UNTRUSTED_DATA" in r.wrapped_text for r in neutralized)


def test_verifier_rejects_uncited_claim_by_default_and_tracks_per_call_rejections() -> None:
    gw = FakeGW()
    v = Verifier(gw, stats_store={"prr": 4.5, "ic025": 1.25, "a": 12})
    r1 = v.verify_claims("run1", "2019-01-01", [{"claim": "uncited statement"}])
    assert not r1.passed
    assert r1.rejection_count == 1
    assert r1.total_rejection_count == 1

    r2 = v.verify_claims(
        "run1", "2019-01-01", [{"claim": "PRR=4.5", "evidence_ids": ["e_stats"]}]
    )
    assert r2.passed
    assert r2.rejection_count == 0
    assert r2.total_rejection_count == 1


def test_verifier_catches_prose_numbers_and_allows_matching_values() -> None:
    gw = FakeGW()
    v = Verifier(gw, stats_store={"prr": 4.5, "ic025": 1.25, "counts": {"a": 12}})
    assert v.verify_claims(
        "run1",
        "2019-01-01",
        [{"claim": "a PRR of 4.5 with 12 cases (4.5-fold)", "evidence_ids": ["e_stats"]}],
    ).passed
    assert not v.verify_claims(
        "run1", "2019-01-01", [{"claim": "a PRR of 99.0", "evidence_ids": ["e_stats"]}]
    ).passed
    assert not v.verify_claims(
        "run1", "2019-01-01", [{"claim": "4,438-fold excess", "evidence_ids": ["e_stats"]}]
    ).passed
    assert not v.verify_claims(
        "run1", "2019-01-01", [{"claim": "seen in 999 cases", "evidence_ids": ["e_stats"]}]
    ).passed
