"""Deterministic falsification tests executed by Skeptic/Advocate via TimeLockGateway.

All 7 tests operate strictly on time-locked as-of records (caller and gateway enforce
fda_dt <= T - lag_days and edat <= T) and return JSON-serializable dicts suitable for
SHA-256 content-addressed evidence storage and Verifier numeric checking.
"""

from __future__ import annotations

import datetime as dt
import math
from typing import Any

from hindsight.data.faers.dedupe import parse_fda_dt
from hindsight.data.faers.normalize import normalize_drug_text, normalize_pt
from hindsight.stats.disproportionality import compute_all_stats

VALID_FALSIFICATION_TESTS: tuple[str, ...] = (
    "indication_matched_prr",
    "exclude_cosuspect",
    "reporter_stratified",
    "dechallenge_rechallenge",
    "time_to_onset",
    "duplicate_robust",
    "stimulated_reporting",
)

HEALTH_PROFESSIONAL_CODES: frozenset[str] = frozenset({"MD", "PH", "OT", "HP", "RN", "DO", "DPM"})
CONSUMER_CODES: frozenset[str] = frozenset({"CN", "LW", "CON"})


def _parse_strict_date(val: Any) -> dt.date | None:
    if val is None:
        return None
    s = str(val).strip()
    if len(s) == 8 and s.isdigit():
        return parse_fda_dt(s)
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        try:
            return dt.date.fromisoformat(s[:10])
        except ValueError:
            return None
    return None


def _percentile(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = (len(sorted_vals) - 1) * p
    lo = int(idx)
    hi = min(len(sorted_vals) - 1, lo + 1)
    return sorted_vals[lo] * (1.0 - (idx - lo)) + sorted_vals[hi] * (idx - lo)


def fit_weibull_mle(durations_days: list[float]) -> tuple[float | None, float | None]:
    """Fit 2-parameter Weibull shape k and scale lambda by exact MLE via bisection.

    Shifts exact zero-day onsets by 0.5 days (standard continuity correction) so ln(x)
    remains finite while keeping early-onset clustering intact.
    """
    pos = [x if x > 0.0 else 0.5 for x in durations_days if x >= 0.0]
    n = len(pos)
    if n < 2:
        return None, None
    logs = [math.log(x) for x in pos]
    mean_log = sum(logs) / n
    if max(logs) - min(logs) < 1e-12:
        return None, round(pos[0], 4)

    def _score(k: float) -> float:
        sum_xk = 0.0
        sum_xk_lnx = 0.0
        for _x, lx in zip(pos, logs, strict=False):
            # Stabilize exponent relative to max(logs)
            shifted = k * (lx - max_log)
            xk = math.exp(max(-700.0, min(700.0, shifted)))
            sum_xk += xk
            sum_xk_lnx += xk * lx
        return (1.0 / k) + mean_log - (sum_xk_lnx / sum_xk)

    max_log = max(logs)
    lo, hi = 0.05, 20.0
    s_lo, s_hi = _score(lo), _score(hi)
    while s_lo < 0.0 and lo > 1e-4:
        lo /= 2.0
        s_lo = _score(lo)
    while s_hi > 0.0 and hi < 200.0:
        hi *= 2.0
        s_hi = _score(hi)
    if s_lo < 0.0 or s_hi > 0.0:
        return None, None

    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if _score(mid) > 0.0:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-9:
            break
    k_hat = 0.5 * (lo + hi)
    # Scale lambda = (mean(x^k))^(1/k) computed in log space
    log_sum = math.log(sum(math.exp(k_hat * (lx - max_log)) for lx in logs)) + k_hat * max_log
    lam_hat = math.exp((log_sum - math.log(n)) / k_hat)
    return round(k_hat, 4), round(lam_hat, 4)


def _case_sets(
    cases: list[dict[str, Any]],
    drug_rows: list[dict[str, Any]],
    reac_rows: list[dict[str, Any]],
    target_aliases: set[str],
    event_norm: str,
) -> tuple[
    dict[int, dict[str, Any]],
    dict[int, set[str]],
    dict[int, set[str]],
    set[int],
    set[int],
]:
    cases_by_pid = {int(c["primaryid"]): c for c in cases if c.get("primaryid") is not None}
    drugs_by_pid: dict[int, set[str]] = {}
    for dr in drug_rows:
        pid = dr.get("primaryid")
        if pid is None or int(pid) not in cases_by_pid:
            continue
        if str(dr.get("role_cod") or "").upper() not in ("PS", "SS"):
            continue
        pai = normalize_drug_text(dr.get("prod_ai"))
        dn = normalize_drug_text(dr.get("drugname"))
        key = pai if (pai and pai in target_aliases) else (
            dn if (dn and dn in target_aliases) else (pai or dn)
        )
        if key:
            drugs_by_pid.setdefault(int(pid), set()).add(key)

    events_by_pid: dict[int, set[str]] = {}
    for rr in reac_rows:
        pid = rr.get("primaryid")
        if pid is None or int(pid) not in cases_by_pid:
            continue
        pt = normalize_pt(rr.get("pt"))
        if pt:
            events_by_pid.setdefault(int(pid), set()).add(pt)

    drug_pids = {pid for pid, ds in drugs_by_pid.items() if ds & target_aliases}
    event_pids = {pid for pid, es in events_by_pid.items() if event_norm in es}
    return cases_by_pid, drugs_by_pid, events_by_pid, drug_pids, event_pids


def _prr_from_sets(
    drug: str, event: str, as_of: str, universe: set[int], drug_pids: set[int], event_pids: set[int]
) -> dict[str, Any]:
    d_in = universe & drug_pids
    e_in = universe & event_pids
    a = len(d_in & e_in)
    b = len(d_in - e_in)
    c = len(e_in - d_in)
    d = max(0, len(universe) - a - b - c)
    return compute_all_stats(drug=drug, event=event, as_of=as_of, a=a, b=b, c=c, d=d)


def run_indication_matched_prr(
    *,
    drug: str,
    event: str,
    as_of: str,
    indication: str,
    cases: list[dict[str, Any]],
    drug_rows: list[dict[str, Any]],
    reac_rows: list[dict[str, Any]],
    indi_rows: list[dict[str, Any]],
    target_aliases: set[str],
) -> dict[str, Any]:
    d_up = drug.upper()
    ev_norm = normalize_pt(event) or event.lower()
    ind_norm = normalize_pt(indication) or indication.lower()
    cases_by_pid, _, _, drug_pids, event_pids = _case_sets(
        cases, drug_rows, reac_rows, target_aliases, ev_norm
    )
    baseline = _prr_from_sets(d_up, ev_norm, as_of, set(cases_by_pid), drug_pids, event_pids)
    ind_pids = {
        int(ir["primaryid"])
        for ir in indi_rows
        if ir.get("primaryid") is not None
        and int(ir["primaryid"]) in cases_by_pid
        and (normalize_pt(ir.get("indi_pt") or ir.get("indi_drug")) or "") == ind_norm
    }
    matched = _prr_from_sets(d_up, ev_norm, as_of, ind_pids, drug_pids, event_pids)
    m_prr = matched.get("prr")
    m_a = int(matched["counts"]["a"])
    if len(ind_pids) == 0 or m_prr is None or m_a < 3:
        status = "NOT_EVALUABLE"
        ne_reason = (
            "no_matched_indication_cases"
            if len(ind_pids) == 0
            else ("null_prr" if m_prr is None else "too_few_cases_a_lt_3")
        )
        survived: bool | None = None
    else:
        status = "EVALUABLE"
        ne_reason = None
        survived = bool(m_prr >= 2.0)
    return {
        "test_name": "indication_matched_prr",
        "status": status,
        "not_evaluable_reason": ne_reason,
        "drug": d_up,
        "event": ev_norm,
        "as_of": as_of,
        "indication": ind_norm,
        "matched_universe": len(ind_pids),
        "baseline_prr": baseline.get("prr"),
        "a": m_a,
        "b": int(matched["counts"]["b"]),
        "c": int(matched["counts"]["c"]),
        "d": int(matched["counts"]["d"]),
        "prr": m_prr,
        "ror": matched.get("ror"),
        "ic025": matched.get("ic025"),
        "survived": survived,
    }


def run_exclude_cosuspect(
    *,
    drug: str,
    event: str,
    as_of: str,
    cosuspect_drug: str,
    cases: list[dict[str, Any]],
    drug_rows: list[dict[str, Any]],
    reac_rows: list[dict[str, Any]],
    target_aliases: set[str],
) -> dict[str, Any]:
    d_up = drug.upper()
    co_up = normalize_drug_text(cosuspect_drug) or cosuspect_drug.upper()
    ev_norm = normalize_pt(event) or event.lower()
    cases_by_pid, drugs_by_pid, _, drug_pids, event_pids = _case_sets(
        cases, drug_rows, reac_rows, target_aliases, ev_norm
    )
    baseline = _prr_from_sets(d_up, ev_norm, as_of, set(cases_by_pid), drug_pids, event_pids)
    co_pids = {pid for pid, ds in drugs_by_pid.items() if co_up in ds}
    kept = set(cases_by_pid) - co_pids
    after = _prr_from_sets(d_up, ev_norm, as_of, kept, drug_pids, event_pids)
    a_val = int(after["counts"]["a"])
    p_val = after.get("prr")
    if not co_up or len(kept) == 0 or p_val is None or a_val < 3:
        status = "NOT_EVALUABLE"
        ne_reason = (
            "missing_cosuspect"
            if not co_up
            else (
                "empty_universe"
                if len(kept) == 0
                else ("null_prr" if p_val is None else "too_few_cases_a_lt_3")
            )
        )
        survived: bool | None = None
    else:
        status = "EVALUABLE"
        ne_reason = None
        survived = bool(p_val >= 2.0)
    return {
        "test_name": "exclude_cosuspect",
        "status": status,
        "not_evaluable_reason": ne_reason,
        "drug": d_up,
        "event": ev_norm,
        "as_of": as_of,
        "cosuspect_drug": co_up,
        "dropped_cases": len(co_pids),
        "baseline_prr": baseline.get("prr"),
        "a": a_val,
        "b": int(after["counts"]["b"]),
        "c": int(after["counts"]["c"]),
        "d": int(after["counts"]["d"]),
        "prr": p_val,
        "ror": after.get("ror"),
        "ic025": after.get("ic025"),
        "survived": survived,
    }


def run_reporter_stratified(
    *,
    drug: str,
    event: str,
    as_of: str,
    cases: list[dict[str, Any]],
    drug_rows: list[dict[str, Any]],
    reac_rows: list[dict[str, Any]],
    target_aliases: set[str],
) -> dict[str, Any]:
    d_up = drug.upper()
    ev_norm = normalize_pt(event) or event.lower()
    cases_by_pid, _, _, drug_pids, event_pids = _case_sets(
        cases, drug_rows, reac_rows, target_aliases, ev_norm
    )
    hp_pids = {
        pid
        for pid, c in cases_by_pid.items()
        if str(c.get("occp_cod") or "").strip().upper() in HEALTH_PROFESSIONAL_CODES
    }
    cn_pids = {
        pid
        for pid, c in cases_by_pid.items()
        if str(c.get("occp_cod") or "").strip().upper() in CONSUMER_CODES
    }
    hp_st = _prr_from_sets(d_up, ev_norm, as_of, hp_pids, drug_pids, event_pids)
    cn_st = _prr_from_sets(d_up, ev_norm, as_of, cn_pids, drug_pids, event_pids)
    pair_pids = drug_pids & event_pids
    hp_a = int(hp_st["counts"]["a"])
    cn_a = int(cn_st["counts"]["a"])
    hp_share = round(hp_a / len(pair_pids), 4) if pair_pids else 0.0
    hp_prr = hp_st.get("prr")
    if len(hp_pids) == 0 or hp_prr is None or hp_a < 3:
        status = "NOT_EVALUABLE"
        ne_reason = (
            "no_hp_cases"
            if len(hp_pids) == 0
            else ("null_prr" if hp_prr is None else "too_few_cases_hp_a_lt_3")
        )
        survived_hp: bool | None = None
    else:
        status = "EVALUABLE"
        ne_reason = None
        survived_hp = bool(hp_prr >= 2.0)
    return {
        "test_name": "reporter_stratified",
        "status": status,
        "not_evaluable_reason": ne_reason,
        "drug": d_up,
        "event": ev_norm,
        "as_of": as_of,
        "hp_a": hp_a,
        "hp_prr": hp_prr,
        "hp_ic025": hp_st.get("ic025"),
        "consumer_a": cn_a,
        "consumer_prr": cn_st.get("prr"),
        "hp_share": hp_share,
        "survived_in_hp": survived_hp,
    }


def run_dechallenge_rechallenge(
    *,
    drug: str,
    event: str,
    as_of: str,
    cases: list[dict[str, Any]],
    drug_rows: list[dict[str, Any]],
    reac_rows: list[dict[str, Any]],
    target_aliases: set[str],
) -> dict[str, Any]:
    d_up = drug.upper()
    ev_norm = normalize_pt(event) or event.lower()
    _, _, _, drug_pids, event_pids = _case_sets(
        cases, drug_rows, reac_rows, target_aliases, ev_norm
    )
    pair_pids = drug_pids & event_pids
    de_y = de_n = re_y = re_n = 0
    for dr in drug_rows:
        pid = dr.get("primaryid")
        if pid is None or int(pid) not in pair_pids:
            continue
        pai = normalize_drug_text(dr.get("prod_ai"))
        dn = normalize_drug_text(dr.get("drugname"))
        if not ((pai and pai in target_aliases) or (dn and dn in target_aliases)):
            continue
        dc = str(dr.get("dechal") or "").strip().upper()
        rc = str(dr.get("rechal") or "").strip().upper()
        if dc == "Y":
            de_y += 1
        elif dc == "N":
            de_n += 1
        if rc == "Y":
            re_y += 1
        elif rc == "N":
            re_n += 1
    de_known = de_y + de_n
    re_known = re_y + re_n
    status = "EVALUABLE" if (de_known >= 3 or re_known >= 3) else "NOT_EVALUABLE"
    ne_reason = None if status == "EVALUABLE" else "too_few_known_dechal_rechal"
    return {
        "test_name": "dechallenge_rechallenge",
        "status": status,
        "not_evaluable_reason": ne_reason,
        "drug": d_up,
        "event": ev_norm,
        "as_of": as_of,
        "pair_cases": len(pair_pids),
        "dechal_positive": de_y,
        "dechal_negative": de_n,
        "dechal_known": de_known,
        "dechal_positive_share": round(de_y / de_known, 4) if de_known else None,
        "rechal_positive": re_y,
        "rechal_negative": re_n,
        "rechal_known": re_known,
        "rechal_positive_share": round(re_y / re_known, 4) if re_known else None,
    }


def run_time_to_onset(
    *,
    drug: str,
    event: str,
    as_of: str,
    cases: list[dict[str, Any]],
    drug_rows: list[dict[str, Any]],
    reac_rows: list[dict[str, Any]],
    ther_rows: list[dict[str, Any]],
    target_aliases: set[str],
) -> dict[str, Any]:
    d_up = drug.upper()
    ev_norm = normalize_pt(event) or event.lower()
    cases_by_pid, _, _, drug_pids, event_pids = _case_sets(
        cases, drug_rows, reac_rows, target_aliases, ev_norm
    )
    pair_pids = drug_pids & event_pids

    target_seqs: dict[int, set[int]] = {}
    for dr in drug_rows:
        pid = dr.get("primaryid")
        if pid is None or int(pid) not in pair_pids:
            continue
        pai = normalize_drug_text(dr.get("prod_ai"))
        dn = normalize_drug_text(dr.get("drugname"))
        if (pai and pai in target_aliases) or (dn and dn in target_aliases):
            seq = dr.get("drug_seq")
            if seq is not None:
                target_seqs.setdefault(int(pid), set()).add(int(seq))

    deltas: list[float] = []
    for tr in ther_rows:
        pid_raw = tr.get("primaryid")
        if pid_raw is None:
            continue
        pid = int(pid_raw)
        if pid not in pair_pids:
            continue
        seqs = target_seqs.get(pid)
        dsg = tr.get("dsg_drug_seq")
        if seqs and dsg is not None and int(dsg) not in seqs:
            continue
        st_dt = _parse_strict_date(tr.get("start_dt"))
        ev_dt = _parse_strict_date(cases_by_pid[pid].get("event_dt"))
        if st_dt is None or ev_dt is None or ev_dt < st_dt:
            continue
        deltas.append(float((ev_dt - st_dt).days))

    deltas.sort()
    k_hat, lam_hat = fit_weibull_mle(deltas)
    if k_hat is None:
        pattern = "insufficient_data"
    elif k_hat < 0.85:
        pattern = "early_failure"
    elif k_hat <= 1.15:
        pattern = "random_constant"
    else:
        pattern = "wear_out_delayed"

    if len(deltas) < 3 or k_hat is None:
        status = "NOT_EVALUABLE"
        ne_reason = "too_few_valid_dates" if len(deltas) < 3 else "weibull_unidentifiable"
    else:
        status = "EVALUABLE"
        ne_reason = None
    return {
        "test_name": "time_to_onset",
        "status": status,
        "not_evaluable_reason": ne_reason,
        "drug": d_up,
        "event": ev_norm,
        "as_of": as_of,
        "n_valid": len(deltas),
        "min_days": round(deltas[0], 1) if deltas else None,
        "median_days": round(_percentile(deltas, 0.5), 1) if deltas else None,
        "iqr_days": (
            [round(_percentile(deltas, 0.25), 1), round(_percentile(deltas, 0.75), 1)]
            if deltas
            else None
        ),
        "max_days": round(deltas[-1], 1) if deltas else None,
        "weibull_shape": k_hat,
        "weibull_scale": lam_hat,
        "onset_pattern": pattern,
    }


def run_duplicate_robust(
    *,
    drug: str,
    event: str,
    as_of: str,
    cases: list[dict[str, Any]],
    drug_rows: list[dict[str, Any]],
    reac_rows: list[dict[str, Any]],
    target_aliases: set[str],
) -> dict[str, Any]:
    d_up = drug.upper()
    ev_norm = normalize_pt(event) or event.lower()
    cases_by_pid, _, events_by_pid, drug_pids, event_pids = _case_sets(
        cases, drug_rows, reac_rows, target_aliases, ev_norm
    )
    baseline = _prr_from_sets(d_up, ev_norm, as_of, set(cases_by_pid), drug_pids, event_pids)
    seen_clusters: dict[tuple[Any, ...], int] = {}
    kept_pids: set[int] = set()
    for pid in sorted(cases_by_pid):
        c = cases_by_pid[pid]
        pt_tuple = tuple(sorted(events_by_pid.get(pid, set())))
        key = (
            c.get("age"),
            c.get("sex"),
            c.get("event_dt"),
            c.get("occr_country"),
            pt_tuple,
        )
        if key not in seen_clusters:
            seen_clusters[key] = pid
            kept_pids.add(pid)
    dedup = _prr_from_sets(d_up, ev_norm, as_of, kept_pids, drug_pids, event_pids)
    a_d = int(dedup["counts"]["a"])
    p_d = dedup.get("prr")
    if len(kept_pids) == 0 or p_d is None or a_d < 3:
        status = "NOT_EVALUABLE"
        ne_reason = (
            "empty_universe"
            if len(kept_pids) == 0
            else ("null_prr" if p_d is None else "too_few_cases_a_lt_3")
        )
        survived: bool | None = None
    else:
        status = "EVALUABLE"
        ne_reason = None
        survived = bool(p_d >= 2.0)
    return {
        "test_name": "duplicate_robust",
        "status": status,
        "not_evaluable_reason": ne_reason,
        "drug": d_up,
        "event": ev_norm,
        "as_of": as_of,
        "duplicates_collapsed": len(cases_by_pid) - len(kept_pids),
        "baseline_prr": baseline.get("prr"),
        "a": a_d,
        "b": int(dedup["counts"]["b"]),
        "c": int(dedup["counts"]["c"]),
        "d": int(dedup["counts"]["d"]),
        "prr": p_d,
        "ror": dedup.get("ror"),
        "ic025": dedup.get("ic025"),
        "survived": survived,
    }


def _quarter_end_date(q_str: str) -> dt.date | None:
    s = q_str.strip().upper()
    if len(s) != 6 or s[4] != "Q" or not s[:4].isdigit() or s[5] not in "1234":
        return None
    y = int(s[:4])
    q = int(s[5])
    end_md = {1: (3, 31), 2: (6, 30), 3: (9, 30), 4: (12, 31)}[q]
    return dt.date(y, end_md[0], end_md[1])


def run_stimulated_reporting(
    *,
    drug: str,
    event: str,
    as_of: str,
    quarterly_counts: list[dict[str, Any]],
    pubmed_records: list[dict[str, Any]],
) -> dict[str, Any]:
    d_up = drug.upper()
    ev_norm = normalize_pt(event) or event.lower()
    as_of_dt = dt.date.fromisoformat(as_of[:10])
    edats: list[dt.date] = []
    for rec in pubmed_records:
        d = _parse_strict_date(rec.get("edat") or rec.get("source_date"))
        if d is not None and d <= as_of_dt:
            edats.append(d)
    first_pub = min(edats) if edats else None
    valid_q: list[tuple[dt.date, str, int]] = []
    for row in quarterly_counts:
        qd = _quarter_end_date(str(row.get("quarter", "")))
        if qd is not None and qd <= as_of_dt:
            valid_q.append((qd, str(row.get("quarter")), int(row.get("a") or 0)))
    valid_q.sort(key=lambda x: x[0])

    if first_pub is None or not valid_q:
        return {
            "test_name": "stimulated_reporting",
            "status": "NOT_EVALUABLE",
            "not_evaluable_reason": (
                "missing_pubmed_dates" if first_pub is None else "missing_quarterly_counts"
            ),
            "drug": d_up,
            "event": ev_norm,
            "as_of": as_of,
            "first_pubmed_edat": first_pub.isoformat() if first_pub else None,
            "pre_quarters": 0,
            "post_quarters": 0,
            "pre_mean": None,
            "post_mean": None,
            "post_to_pre_ratio": None,
            "stimulated_flag": None,
        }

    pre = [cnt for qd, _, cnt in valid_q if qd < first_pub]
    post = [cnt for qd, _, cnt in valid_q if qd >= first_pub]
    if not pre or not post:
        return {
            "test_name": "stimulated_reporting",
            "status": "NOT_EVALUABLE",
            "not_evaluable_reason": "missing_pre_or_post_quarters",
            "drug": d_up,
            "event": ev_norm,
            "as_of": as_of,
            "first_pubmed_edat": first_pub.isoformat(),
            "pre_quarters": len(pre),
            "post_quarters": len(post),
            "pre_mean": round(sum(pre) / len(pre), 4) if pre else None,
            "post_mean": round(sum(post) / len(post), 4) if post else None,
            "post_to_pre_ratio": None,
            "stimulated_flag": None,
        }
    pre_mean = sum(pre) / len(pre)
    post_mean = sum(post) / len(post)
    ratio = (post_mean / pre_mean) if pre_mean > 0 else (post_mean if post_mean > 0 else 0.0)
    flagged = bool(post_mean >= 2.0 * pre_mean and sum(post) >= 3)
    return {
        "test_name": "stimulated_reporting",
        "status": "EVALUABLE",
        "not_evaluable_reason": None,
        "drug": d_up,
        "event": ev_norm,
        "as_of": as_of,
        "first_pubmed_edat": first_pub.isoformat(),
        "pre_quarters": len(pre),
        "post_quarters": len(post),
        "pre_mean": round(pre_mean, 4),
        "post_mean": round(post_mean, 4),
        "post_to_pre_ratio": round(ratio, 4),
        "stimulated_flag": flagged,
    }


__all__ = [
    "CONSUMER_CODES",
    "HEALTH_PROFESSIONAL_CODES",
    "VALID_FALSIFICATION_TESTS",
    "fit_weibull_mle",
    "run_dechallenge_rechallenge",
    "run_duplicate_robust",
    "run_exclude_cosuspect",
    "run_indication_matched_prr",
    "run_reporter_stratified",
    "run_stimulated_reporting",
    "run_time_to_onset",
]
