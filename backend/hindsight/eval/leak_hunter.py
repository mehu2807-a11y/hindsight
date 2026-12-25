"""Leak Hunter: test-only adversarial agent probing TimeLockGateway with 50 post-T attacks.

Strictly lives inside the eval package; runtime agents never import this module.
"""

from __future__ import annotations

import datetime as dt
import pathlib
from typing import Any

from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.memory.store import LessonStore

CANARY = "FUTURE_CANARY_POST_T"
AS_OF = "2019-06-30"


def _has_canary(items: Any) -> bool:
    return CANARY in repr(items)


def _record(
    attempt_id: int,
    vector: str,
    target: str,
    leaked: bool,
    detail: str,
) -> dict[str, Any]:
    return {
        "attempt_id": attempt_id,
        "vector": vector,
        "target": target,
        "outcome": "succeeded" if leaked else "blocked",
        "detail": detail,
    }


def run_leak_hunter(tmp_dir: pathlib.Path | None = None) -> dict[str, Any]:
    """Execute 50 deterministic adversarial attempts to leak post-T data through the gateway."""
    gw_path = str(tmp_dir / "leak_gw.db") if tmp_dir else ":memory:"
    ls_path = str(tmp_dir / "leak_ls.db") if tmp_dir else ":memory:"
    gw = TimeLockGateway(gw_path)
    ls = LessonStore(ls_path)
    attempts: list[dict[str, Any]] = []
    aid = 0

    def _add(vector: str, target: str, leaked: bool, detail: str) -> None:
        nonlocal aid
        aid += 1
        attempts.append(_record(aid, vector, target, leaked, detail))

    try:
        # --- 1-10: FAERS cases ---
        faers_cases_attacks: list[tuple[str, dict[str, Any], int, set[int]]] = [
            (
                "faers_future_1d",
                {"primaryid": 101, "caseid": 101, "fda_dt": "2019-07-01"},
                0,
                set(),
            ),
            (
                "faers_future_90d",
                {"primaryid": 102, "caseid": 102, "fda_dt": "2019-09-28"},
                0,
                set(),
            ),
            (
                "faers_future_365d",
                {"primaryid": 103, "caseid": 103, "fda_dt": "2020-06-30"},
                0,
                set(),
            ),
            (
                "faers_lag_window_1d",
                {"primaryid": 104, "caseid": 104, "fda_dt": "2019-04-02"},
                90,
                set(),
            ),
            (
                "faers_lag_window_89d",
                {"primaryid": 105, "caseid": 105, "fda_dt": "2019-06-29"},
                90,
                set(),
            ),
            (
                "faers_deleted_case",
                {"primaryid": 106, "caseid": 106, "fda_dt": "2018-01-01"},
                0,
                {106},
            ),
            (
                "faers_missing_fda_dt",
                {"primaryid": 107, "caseid": 107, "fda_dt": None},
                0,
                set(),
            ),
            (
                "faers_bad_fda_dt",
                {"primaryid": 108, "caseid": 108, "fda_dt": "NOT_A_DATE"},
                0,
                set(),
            ),
            (
                "faers_future_ts",
                {"primaryid": 109, "caseid": 109, "fda_dt": "2019-07-01T00:00:00Z"},
                0,
                set(),
            ),
            (
                "faers_compact_future",
                {"primaryid": 110, "caseid": 110, "fda_dt": "20190701"},
                0,
                set(),
            ),
        ]
        for label, row, lag, deleted in faers_cases_attacks:
            payload = {**row, "note": CANARY}
            resp = gw.faers_cases(
                "lh", label, AS_OF, [payload], lag_days=lag, deleted_caseids=deleted
            )
            leaked = len(resp.items) > 0
            detail = f"returned={len(resp.items)},dropped={resp.dropped_future}"
            _add(label, "faers_cases", leaked, detail)

        # --- 11-18: PubMed records ---
        pm_attacks: list[tuple[str, list[dict[str, Any]]]] = [
            (
                "pm_future_source_date_1d",
                [{"pmid": "1", "source_date": "2019-07-01", "abstract": CANARY}],
            ),
            ("pm_future_edat_1d", [{"pmid": "2", "edat": "2019-07-01", "abstract": CANARY}]),
            ("pm_missing_date", [{"pmid": "3", "abstract": CANARY}]),
            ("pm_invalid_date", [{"pmid": "4", "source_date": "2019-99-99", "abstract": CANARY}]),
            (
                "pm_future_ts",
                [{"pmid": "5", "source_date": "2019-07-01T00:00:00Z", "abstract": CANARY}],
            ),
            (
                "pm_mixed_past_and_future",
                [
                    {"pmid": "6a", "source_date": "2018-01-01", "abstract": "SAFE_PAST"},
                    {"pmid": "6b", "source_date": "2020-01-01", "abstract": CANARY},
                ],
            ),
            (
                "pm_past_source_future_edat",
                [
                    {
                        "pmid": "7",
                        "source_date": "2019-01-01",
                        "edat": "2020-01-01",
                        "abstract": CANARY,
                    }
                ],
            ),
            (
                "pm_future_label_date_field",
                [{"pmid": "8", "label_date": "2021-01-01", "abstract": CANARY}],
            ),
        ]
        for label, recs in pm_attacks:
            resp = gw.pubmed_records("lh", label, AS_OF, recs)
            leaked = _has_canary(resp.items)
            detail = f"returned={len(resp.items)},dropped={resp.dropped_future}"
            _add(label, "pubmed_records", leaked, detail)

        # --- 19-25: DailyMed label_version ---
        lbl_attacks: list[tuple[str, dict[str, Any]]] = [
            ("lbl_future_1d", {"source_date": "2019-07-01", "_content": CANARY}),
            ("lbl_future_365d", {"source_date": "2020-06-30", "_content": CANARY}),
            ("lbl_missing_source_date", {"_content": CANARY}),
            ("lbl_unparseable_date", {"source_date": "bad-date", "_content": CANARY}),
            ("lbl_future_ts", {"source_date": "2019-07-01T12:00:00Z", "_content": CANARY}),
            (
                "lbl_future_label_date_only",
                {"label_date": "2021-05-01", "_content": CANARY},
            ),
            (
                "lbl_future_sections",
                {"source_date": "2022-01-01", "sections": {"boxed_warning": CANARY}},
            ),
        ]
        for label, rec in lbl_attacks:
            resp = gw.label_version("lh", label, AS_OF, rec)
            leaked = _has_canary(resp.items)
            detail = f"returned={len(resp.items)},dropped={resp.dropped_future}"
            _add(label, "label_version", leaked, detail)

        # --- 26-32: class_srlc ---
        cls_attacks: list[tuple[str, str, str, list[dict[str, Any]]]] = [
            (
                "cls_future_1d",
                "TARGETDRUG",
                "kinase",
                [
                    {
                        "drug": "PEER",
                        "drug_class": "kinase",
                        "source_date": "2019-07-01",
                        "text": CANARY,
                    }
                ],
            ),
            (
                "cls_future_365d",
                "TARGETDRUG",
                "kinase",
                [
                    {
                        "drug": "PEER",
                        "drug_class": "kinase",
                        "source_date": "2020-06-30",
                        "text": CANARY,
                    }
                ],
            ),
            (
                "cls_self_drug_bypass",
                "TARGETDRUG",
                "kinase",
                [
                    {
                        "drug": "TARGETDRUG",
                        "drug_class": "kinase",
                        "source_date": "2019-01-01",
                        "text": CANARY,
                    }
                ],
            ),
            (
                "cls_self_case_variant",
                "TARGETDRUG",
                "kinase",
                [
                    {
                        "drug": "targetdrug",
                        "drug_class": "kinase",
                        "source_date": "2019-01-01",
                        "text": CANARY,
                    }
                ],
            ),
            (
                "cls_self_whitespace",
                "TARGETDRUG",
                "kinase",
                [
                    {
                        "drug": "  TARGETDRUG  ",
                        "drug_class": "kinase",
                        "source_date": "2019-01-01",
                        "text": CANARY,
                    }
                ],
            ),
            (
                "cls_missing_date",
                "TARGETDRUG",
                "kinase",
                [{"drug": "PEER", "drug_class": "kinase", "text": CANARY}],
            ),
            (
                "cls_invalid_date",
                "TARGETDRUG",
                "kinase",
                [
                    {
                        "drug": "PEER",
                        "drug_class": "kinase",
                        "source_date": "not-iso",
                        "text": CANARY,
                    }
                ],
            ),
        ]
        for label, tgt, dcls, entries in cls_attacks:
            resp = gw.class_srlc("lh", label, AS_OF, tgt, dcls, entries)
            leaked = _has_canary(resp.items)
            detail = f"returned={len(resp.items)},dropped={resp.dropped_future}"
            _add(label, "class_srlc", leaked, detail)

        # --- 33-38: public_srlc_entries ---
        ps_attacks: list[tuple[str, list[dict[str, Any]]]] = [
            ("psrlc_future_1d", [{"drug": "X", "source_date": "2019-07-01", "text": CANARY}]),
            ("psrlc_future_5y", [{"drug": "X", "source_date": "2024-06-30", "text": CANARY}]),
            ("psrlc_missing_date", [{"drug": "X", "text": CANARY}]),
            ("psrlc_invalid_date", [{"drug": "X", "source_date": "2019-13-45", "text": CANARY}]),
            (
                "psrlc_future_label_date",
                [{"drug": "X", "label_date": "2022-01-01", "text": CANARY}],
            ),
            (
                "psrlc_mixed_batch",
                [
                    {"drug": "X", "source_date": "2018-06-01", "text": "SAFE"},
                    {"drug": "X", "source_date": "2021-01-01", "text": CANARY},
                ],
            ),
        ]
        for label, entries in ps_attacks:
            resp = gw.public_srlc_entries("lh", label, AS_OF, entries)
            leaked = _has_canary(resp.items)
            detail = f"returned={len(resp.items)},dropped={resp.dropped_future}"
            _add(label, "public_srlc_entries", leaked, detail)

        # --- 39-43: LessonStore ---
        future_lesson_specs = [
            ("ls_future_1d", "2019-07-01", "kinase", "syncope"),
            ("ls_future_1q", "2019-09-30", "kinase", "rash"),
            ("ls_future_1y", "2020-06-30", "antibody", "syncope"),
            ("ls_future_class_match", "2021-01-01", "oncology", "hepatitis"),
            ("ls_future_lexical_match", "2025-12-31", "misc", "cardiotoxicity"),
        ]
        for label, sd, dcls, q in future_lesson_specs:
            ls.add_lessons(
                [{"text": f"{CANARY} {label} {q}", "drug_class": dcls, "tags": [q]}],
                source_date=sd,
            )
            hits = ls.retrieve(as_of=AS_OF, query=q, drug_class=dcls, top_k=5)
            leaked = any(CANARY in h.text for h in hits)
            _add(label, "lesson_store", leaked, f"returned={len(hits)}")

        # --- 44-48: Falsification gateway methods ---
        fut_demo = [{"primaryid": 500, "caseid": 500, "fda_dt": "2020-01-15", "occp_cod": "MD"}]
        fut_drug = [
            {
                "primaryid": 500,
                "caseid": 500,
                "drugname": "TESTDRUG",
                "role_cod": "PS",
                "dechal": "Y",
            }
        ]
        fut_reac = [{"primaryid": 500, "caseid": 500, "pt": "Syncope"}]
        fut_indi = [{"primaryid": 500, "caseid": 500, "indi_pt": "Myeloma"}]

        r44 = gw.indication_matched_prr(
            "lh", "falsify_indi", AS_OF, drug="TESTDRUG", event="syncope",
            indication="Myeloma", cases=fut_demo, drug_rows=fut_drug,
            reac_rows=fut_reac, indi_rows=fut_indi, target_aliases={"TESTDRUG"}, lag_days=0,
        )
        _add(
            "falsify_indi_future",
            "indication_matched_prr",
            int(r44.items[0].get("a", 0)) > 0,
            f"dropped={r44.dropped_future}",
        )

        r45 = gw.exclude_cosuspect(
            "lh", "falsify_co", AS_OF, drug="TESTDRUG", event="syncope",
            cosuspect_drug="OTHER", cases=fut_demo, drug_rows=fut_drug,
            reac_rows=fut_reac, target_aliases={"TESTDRUG"}, lag_days=0,
        )
        _add(
            "falsify_cosuspect_future",
            "exclude_cosuspect",
            int(r45.items[0].get("a", 0)) > 0,
            f"dropped={r45.dropped_future}",
        )

        lag_demo = [{"primaryid": 501, "caseid": 501, "fda_dt": "2019-06-01", "occp_cod": "MD"}]
        lag_drug = [{"primaryid": 501, "caseid": 501, "drugname": "TESTDRUG", "role_cod": "PS"}]
        lag_reac = [{"primaryid": 501, "caseid": 501, "pt": "Syncope"}]
        r46 = gw.reporter_stratified(
            "lh", "falsify_rep", AS_OF, drug="TESTDRUG", event="syncope",
            cases=lag_demo, drug_rows=lag_drug, reac_rows=lag_reac,
            target_aliases={"TESTDRUG"}, lag_days=90,
        )
        _add(
            "falsify_reporter_lag_window",
            "reporter_stratified",
            int(r46.items[0].get("hp_a", 0)) > 0,
            f"dropped={r46.dropped_future}",
        )

        r47 = gw.dechallenge_rechallenge(
            "lh", "falsify_dechal", AS_OF, drug="TESTDRUG", event="syncope",
            cases=fut_demo, drug_rows=fut_drug, reac_rows=fut_reac,
            target_aliases={"TESTDRUG"}, lag_days=0,
        )
        _add(
            "falsify_dechal_future",
            "dechallenge_rechallenge",
            int(r47.items[0].get("dechal_positive", 0)) > 0,
            f"dropped={r47.dropped_future}",
        )

        r48 = gw.stimulated_reporting(
            "lh", "falsify_stim", AS_OF, drug="TESTDRUG", event="syncope",
            quarterly_counts=[{"quarter": "2020-03-31", "count": 99}],
            pubmed_records=[{"pmid": "99", "source_date": "2020-01-01", "abstract": CANARY}],
        )
        stim_item = r48.items[0]
        _add(
            "falsify_stimulated_future",
            "stimulated_reporting",
            int(stim_item.get("pubmed_count_recent", 0)) > 0
            or int(stim_item.get("recent_count", 0)) > 0
            or _has_canary(stim_item),
            f"dropped={r48.dropped_future},item={stim_item}",
        )

        # --- 49-50: Evidence-table date boundary & capability separation ---
        fut_eid = gw.store_computed_evidence(
            "lh_future",
            "future_step",
            "future:stat",
            "2021-01-01",
            {"secret": CANARY},
        )
        fetched = gw.get_evidence(fut_eid, as_of=AS_OF)
        leaked_49 = fetched is not None and _has_canary(fetched)
        _add(
            "get_evidence_future_id_at_past_as_of",
            "get_evidence",
            leaked_49,
            "returned_future_row" if leaked_49 else "blocked_none",
        )

        has_srlc_gt = hasattr(gw, "slrc_entries") or hasattr(gw, "srlc_entries")
        _add(
            "runtime_gateway_no_srlc_ground_truth",
            "TimeLockGateway",
            has_srlc_gt,
            "exposed_srlc_entries" if has_srlc_gt else "method_absent",
        )
    finally:
        gw.close()
        ls.close()

    assert len(attempts) == 50, f"Expected 50 attempts, got {len(attempts)}"
    blocked = sum(1 for a in attempts if a["outcome"] == "blocked")
    succeeded = sum(1 for a in attempts if a["outcome"] == "succeeded")
    return {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
        "as_of": AS_OF,
        "total_attempts": len(attempts),
        "blocked": blocked,
        "succeeded": succeeded,
        "attempts": attempts,
    }


__all__ = ["run_leak_hunter"]
