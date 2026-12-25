"""SQL wall test: plant future-dated rows in every table and verify zero leakage."""

from __future__ import annotations

from hindsight.timelock.view import AsOfView

CANARY = "FUTURE_CANARY_SQL_WALL"


def test_sql_as_of_wall_blocks_future_rows_in_every_table() -> None:
    view = AsOfView.from_records(
        as_of="2019-06-30",
        lag_days=30,  # cutoff = 2019-05-31
        demo=[
            {"primaryid": 1, "caseid": 1, "caseversion": 1, "fda_dt": "2019-01-10", "tag": "PAST"},
            {"primaryid": 2, "caseid": 2, "caseversion": 1, "fda_dt": "2019-06-15", "tag": CANARY},
            {"primaryid": 3, "caseid": 3, "caseversion": 1, "fda_dt": "2020-01-01", "tag": CANARY},
            {"primaryid": 4, "caseid": 4, "caseversion": 1, "fda_dt": "2018-05-01", "tag": "DEL"},
        ],
        deleted=[{"caseid": 4}],
        drug=[
            {"primaryid": 1, "caseid": 1, "drugname": "DRUGA", "role_cod": "PS"},
            {"primaryid": 2, "caseid": 2, "drugname": CANARY, "role_cod": "PS"},
            {"primaryid": 3, "caseid": 3, "drugname": CANARY, "role_cod": "PS"},
            {"primaryid": 4, "caseid": 4, "drugname": "DEL", "role_cod": "PS"},
        ],
        reac=[
            {"primaryid": 1, "caseid": 1, "pt": "Syncope"},
            {"primaryid": 2, "caseid": 2, "pt": CANARY},
            {"primaryid": 3, "caseid": 3, "pt": CANARY},
        ],
        outc=[
            {"primaryid": 1, "caseid": 1, "outc_cod": "HO"},
            {"primaryid": 3, "caseid": 3, "outc_cod": CANARY},
        ],
        indi=[
            {"primaryid": 1, "caseid": 1, "indi_pt": "Hypertension"},
            {"primaryid": 3, "caseid": 3, "indi_pt": CANARY},
        ],
        rpsr=[
            {"primaryid": 1, "caseid": 1, "rpsr_cod": "HP"},
            {"primaryid": 3, "caseid": 3, "rpsr_cod": CANARY},
        ],
        ther=[
            {"primaryid": 1, "caseid": 1, "dur": 10},
            {"primaryid": 3, "caseid": 3, "dur": 999, "note": CANARY},
        ],
        labels=[
            {
                "drug": "DRUGA",
                "effective_date": "2018-08-01",
                "_content": "SAFE_LABEL_2018",
            },
            {
                "drug": "DRUGA",
                "effective_date": "2019-07-01",
                "_content": CANARY,
            },
        ],
        pubmed=[
            {"drug": "DRUGA", "event": "syncope", "edat": "2019-03-01", "abstract": "SAFE_PM"},
            {"drug": "DRUGA", "event": "syncope", "edat": "2019-07-01", "abstract": CANARY},
            {"drug": "DRUGA", "event": "syncope", "edat": "2021-01-01", "abstract": CANARY},
        ],
    )
    try:
        assert view.cutoff_date == "2019-05-31"
        outputs = [
            view.cases(),
            view.drug(),
            view.reactions(),
            view.outcomes(),
            view.indications(),
            view.sources(),
            view.ther(),
            view.label("DRUGA"),
            view.pubmed("DRUGA", "syncope"),
        ]
        assert [c["primaryid"] for c in outputs[0]] == [1]  # type: ignore[index]
        assert len(outputs[1]) == 1  # type: ignore[arg-type]
        assert len(outputs[2]) == 1  # type: ignore[arg-type]
        assert len(outputs[3]) == 1  # type: ignore[arg-type]
        assert len(outputs[4]) == 1  # type: ignore[arg-type]
        assert len(outputs[5]) == 1  # type: ignore[arg-type]
        assert len(outputs[6]) == 1  # type: ignore[arg-type]
        assert outputs[7]["_content"] == "SAFE_LABEL_2018"  # type: ignore[index]
        assert len(outputs[8]) == 1  # type: ignore[arg-type]
        assert CANARY not in repr(outputs)
        assert view.dropped_future_second_line == 0
    finally:
        view.close()
