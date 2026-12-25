"""Hand-computed 2x2 examples, independent cross-check, zero-cell rules, batch speed, profiler."""

from __future__ import annotations

import math
import time

from hindsight.profiler.features import compute as compute_profile
from hindsight.stats.batch import compute_cohort_signals
from hindsight.stats.disproportionality import chi2_yates, ic_bcpnn, prr, ror, signal_rules
from hindsight.stats.independent import (
    independent_chi2_yates,
    independent_ic_exact_gamma,
    independent_prr,
    independent_ror,
)
from hindsight.stats.timeseries import poisson_cusum_spike


def test_prr_hand_computed() -> None:
    # Example: a=10, b=90 (drug total 100), c=5, d=995 (other total 1000)
    res = prr(10, 90, 5, 995)
    assert res["prr"] is not None
    assert abs(res["prr"] - 20.0) < 1e-9
    expected_se = math.sqrt(1 / 10 - 1 / 100 + 1 / 5 - 1 / 1000)
    assert res["prr_se"] is not None
    assert abs(res["prr_se"] - expected_se) < 1e-9


def test_zero_cell_rules() -> None:
    assert prr(0, 100, 0, 1000)["prr"] is None
    # a=0 with c>0 -> PRR=0.0 without ValueError on log(0)
    z = prr(0, 100, 5, 995)
    assert z["prr"] == 0.0
    assert z["ci_lower"] is None
    assert ror(10, 0, 5, 995)["ror"] is None
    assert ror(0, 100, 5, 995)["ror"] == 0.0
    assert chi2_yates(0, 0, 0, 0) is None
    assert chi2_yates(5, 0, 5, 0) is None
    assert ic_bcpnn(0, 0, 0, 0)["ic"] is None


def test_ror_and_chi2_match_independent_implementation() -> None:
    # Evans et al. (2001) & van Puijenbroek et al. (2002) cross-check over varied tables
    for a, b, c, d in [
        (10, 90, 5, 995),
        (25, 475, 40, 9460),
        (3, 12, 8, 9977),
        (50, 150, 100, 9700),
    ]:
        p1 = prr(a, b, c, d)["prr"]
        p2 = independent_prr(a, b, c, d)
        assert p1 is not None and p2 is not None
        assert abs(p1 - p2) < 1e-12

        r1 = ror(a, b, c, d)["ror"]
        r2 = independent_ror(a, b, c, d)
        assert r1 is not None and r2 is not None
        assert abs(r1 - r2) < 1e-12

        x1 = chi2_yates(a, b, c, d)
        x2 = independent_chi2_yates(a, b, c, d)
        assert x1 is not None and x2 is not None
        assert abs(x1 - x2) < 1e-9

        ic_approx = ic_bcpnn(a, b, c, d)
        ic_exact = independent_ic_exact_gamma(a, b, c, d)
        assert ic_approx["ic"] is not None and ic_exact["ic"] is not None
        assert abs(ic_approx["ic"] - ic_exact["ic"]) < 1e-12
        # Norén (2013) closed-form IC025 tracks exact Gamma 2.5% quantile (~0.2 bits, a >= 3)
        assert abs((ic_approx["ic025"] or 0.0) - (ic_exact["ic025_exact"] or 0.0)) < 0.25


def test_signal_rules() -> None:
    res = signal_rules(10, 90, 5, 995)
    assert res["evans"] is True
    assert res["ic025_rule"] is True


def test_batch_cohort_speed_and_profiler_features() -> None:
    # 69 cohort drugs across 2,000 cases should compute in well under 60s (typically <0.5s)
    cohort = [f"DRUG_{i:02d}" for i in range(69)]
    cases = [
        {
            "primaryid": i,
            "caseid": i,
            "fda_dt": "20190101",
            "age": "55",
            "sex": "F",
            "occr_country": "US",
            "occp_cod": "MD",
        }
        for i in range(2000)
    ]
    drugs = [
        {
            "primaryid": i,
            "caseid": i,
            "role_cod": "PS",
            "prod_ai": cohort[i % 69],
            "drugname": cohort[i % 69],
        }
        for i in range(2000)
    ]
    reacs = [{"primaryid": i, "caseid": i, "pt": f"event_{i % 20}"} for i in range(2000)]

    t0 = time.perf_counter()
    sigs = compute_cohort_signals("2019-12-31", cases, drugs, reacs, cohort_drugs=cohort)
    elapsed = time.perf_counter() - t0
    assert elapsed < 5.0
    assert len(sigs) == 69

    # Profiler: OUTC populated, co-suspect PRR, duplicate PT-set clusters
    prof = compute_profile(
        drug="DRUG_00",
        event="event_0",
        as_of="2019-12-31",
        cases=[
            {
                "caseid": 1,
                "primaryid": 1,
                "fda_dt": "20190101",
                "event_dt": "20190101",
                "age": "55",
                "sex": "F",
                "occr_country": "US",
                "occp_cod": "MD",
            },
            {
                "caseid": 2,
                "primaryid": 2,
                "fda_dt": "20190101",
                "event_dt": "20190101",
                "age": "55",
                "sex": "F",
                "occr_country": "US",
                "occp_cod": "MD",
            },
        ],
        drugs_by_case={
            1: [
                {"role_cod": "PS", "prod_ai": "DRUG_00"},
                {"role_cod": "SS", "prod_ai": "OTHER_DRUG"},
            ],
            2: [{"role_cod": "PS", "prod_ai": "DRUG_00"}],
        },
        indications_by_case={1: [{"indi_pt": "event_0"}], 2: []},
        sources_by_case={1: [{"rpsr_cod": "LIT"}]},
        outcomes_by_case={1: [{"outc_cod": "HO"}], 2: [{"outc_cod": "DE"}]},
        reactions_by_case={1: [{"pt": "event_0"}], 2: [{"pt": "event_0"}]},
        drug_marginals={"OTHER_DRUG": 10},
        event_total_cases=20,
        total_as_of_cases=1000,
        co_suspect_event_counts={"OTHER_DRUG": 5},
    )
    assert prof["serious_outcomes"] == {"HO": 1, "DE": 1}
    assert prof["duplicate_clusters"] == 1
    assert prof["indication_overlap"] == 0.5
    assert prof["top_co_suspects"][0]["prr_for_event"] is not None
    assert poisson_cusum_spike([1, 1, 1, 20]) is True

    # Word-boundary alias matching: IRON must not false-match AMIODARONE, but IBRANCE -> PALBOCICLIB
    alias_sigs = compute_cohort_signals(
        "2019-12-31",
        cases=[
            {"primaryid": 1, "caseid": 1, "fda_dt": "20190101"},
            {"primaryid": 2, "caseid": 2, "fda_dt": "20190101"},
            {"primaryid": 3, "caseid": 3, "fda_dt": "20190101"},
        ],
        drug_rows=[
            {"primaryid": 1, "caseid": 1, "role_cod": "PS", "drugname": "IBRANCE"},
            {"primaryid": 2, "caseid": 2, "role_cod": "PS", "drugname": "AMIODARONE"},
            {"primaryid": 3, "caseid": 3, "role_cod": "PS", "drugname": "IRON TABLET"},
        ],
        reac_rows=[
            {"primaryid": 1, "caseid": 1, "pt": "neutropenia"},
            {"primaryid": 2, "caseid": 2, "pt": "neutropenia"},
            {"primaryid": 3, "caseid": 3, "pt": "nausea"},
        ],
        cohort_drugs=["PALBOCICLIB", "IRON"],
        aliases={"PALBOCICLIB": {"IBRANCE"}, "IRON": {"IRON"}},
    )
    assert len(alias_sigs["PALBOCICLIB"]) == 1
    assert alias_sigs["PALBOCICLIB"][0]["counts"]["a"] == 1
    assert [s["event"] for s in alias_sigs["IRON"]] == ["nausea"]
