"""End-to-end test for thin DAG-driven SQL-walled replay_dag(view=AsOfView)."""

from __future__ import annotations

from hindsight.pipeline.runner import replay_dag
from hindsight.timelock.view import AsOfView


def _make_view() -> AsOfView:
    return AsOfView.from_records(
        as_of="2019-06-30",
        lag_days=30,
        demo=[
            {"primaryid": 1, "caseid": 1, "caseversion": 1, "fda_dt": "2019-01-10"},
            {"primaryid": 2, "caseid": 2, "caseversion": 1, "fda_dt": "2019-01-12"},
            {"primaryid": 3, "caseid": 3, "caseversion": 1, "fda_dt": "2019-06-20"},
        ],
        drug=[
            {"primaryid": 1, "caseid": 1, "drugname": "TESTDRUG", "role_cod": "PS"},
            {"primaryid": 2, "caseid": 2, "drugname": "OTHERDRUG", "role_cod": "PS"},
            {"primaryid": 3, "caseid": 3, "drugname": "TESTDRUG", "role_cod": "PS"},
        ],
        reac=[
            {"primaryid": 1, "caseid": 1, "pt": "Syncope"},
            {"primaryid": 2, "caseid": 2, "pt": "Nausea"},
            {"primaryid": 3, "caseid": 3, "pt": "FUTURE_PT"},
        ],
    )


def test_replay_dag_b1_is_deterministic_sql_walled_and_zero_llm() -> None:
    v1 = _make_view()
    v2 = _make_view()
    try:
        r1 = replay_dag(
            view=v1, drug_set=["TESTDRUG"], arm="B1", config_sha256="cfg_fixed", run_id="r1"
        )
        r2 = replay_dag(
            view=v2, drug_set=["TESTDRUG"], arm="B1", config_sha256="cfg_fixed", run_id="r2"
        )
        assert r1["llm_calls"] == 0
        assert r2["llm_calls"] == 0
        assert r1["dropped_future_second_line"] == 0
        assert r2["dropped_future_second_line"] == 0
        assert r1["merkle_root"] == r2["merkle_root"]
        assert "FUTURE_PT" not in repr(r1)
        assert len(r1["receipts"]) == 3
    finally:
        v1.close()
        v2.close()
