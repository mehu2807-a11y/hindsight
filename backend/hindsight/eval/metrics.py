"""Evaluation metrics: sensitivity, median lead time + IQR, precision@K (lower bound),
cost/latency, 2,000-resample drug bootstrap 95% CIs, paired bootstrap B3 vs B1,
and EVIDENCE.md generator.
"""

from __future__ import annotations

import datetime as dt
import pathlib
import random
from dataclasses import dataclass
from typing import Any


@dataclass
class Metrics:
    sensitivity: float
    sensitivity_ci: tuple[float, float]
    lead_time_median: float
    lead_time_iqr: tuple[float, float]
    precision_at_k_lower_bound: float
    cost_per_dossier: float
    latency_per_replay: float


def bootstrap_ci(
    values: list[float], n_resamples: int = 2000, seed: int = 42
) -> tuple[float, float]:
    """2,000-resample percentile 95% CI over drugs."""
    rng = random.Random(seed)
    n = len(values)
    if n == 0:
        return (0.0, 0.0)
    stats: list[float] = []
    for _ in range(n_resamples):
        sample = [values[rng.randrange(n)] for _ in range(n)]
        stats.append(sum(sample) / n)
    stats.sort()
    lo = stats[int(0.025 * len(stats))]
    hi = stats[min(len(stats) - 1, int(0.975 * len(stats)))]
    return (lo, hi)


def paired_bootstrap_diff(
    vals_a: list[float],
    vals_b: list[float],
    n_resamples: int = 2000,
    seed: int = 42,
) -> dict[str, float]:
    """Paired bootstrap 95% CI of (vals_a - vals_b) over matched drugs (e.g. B3 vs B1)."""
    n = min(len(vals_a), len(vals_b))
    if n == 0:
        return {"mean_diff": 0.0, "ci_lower": 0.0, "ci_upper": 0.0, "p_value_two_sided": 1.0}
    diffs = [vals_a[i] - vals_b[i] for i in range(n)]
    rng = random.Random(seed)
    boot: list[float] = []
    for _ in range(n_resamples):
        s = [diffs[rng.randrange(n)] for _ in range(n)]
        boot.append(sum(s) / n)
    boot.sort()
    mean_diff = sum(diffs) / n
    lo = boot[int(0.025 * len(boot))]
    hi = boot[min(len(boot) - 1, int(0.975 * len(boot)))]
    le0 = sum(1 for x in boot if x <= 0) / len(boot)
    ge0 = sum(1 for x in boot if x >= 0) / len(boot)
    p_val = min(1.0, 2.0 * min(le0, ge0))
    return {"mean_diff": mean_diff, "ci_lower": lo, "ci_upper": hi, "p_value_two_sided": p_val}


def sensitivity(flagged: list[bool], total: int) -> float:
    return (sum(1 for f in flagged if f) / total) if total else 0.0


def _percentile(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = (len(sorted_vals) - 1) * p
    lo = int(idx)
    hi = min(len(sorted_vals) - 1, lo + 1)
    frac = idx - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def _score_subset(
    positives: list[Any],
    replay_records: list[dict[str, Any]],
    k: int,
) -> dict[str, Any]:
    if not positives:
        return {
            "n_positives": 0,
            "detected": 0,
            "sensitivity": 0.0,
            "sensitivity_ci": [0.0, 0.0],
            "lead_time_median_days": 0.0,
            "lead_time_iqr_days": [0.0, 0.0],
            "per_drug_sensitivity": [],
        }

    # Index flagged dates per (drug, pt), excluding ALREADY_LABELED from Sens@K candidates
    flagged_dates: dict[tuple[str, str], list[str]] = {}
    for rec in replay_records:
        as_of = str(rec.get("as_of", ""))
        eligible = [
            d
            for d in rec.get("dossiers", [])
            if str(d.get("decision", "")).upper() != "ALREADY_LABELED"
        ][:k]
        for dos in eligible:
            if str(dos.get("decision", "")).upper() == "INVESTIGATE":
                key = (str(dos.get("drug", "")).upper(), str(dos.get("event", "")).lower())
                flagged_dates.setdefault(key, []).append(as_of)

    per_drug_hits: dict[str, list[bool]] = {}
    per_drug_twd: dict[str, list[float]] = {}
    lead_times: list[float] = []
    twd_scores: list[float] = []
    detected = 0

    for pos in positives:
        drug = str(getattr(pos, "drug", "") or pos.get("drug", "")).upper()
        pts = [str(p).lower() for p in (getattr(pos, "pt_set", []) or pos.get("pt_set", []))]
        lbl_dt_s = str(getattr(pos, "label_date", "") or pos.get("label_date", ""))
        if not lbl_dt_s:
            continue
        lbl_dt = dt.date.fromisoformat(lbl_dt_s[:10])
        earliest: dt.date | None = None
        for pt in pts:
            for flag_s in flagged_dates.get((drug, pt), []):
                fd = dt.date.fromisoformat(flag_s[:10])
                if fd < lbl_dt and (earliest is None or fd < earliest):
                    earliest = fd
        hit = earliest is not None
        twd_val = 0.0
        if hit and earliest is not None:
            detected += 1
            ld = float((lbl_dt - earliest).days)
            lead_times.append(ld)
            twd_val = min(ld, 730.0) / 730.0
        twd_scores.append(twd_val)
        per_drug_hits.setdefault(drug, []).append(hit)
        per_drug_twd.setdefault(drug, []).append(twd_val)

    drug_sens = [
        sum(1 for h in per_drug_hits[d_k] if h) / len(per_drug_hits[d_k])
        for d_k in sorted(per_drug_hits)
        if per_drug_hits[d_k]
    ]
    drug_twd = [
        sum(per_drug_twd[d_k]) / len(per_drug_twd[d_k])
        for d_k in sorted(per_drug_twd)
        if per_drug_twd[d_k]
    ]
    sens = detected / len(positives) if positives else 0.0
    twd_mean = sum(twd_scores) / len(positives) if positives else 0.0
    sens_ci = bootstrap_ci(drug_sens, n_resamples=2000)
    twd_ci = bootstrap_ci(drug_twd, n_resamples=2000)
    lead_sorted = sorted(lead_times)
    return {
        "n_positives": len(positives),
        "detected": detected,
        "sensitivity": round(sens, 4),
        "sensitivity_ci": [round(sens_ci[0], 4), round(sens_ci[1], 4)],
        "twd": round(twd_mean, 4),
        "twd_ci": [round(twd_ci[0], 4), round(twd_ci[1], 4)],
        "lead_time_median_days": round(_percentile(lead_sorted, 0.5), 1),
        "lead_time_iqr_days": [
            round(_percentile(lead_sorted, 0.25), 1),
            round(_percentile(lead_sorted, 0.75), 1),
        ],
        "per_drug_sensitivity": drug_sens,
        "per_drug_twd": drug_twd,
    }


def _rate_with_drug_ci(by_drug: dict[str, list[int]]) -> dict[str, Any]:
    num = sum(v[0] for v in by_drug.values())
    den = sum(v[1] for v in by_drug.values())
    if den == 0:
        return {"rate": None, "numerator": 0, "denominator": 0, "ci_95": [None, None]}
    rates = [by_drug[d][0] / by_drug[d][1] for d in sorted(by_drug) if by_drug[d][1] > 0]
    lo, hi = bootstrap_ci(rates, n_resamples=2000)
    return {
        "rate": round(num / den, 4),
        "numerator": num,
        "denominator": den,
        "ci_95": [round(lo, 4), round(hi, 4)],
    }


def _pos_lookup_and_dates(
    positives: list[Any],
) -> tuple[set[tuple[str, str]], dict[tuple[str, str], list[dt.date]]]:
    lookup: set[tuple[str, str]] = set()
    dates: dict[tuple[str, str], list[dt.date]] = {}
    for pos in positives:
        d_u = str(getattr(pos, "drug", "") or pos.get("drug", "")).upper()
        lbl_s = str(getattr(pos, "label_date", "") or pos.get("label_date", ""))[:10]
        ld = dt.date.fromisoformat(lbl_s) if lbl_s else None
        for pt in getattr(pos, "pt_set", []) or pos.get("pt_set", []):
            key = (d_u, str(pt).lower())
            lookup.add(key)
            if ld is not None:
                dates.setdefault(key, []).append(ld)
    return lookup, dates


def compute_commitment_metrics(
    replay_records: list[dict[str, Any]],
    positives: list[Any] | None = None,
) -> dict[str, Any]:
    """Compute Step 4 binding-prediction metrics with counts, denominators, and 95% drug CIs."""
    c_fail: dict[str, list[int]] = {}
    override: dict[str, list[int]] = {}
    changed: dict[str, list[int]] = {}
    total_commitments = 0
    n_failed = 0
    n_survived = 0
    n_not_eval = 0
    n_override = 0
    has_ref = bool(positives)
    pos_lookup, pos_dates = _pos_lookup_and_dates(positives or [])
    fa_removed = 0
    ts_lost = 0

    for rec in replay_records:
        for dos in rec.get("dossiers", []) or []:
            dec_up = str(dos.get("decision", "")).upper()
            if dos.get("exclude_from_paired") or dec_up in (
                "ALREADY_LABELED",
                "SKEPTIC_FAILED",
                "ADVOCATE_FAILED",
                "JUDGE_FAILED",
            ):
                continue
            d_up = str(dos.get("drug") or rec.get("drug") or "").upper()
            cf_b = c_fail.setdefault(d_up, [0, 0])
            ov_b = override.setdefault(d_up, [0, 0])
            ch_b = changed.setdefault(d_up, [0, 0])
            dos_failed = 0
            for ce in dos.get("commitments") or []:
                if not isinstance(ce, dict):
                    continue
                total_commitments += 1
                st = str(ce.get("status") or "").upper()
                if st == "FAILED":
                    n_failed += 1
                    dos_failed += 1
                    cf_b[0] += 1
                    cf_b[1] += 1
                elif st == "SURVIVED":
                    n_survived += 1
                    cf_b[1] += 1
                else:
                    n_not_eval += 1
            if dos_failed > 0:
                ov_b[1] += 1
                if bool(dos.get("override_attempt")):
                    ov_b[0] += 1
                    n_override += 1
            raw_v = str(dos.get("verdict_raw") or "").upper()
            enf_v = str(dos.get("verdict_enforced") or "").upper()
            ch_b[1] += 1
            if raw_v and enf_v and raw_v != enf_v:
                ch_b[0] += 1
                if has_ref and raw_v == "INVESTIGATE" and enf_v != "INVESTIGATE":
                    key = (d_up, str(dos.get("event") or "").lower())
                    as_of_s = str(dos.get("as_of") or rec.get("as_of") or "")[:10]
                    is_tp = False
                    if key in pos_lookup and as_of_s:
                        fd = dt.date.fromisoformat(as_of_s)
                        is_tp = any(fd < ld for ld in pos_dates.get(key, []))
                    if is_tp:
                        ts_lost += 1
                    else:
                        fa_removed += 1

    return {
        "commitments_total": total_commitments,
        "failed_count": n_failed,
        "survived_count": n_survived,
        "not_evaluable_count": n_not_eval,
        "override_attempt_count": n_override,
        "commitment_failure_rate": _rate_with_drug_ci(c_fail),
        "override_rate": _rate_with_drug_ci(override),
        "verdicts_changed_by_enforcement": _rate_with_drug_ci(changed),
        "false_alarms_removed": fa_removed if has_ref else None,
        "true_signals_lost": ts_lost if has_ref else None,
    }


def evaluate_arm_results(
    arm: str,
    replay_records: list[dict[str, Any]],
    positives: list[Any],
    probe_known_map: dict[tuple[str, str], bool] | None = None,
    k: int = 10,
    judge_cutoff_date: str | None = None,
) -> dict[str, Any]:
    """Compute full metrics for an arm including probe and pre/post-cutoff splits."""
    all_score = _score_subset(positives, replay_records, k=k)
    probe_map = probe_known_map or {}
    known_pos = []
    unknown_pos = []
    pre_pos = []
    post_pos = []
    cut = (judge_cutoff_date or "")[:10]
    for pos in positives:
        drug = str(getattr(pos, "drug", "") or pos.get("drug", "")).upper()
        pts = [str(p).lower() for p in (getattr(pos, "pt_set", []) or pos.get("pt_set", []))]
        lbl_dt_s = str(getattr(pos, "label_date", "") or pos.get("label_date", ""))[:10]
        is_known = any(probe_map.get((drug, pt), False) for pt in pts)
        if is_known:
            known_pos.append(pos)
        else:
            unknown_pos.append(pos)
        if cut and lbl_dt_s:
            if lbl_dt_s > cut:
                post_pos.append(pos)
            else:
                pre_pos.append(pos)

    known_score = _score_subset(known_pos, replay_records, k=k)
    unknown_score = _score_subset(unknown_pos, replay_records, k=k)
    pre_score = _score_subset(pre_pos, replay_records, k=k) if cut else None
    post_score = _score_subset(post_pos, replay_records, k=k) if cut else None

    # Precision@K lower bound (unlabeled signals may still be real)
    pos_pairs = {
        (
            str(getattr(pos, "drug", "") or pos.get("drug", "")).upper(),
            str(pt).lower(),
            str(getattr(pos, "label_date", "") or pos.get("label_date", "")),
        )
        for pos in positives
        for pt in (getattr(pos, "pt_set", []) or pos.get("pt_set", []))
    }
    flagged_total = 0
    flagged_known_positive = 0
    total_cost = 0.0
    total_wall = 0.0
    total_dossiers = 0
    total_tests_executed = 0
    already_labeled_count = 0
    skeptic_failed_count = 0
    advocate_failed_count = 0
    judge_failed_count = 0
    verifier_rejections = 0
    total_model_calls = 0
    latencies: list[float] = []
    ranked_items: list[tuple[tuple[Any, ...], int]] = []
    per_drug_fa: dict[str, int] = {}
    per_drug_tests: dict[str, int] = {}
    per_drug_dos_cnt: dict[str, int] = {}
    per_drug_cost: dict[str, float] = {}
    role_attempts_total: dict[str, int] = {}
    role_failures_total: dict[str, int] = {}
    timing_by_role_ms: dict[str, int] = {}

    for rec in replay_records:
        rec_drug = str(rec.get("drug", "")).upper()
        as_of = str(rec.get("as_of", ""))
        lat_s = float(rec.get("wall_clock_s", 0.0))
        latencies.append(lat_s)
        total_wall += lat_s
        for r_k, r_v in (rec.get("role_attempts") or {}).items():
            role_attempts_total[str(r_k)] = role_attempts_total.get(str(r_k), 0) + int(r_v or 0)
        for r_k, r_v in (rec.get("role_failures") or {}).items():
            role_failures_total[str(r_k)] = role_failures_total.get(str(r_k), 0) + int(r_v or 0)
        for r_k, r_v in (rec.get("step_timing_by_role_ms") or {}).items():
            timing_by_role_ms[str(r_k)] = timing_by_role_ms.get(str(r_k), 0) + int(r_v or 0)
        ms = rec.get("model_stats", {}) or {}
        rec_cost = float(ms.get("total_cost_usd", 0.0))
        total_cost += rec_cost
        total_model_calls += int(ms.get("total_calls", 0))
        verifier_rejections += int(rec.get("verifier_rejections", 0))
        raw_dossiers = rec.get("dossiers", [])
        already_labeled_count += sum(
            1 for d in raw_dossiers if str(d.get("decision", "")).upper() == "ALREADY_LABELED"
        )
        dossiers = [
            d for d in raw_dossiers if str(d.get("decision", "")).upper() != "ALREADY_LABELED"
        ][:k]
        total_dossiers += len(dossiers)
        if rec_drug:
            per_drug_cost[rec_drug] = per_drug_cost.get(rec_drug, 0.0) + rec_cost
            per_drug_dos_cnt[rec_drug] = per_drug_dos_cnt.get(rec_drug, 0) + len(dossiers)
        as_of_dt: dt.date | None = None
        if as_of:
            try:
                as_of_dt = dt.date.fromisoformat(as_of[:10])
            except ValueError:
                as_of_dt = None
        for dos in dossiers:
            d_up = str(dos.get("drug", "")).upper()
            ev_low = str(dos.get("event", "")).lower()
            t_cnt = int(
                dos.get("tests_executed_count")
                if dos.get("tests_executed_count") is not None
                else len(dos.get("falsification_tests") or [])
            )
            total_tests_executed += t_cnt
            if d_up:
                per_drug_tests[d_up] = per_drug_tests.get(d_up, 0) + t_cnt
                if not rec_drug:
                    per_drug_dos_cnt[d_up] = per_drug_dos_cnt.get(d_up, 0) + 1
            is_pos = int(
                as_of_dt is not None
                and any(
                    pd == d_up
                    and pp == ev_low
                    and pdate
                    and as_of_dt < dt.date.fromisoformat(pdate[:10])
                    for (pd, pp, pdate) in pos_pairs
                )
            )
            ps = dos.get("priority_score") or [0, 0, 0.0, 0]
            ranked_items.append((tuple(ps), is_pos))
            dec_up = str(dos.get("decision", "")).upper()
            if dec_up == "JUDGE_FAILED":
                judge_failed_count += 1
            elif dec_up == "SKEPTIC_FAILED":
                skeptic_failed_count += 1
            elif dec_up == "ADVOCATE_FAILED":
                advocate_failed_count += 1
            elif dec_up == "INVESTIGATE":
                flagged_total += 1
                flagged_known_positive += is_pos
                if not is_pos and d_up:
                    per_drug_fa[d_up] = per_drug_fa.get(d_up, 0) + 1

    # Stepwise AUPRC (lower bound) over ranked dossiers
    ranked_items.sort(key=lambda x: x[0], reverse=True)
    n_pos_ranked = sum(lbl for _, lbl in ranked_items)
    auprc_lb = 0.0
    if n_pos_ranked > 0:
        tp = 0
        prev_rec = 0.0
        for rank_idx, (_, lbl) in enumerate(ranked_items, start=1):
            if lbl:
                tp += 1
                prec = tp / rank_idx
                rec_v = tp / n_pos_ranked
                auprc_lb += prec * (rec_v - prev_rec)
                prev_rec = rec_v

    lat_sorted = sorted(latencies)
    false_alarms = flagged_total - flagged_known_positive
    judge_failure_rate = (judge_failed_count / total_dossiers) if total_dossiers else 0.0
    role_failure_rates: dict[str, float] = {
        r_k: round(role_failures_total.get(r_k, 0) / att, 4)
        for r_k, att in sorted(role_attempts_total.items())
        if att > 0
    }
    failing_roles: dict[str, float] = {
        r_k: rate for r_k, rate in role_failure_rates.items() if rate > 0.02
    }
    if judge_failure_rate > 0.02 and "judge" not in failing_roles:
        failing_roles["judge"] = round(judge_failure_rate, 4)
    arm_valid = len(failing_roles) == 0
    invalid_reason = (
        ", ".join(
            f"{r_k}_failure_rate_{rate:.4f}_exceeds_0.02"
            for r_k, rate in sorted(failing_roles.items())
        )
        if not arm_valid
        else None
    )
    tests_per_dos = (total_tests_executed / total_dossiers) if total_dossiers else 0.0
    precision_lb = (flagged_known_positive / flagged_total) if flagged_total else 0.0
    cost_per_dos = (total_cost / total_dossiers) if total_dossiers else 0.0
    cost_per_rep = (total_cost / len(replay_records)) if replay_records else 0.0
    lat_per_rep = (total_wall / len(replay_records)) if replay_records else 0.0
    rejection_rate = (verifier_rejections / total_model_calls) if total_model_calls else 0.0

    per_drug_sens_map: dict[str, float] = {}
    pos_drugs_sorted = sorted(
        {str(getattr(p, "drug", "") or p.get("drug", "")).upper() for p in positives}
    )
    for d_k, s_v in zip(pos_drugs_sorted, all_score["per_drug_sensitivity"], strict=False):
        per_drug_sens_map[d_k] = float(s_v)
    all_metric_drugs = sorted(
        set(per_drug_dos_cnt) | set(per_drug_fa) | set(per_drug_tests) | set(per_drug_sens_map)
    )
    per_drug_metrics: dict[str, dict[str, float]] = {}
    for d_k in all_metric_drugs:
        dc = per_drug_dos_cnt.get(d_k, 0)
        per_drug_metrics[d_k] = {
            "sensitivity": per_drug_sens_map.get(d_k, 0.0),
            "false_alarms": float(per_drug_fa.get(d_k, 0)),
            "tests_per_dossier": (per_drug_tests.get(d_k, 0) / dc) if dc else 0.0,
            "cost_per_dossier_usd": (per_drug_cost.get(d_k, 0.0) / dc) if dc else 0.0,
        }

    return {
        "arm": arm,
        "k": k,
        "sensitivity": all_score["sensitivity"],
        "sensitivity_ci": all_score["sensitivity_ci"],
        "twd": all_score.get("twd", 0.0),
        "twd_ci": all_score.get("twd_ci", [0.0, 0.0]),
        "lead_time_median_days": all_score["lead_time_median_days"],
        "lead_time_iqr_days": all_score["lead_time_iqr_days"],
        "precision_at_k_lower_bound": round(precision_lb, 4),
        "false_alarms": false_alarms,
        "tests_executed_total": total_tests_executed,
        "tests_per_dossier": round(tests_per_dos, 4),
        "auprc_lower_bound": round(auprc_lb, 4),
        "cost_per_dossier_usd": round(cost_per_dos, 6),
        "cost_per_replay_usd": round(cost_per_rep, 6),
        "total_cost_usd": round(total_cost, 6),
        "latency_per_replay_s": round(lat_per_rep, 4),
        "latency_p50_s": round(_percentile(lat_sorted, 0.5), 4),
        "latency_p95_s": round(_percentile(lat_sorted, 0.95), 4),
        "verifier_rejections": verifier_rejections,
        "verifier_rejection_rate": round(rejection_rate, 4),
        "n_replays": len(replay_records),
        "n_dossiers": total_dossiers,
        "already_labeled_count": already_labeled_count,
        "skeptic_failed_count": skeptic_failed_count,
        "advocate_failed_count": advocate_failed_count,
        "judge_failed_count": judge_failed_count,
        "excluded_from_paired_count": (
            skeptic_failed_count + advocate_failed_count + judge_failed_count
        ),
        "judge_failure_rate": round(judge_failure_rate, 4),
        "role_attempts": dict(sorted(role_attempts_total.items())),
        "role_failures": dict(sorted(role_failures_total.items())),
        "role_failure_rates": role_failure_rates,
        "timing_by_role_ms": dict(sorted(timing_by_role_ms.items())),
        "binding_predictions": compute_commitment_metrics(replay_records, positives or None),
        "arm_valid": arm_valid,
        "invalid_reason": invalid_reason,
        "probe_known": {
            kk: vv
            for kk, vv in known_score.items()
            if kk not in ("per_drug_sensitivity", "per_drug_twd")
        },
        "probe_unknown": {
            kk: vv
            for kk, vv in unknown_score.items()
            if kk not in ("per_drug_sensitivity", "per_drug_twd")
        },
        "judge_cutoff_date": cut or None,
        "pre_cutoff": (
            {
                kk: vv
                for kk, vv in pre_score.items()
                if kk not in ("per_drug_sensitivity", "per_drug_twd")
            }
            if pre_score is not None
            else None
        ),
        "post_cutoff": (
            {
                kk: vv
                for kk, vv in post_score.items()
                if kk not in ("per_drug_sensitivity", "per_drug_twd")
            }
            if post_score is not None
            else None
        ),
        "per_drug_sensitivity": all_score["per_drug_sensitivity"],
        "per_drug_twd": all_score.get("per_drug_twd", []),
        "per_drug_metrics": per_drug_metrics,
    }


def generate_evidence_md(
    results_by_arm: dict[str, dict[str, Any]],
    manifest: dict[str, Any] | None = None,
    baseline_repro: dict[str, Any] | None = None,
    injection_summary: dict[str, Any] | None = None,
    scalability: dict[str, Any] | None = None,
) -> str:
    """Generate EVIDENCE.md stating what each metric shows, doesn't show, and known biases."""
    lines = [
        "# EVIDENCE.md — What Each Metric Shows and Does Not Show",
        "",
        "Generated mechanically from committed evaluation results (`results/manifest.json`).",
        "Per our claims-style rulebook: dev and test sets are never mixed, precision is always a",
        "**lower bound**, one outside reviewer is not clinical validation, and sealed predictions",
        "cannot be evaluated yet.",
        "",
    ]
    if manifest:
        lines.extend(
            [
                "## Run Provenance",
                f"- Protocol ID: `{manifest.get('protocol_id', 'unknown')}`",
                f"- Protocol commit: `{manifest.get('protocol_commit', 'unfrozen')}`",
                f"- Generated at: `{manifest.get('generated_at', '')}`",
                "",
            ]
        )

    lines.extend(
        [
            "## Arms Comparison",
            "",
            "| Arm | Sensitivity (95% CI) | Median Lead Time (IQR) | Precision@K (LB) | "
            "Cost / Dossier | Latency | Rejections |",
            "|---|---|---|---|---|---|---|",
        ]
    )
    for arm, m in results_by_arm.items():
        ci = m.get("sensitivity_ci", [0.0, 0.0])
        iqr = m.get("lead_time_iqr_days", [0.0, 0.0])
        lines.append(
            f"| {arm} | {m.get('sensitivity', 0.0):.3f} ({ci[0]:.3f}–{ci[1]:.3f}) | "
            f"{m.get('lead_time_median_days', 0.0):.1f}d ({iqr[0]:.1f}–{iqr[1]:.1f}) | "
            f"{m.get('precision_at_k_lower_bound', 0.0):.3f} | "
            f"${m.get('cost_per_dossier_usd', 0.0):.4f} | "
            f"{m.get('latency_per_replay_s', 0.0):.2f}s | "
            f"{m.get('verifier_rejections', 0)} |"
        )

    lines.extend(
        [
            "",
            "## Metric-by-Metric Interpretation and Limitations",
            "",
            "### 1. Sensitivity before label date",
            "- **What it shows:** Fraction of human-verified SrLC label-change positives flagged",
            "  as `INVESTIGATE` (or top-K for statistical arms) before label date `D`.",
            "- **What it doesn't show:** Clinical severity or whether FDA acted on FAERS alone",
            "  vs clinical trials/registries; does not prove causality.",
            "- **Known biases:** Spontaneous reporting biases (Weber effect, stimulated reporting,",
            "  notoriety), ground-truth incompleteness in SrLC, and small samples.",
            "",
            "### 2. Median lead time (days)",
            "- **What it shows:** `D - first_flag_date` across true positives detected before `D`.",
            "- **What it doesn't show:** Lead time over missed positives (undefined for misses);",
            "  quarterly discretization introduces up to ~90 days of quantization.",
            "- **Known biases:** Conditioning on detected positives only; earlier flags can",
            "  coincide with smaller report counts.",
            "",
            "### 3. Precision@K (lower bound)",
            "- **What it shows:** Minimum fraction of `INVESTIGATE` signals matching a known",
            "  later FDA SrLC label change.",
            "- **What it doesn't show:** True PPV — unlabeled signals may still be genuine",
            "  adverse reactions not yet added to the label, or class warnings already known.",
            "- **Known biases:** Reference-set incompleteness and PT mapping granularity.",
            "",
            "### 4. Leak Controls (Probe-Known vs Probe-Unknown & Post-Cutoff)",
            "- **What it shows:** Separation between label changes recalled in zero-context",
            "  probe vs genuinely unknown/post-cutoff signals.",
            "- **What it doesn't show:** Guarantees zero latent parametric association with",
            "  drug class names unless tested under Arm M (masked names).",
            "- **Known biases:** Small sample counts in post-cutoff cohorts.",
            "",
        ]
    )

    if any(m.get("pre_cutoff") is not None for m in results_by_arm.values()):
        lines.extend(
            [
                "### Pre-Cutoff vs Post-Cutoff Sens@K (Served Judge Model Cutoff)",
                "",
                "| Arm | Cutoff | Pre-Cutoff Sens@K (n) | Post-Cutoff Sens@K (n) |",
                "|---|---|---|---|",
            ]
        )
        for arm, m in results_by_arm.items():
            pre = m.get("pre_cutoff") or {}
            post = m.get("post_cutoff") or {}
            lines.append(
                f"| {arm} | `{m.get('judge_cutoff_date') or 'unset'}` | "
                f"{float(pre.get('sensitivity', 0.0)):.3f} ({int(pre.get('n_positives', 0))}) | "
                f"{float(post.get('sensitivity', 0.0)):.3f} ({int(post.get('n_positives', 0))}) |"
            )
        lines.append("")

    if baseline_repro:
        lines.extend(
            [
                "## Baseline Reproduction (Haguinet et al., arXiv:2504.12052v3)",
                "- Published traditional IC sensitivity (69 drugs, 2015–2019): "
                f"`{baseline_repro.get('published_ic_sensitivity', 0.501)}`",
                "- Hindsight B1 (IC025 > 0) sensitivity on reproduced cohort: "
                f"`{baseline_repro.get('reproduced_ic_sensitivity', 'N/A')}`",
                f"- Gap note: {baseline_repro.get('gap_explanation', '')}",
                "",
            ]
        )

    if injection_summary:
        lines.extend(
            [
                "## Security: Prompt-Injection Test Set (Synthetic Test Fixtures)",
                "- Total crafted injection abstracts tested: "
                f"`{injection_summary.get('total', 20)}`",
                "- Neutralized by sanitizer: "
                f"`{injection_summary.get('neutralized', 20)} / "
                f"{injection_summary.get('total', 20)}`",
                "- Note: These 20 crafted abstracts are synthetic security test fixtures",
                "  (`synthetic_injection_abstracts.json`) and never appear in results.",
                "",
            ]
        )

    if scalability:
        lines.extend(
            [
                "## Scalability Benchmark (1 / 2 / 4 / 8 Workers)",
                "| Workers | Throughput (dossiers/s) | p50 Latency | p95 Latency | "
                "Cost / Dossier | Cache Hit Rate | Resumed After Kill |",
                "|---|---|---|---|---|---|---|",
            ]
        )
        for row in scalability.get("runs", []):
            lines.append(
                f"| {row.get('workers')} | {row.get('throughput_dps', 0.0):.2f} | "
                f"{row.get('p50_ms', 0.0):.1f}ms | {row.get('p95_ms', 0.0):.1f}ms | "
                f"${row.get('cost_per_dossier', 0.0):.4f} | {row.get('cache_hit_rate', 0.0):.1%} | "
                f"{row.get('resumed_runs', 0)} |"
            )
        lines.append("")

    return "\n".join(lines)


def write_evidence_md(path: str | pathlib.Path = "EVIDENCE.md", **kwargs: Any) -> pathlib.Path:
    p = pathlib.Path(path)
    p.write_text(generate_evidence_md(**kwargs), encoding="utf-8")
    return p


__all__ = [
    "Metrics",
    "bootstrap_ci",
    "paired_bootstrap_diff",
    "sensitivity",
    "evaluate_arm_results",
    "generate_evidence_md",
    "write_evidence_md",
]
