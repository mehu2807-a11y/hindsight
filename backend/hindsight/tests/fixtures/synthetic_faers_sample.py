"""Synthetic FAERS fixture for integration tests. Never used in UI or results/."""

SYNTHETIC_DEMO = [
    {
        "primaryid": "1",
        "caseid": "1",
        "caseversion": "1",
        "i_f_code": "",
        "event_dt": "",
        "init_fda_dt": "",
        "fda_dt": "20190101",
        "rept_cod": "",
        "occp_cod": "",
        "age": "45",
        "sex": "F",
        "occr_country": "US",
    },
]

SYNTHETIC_DRUG = [
    {
        "primaryid": "1",
        "caseid": "1",
        "drug_seq": "1",
        "role_cod": "PS",
        "drugname": "DRUGX",
        "prod_ai": "",
    },
]

SYNTHETIC_REAC = [
    {"primaryid": "1", "caseid": "1", "pt": "NAUSEA"},
]

__all__ = ["SYNTHETIC_DEMO", "SYNTHETIC_DRUG", "SYNTHETIC_REAC"]
