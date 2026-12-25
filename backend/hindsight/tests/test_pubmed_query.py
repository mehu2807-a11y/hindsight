"""Tests for salt stripping and expanded PubMed query construction."""

from __future__ import annotations

from hindsight.agents.literature import LiteratureAgent, strip_salt_name
from hindsight.llm.adapters import FakeAdapter
from hindsight.llm.gateway import ModelGateway


def test_strip_salt_name_removes_common_salts() -> None:
    assert strip_salt_name("PANOBINOSTAT LACTATE") == "PANOBINOSTAT"
    assert strip_salt_name("IVABRADINE HYDROCHLORIDE") == "IVABRADINE"
    assert strip_salt_name("LENVATINIB MESYLATE") == "LENVATINIB"
    assert strip_salt_name("EDOXABAN TOSYLATE") == "EDOXABAN"
    assert strip_salt_name("CANGRELOR") == "CANGRELOR"


def test_build_queries_uses_base_brand_synonyms_and_tiab() -> None:
    agent = LiteratureAgent(ModelGateway(adapter=FakeAdapter()))
    qs = agent.build_queries(
        "PANOBINOSTAT LACTATE",
        "plasma cell myeloma",
        drug_synonyms=["Farydak"],
        event_synonyms=["multiple myeloma"],
    )
    assert len(qs) == 1
    q = qs[0]
    assert '"PANOBINOSTAT"[tiab]' in q
    assert '"Farydak"[tiab]' in q
    assert '"multiple myeloma"[tiab]' in q
