"""Hypothesis property test and B3FM walk-forward test for time-locked memory."""

from __future__ import annotations

import datetime as dt
import pathlib

from hypothesis import given, settings
from hypothesis import strategies as st
from sqlalchemy import create_engine

from hindsight.agents.retrospective import RetrospectiveAgent
from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.llm.adapters import FakeAdapter
from hindsight.llm.cache import ResponseCache
from hindsight.llm.gateway import ModelGateway
from hindsight.memory.store import LessonStore
from hindsight.orchestrator.journal import StepJournal
from hindsight.orchestrator.workflows import ReplayConfig, Workflow


@given(
    dates=st.lists(
        st.dates(min_value=dt.date(2016, 1, 1), max_value=dt.date(2025, 12, 31)),
        min_size=1,
        max_size=15,
    ),
    cutoff=st.dates(min_value=dt.date(2016, 1, 1), max_value=dt.date(2025, 12, 31)),
    top_k=st.integers(min_value=1, max_value=5),
)
@settings(max_examples=200)
def test_no_lesson_after_as_of_is_ever_returned(
    dates: list[dt.date], cutoff: dt.date, top_k: int
) -> None:
    store = LessonStore(":memory:")
    for idx, d in enumerate(dates):
        store.add_lessons(
            [{"text": f"Lesson {idx} about hepatic safety events", "drug_class": "kinase"}],
            source_date=d,
        )
    retrieved = store.retrieve(
        as_of=cutoff, query="hepatic safety", drug_class="kinase", top_k=top_k
    )
    assert len(retrieved) <= top_k
    for lesson in retrieved:
        assert dt.date.fromisoformat(lesson.source_date) <= cutoff
    store.close()


def test_b3fm_retrospective_reads_only_public_srlc_up_to_t(tmp_path: pathlib.Path) -> None:
    store = LessonStore(str(tmp_path / "lessons.db"))
    gw = TimeLockGateway(str(tmp_path / "gw.db"))
    adapter = FakeAdapter(
        outputs={
            "Public SrLC": {
                "lessons": [
                    {
                        "text": "Check hepatic events closely in kinase inhibitors.",
                        "drug_class": "kinase",
                        "tags": ["hepatic"],
                        "evidence_ids": [],
                    }
                ]
            }
        }
    )
    retro = RetrospectiveAgent(ModelGateway(adapter=adapter, cache=ResponseCache(tmp_path / "c1")))
    srlc_feed = [
        {
            "drug": "DRUG_OLD",
            "event": "hepatotoxicity",
            "source_date": "2017-03-01",
            "drug_class": "kinase",
        },
        {
            "drug": "DRUG_FUTURE",
            "event": "pancreatitis",
            "source_date": "2020-05-01",
            "drug_class": "kinase",
        },
    ]
    prior = [
        {
            "drug": "DRUG_OLD",
            "event": "hepatotoxicity",
            "as_of": "2016-12-31",
            "decision": "DISMISS",
        }
    ]
    written = retro.reflect_and_store(
        gateway=gw,
        lesson_store=store,
        run_id="r_mem",
        as_of="2018-06-30",
        public_srlc_entries=srlc_feed,
        prior_dossiers=prior,
    )
    assert len(written) == 1
    assert written[0].source_date == "2018-06-30"
    # Future date dropped by gateway
    assert gw.audit_for_run("r_mem")[0]["items_dropped"] == 1
    # Nothing available before 2018-06-30
    assert store.retrieve(as_of="2018-03-31", query="hepatic") == []
    # Available at or after 2018-06-30
    assert len(store.retrieve(as_of="2018-09-30", query="hepatic")) == 1

    # Smoke B3FM Workflow integration
    journal = StepJournal(
        create_engine(f"sqlite:///{tmp_path / 'j.db'}", connect_args={"check_same_thread": False})
    )
    wf = Workflow(
        gateway=gw,
        model_gateway=ModelGateway(adapter=adapter, cache=ResponseCache(tmp_path / "c2")),
        journal=journal,
        lesson_store=store,
    )
    res = wf.replay(
        ReplayConfig(drug_set=["DRUGX"], T="2018-09-30", arm="B3FM", lag_days=0),
        faers_bundle={"demo": [], "drug": [], "reac": []},
        public_srlc_entries=srlc_feed,
        prior_dossiers=prior,
    )
    assert res["arm"] == "B3FM"
    assert res["lessons_written"] == 1
    store.close()
    gw.close()
