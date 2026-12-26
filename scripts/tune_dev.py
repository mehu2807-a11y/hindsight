"""Dev-only Stage A tuning harness (strictly isolated from test split).

When data/reference_set.parquet is absent, runs a real unlabeled Stage A FAERS
diagnostic sweep over dev drugs across every dev replay date and logs
status=blocked_missing_reference_set to tuning/trials.csv without fabricating any
label-based metric. When data/reference_set.parquet exists, scores all 108 Stage A
configurations via grouped cross-validation over dev drugs across every dev replay
date, selects with the one-SE rule (docs/EVAL_OBJECTIVE.md), and scores the
untouched check fold ONCE after selection.
"""

from __future__ import annotations

import argparse
import csv
import itertools
import json
import pathlib
import sys
import time
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from hindsight.core.config import load_final_config, verify_config_hash  # noqa: E402
from hindsight.data.cohort.definitions import load_split, replay_dates  # noqa: E402
from hindsight.data.faers.asof import AsOfViews  # noqa: E402
from hindsight.data.umls.loader import get_umls_index  # noqa: E402
from hindsight.eval.metrics import evaluate_arm_results  # noqa: E402
from hindsight.eval.objective import (  # noqa: E402
    ObjectiveWeights,
    assert_dev_only,
    check_guardrails,
    compute_objective_j,
    make_grouped_folds,
    mean_and_se,
    select_one_se,
)
from hindsight.eval.reference import load_reference_set  # noqa: E402
from hindsight.settings import settings  # noqa: E402
from hindsight.stats.batch import compute_cohort_signals_with_context  # noqa: E402

TRIAL_FIELDS = [
    "trial_id",
    "stage",
    "status",
    "candidate_rule",
    "a_min",
    "ic025_threshold",
    "prr_threshold",
    "triage_pool_size",
    "priority_order",
    "complexity",
    "j_mean",
    "j_se",
    "sens_at_k",
    "twd",
    "precision_at_k_lb",
    "mean_candidates_per_drug",
    "cost_per_replay_usd",
    "latency_p95_s",
    "guardrails_ok",
    "duration_s",
    "notes",
]


def build_stage_a_grid(
    pool_default: int = 50,
    max_trials: int = 108,
) -> list[tuple[str, int, float, float, int, str]]:
    """Return the full 108-combination Stage A grid (truncated only if max_trials < 108)."""
    grid = list(
        itertools.product(
            ("evans", "ic025", "union"),
            (2, 3, 5),
            (-0.5, 0.0, 0.5),
            (2.0, 3.0),
            (pool_default,),
            ("ic025_then_a", "a_then_ic025"),
        )
    )
    return grid[:max_trials] if max_trials > 0 else grid


def collect_dev_replay_dates(
    cohort_dev: list[dict[str, Any]],
    *,
    test_drugs: set[str],
    end_date: str = "2019-12-31",
    explicit_as_of: str | None = None,
    max_dates: int = 0,
) -> dict[str, list[str]]:
    """Map each dev drug to its quarterly replay dates (never includes test drugs)."""
    assert_dev_only([str(c.get("ingredient", "")) for c in cohort_dev], test_drugs)
    dates_by_drug: dict[str, list[str]] = {}
    for c in cohort_dev:
        d_up = str(c.get("ingredient", "")).strip().upper()
        if not d_up:
            continue
        if explicit_as_of:
            d_dates = [explicit_as_of]
        else:
            approval = str(c.get("approval_date") or "2016-01-01")
            d_dates = replay_dates(approval, end=end_date)
        if max_dates > 0:
            d_dates = d_dates[:max_dates]
        dates_by_drug[d_up] = d_dates
    return dates_by_drug


def _filter_and_rank(
    sigs: list[dict[str, Any]],
    candidate_rule: str,
    a_min: int,
    ic025_threshold: float,
    prr_threshold: float,
    triage_pool_size: int,
    priority_order: str,
    k: int = 10,
) -> list[dict[str, Any]]:
    kept: list[dict[str, Any]] = []
    for s in sigs:
        a_c = int((s.get("counts") or {}).get("a", 0))
        if a_c < a_min:
            continue
        ic_v = s.get("ic025")
        prr_v = s.get("prr")
        chi2_v = s.get("chi2")
        is_ev = (
            prr_v is not None
            and float(prr_v) >= prr_threshold
            and chi2_v is not None
            and float(chi2_v) >= 4.0
            and a_c >= max(3, a_min)
        )
        is_ic = ic_v is not None and float(ic_v) > ic025_threshold
        if candidate_rule == "evans" and not is_ev:
            continue
        if candidate_rule == "ic025" and not is_ic:
            continue
        if candidate_rule == "union" and not (is_ev or is_ic):
            continue
        kept.append(s)

    if priority_order == "a_then_ic025":
        kept.sort(
            key=lambda x: (
                int((x.get("counts") or {}).get("a", 0)),
                float(x.get("ic025") or -999.0),
            ),
            reverse=True,
        )
    else:
        kept.sort(
            key=lambda x: (
                float(x.get("ic025") or -999.0),
                int((x.get("counts") or {}).get("a", 0)),
            ),
            reverse=True,
        )
    return kept[: min(triage_pool_size, k)]


def _config_complexity(candidate_rule: str) -> int:
    return 2 if candidate_rule == "union" else 1


def _build_replay_records(
    drugs: list[str],
    dates_by_drug: dict[str, list[str]],
    signals_by_date: dict[str, dict[str, list[dict[str, Any]]]],
    *,
    rule: str,
    a_min: int,
    ic_thr: float,
    prr_thr: float,
    pool_sz: int,
    p_ord: str,
    k: int,
    per_replay_latency_s: float,
) -> tuple[list[dict[str, Any]], list[int]]:
    records: list[dict[str, Any]] = []
    counts: list[int] = []
    for d_up in drugs:
        for as_of in dates_by_drug.get(d_up, []):
            ranked = _filter_and_rank(
                signals_by_date.get(as_of, {}).get(d_up, []),
                rule,
                a_min,
                ic_thr,
                prr_thr,
                pool_sz,
                p_ord,
                k=k,
            )
            counts.append(len(ranked))
            dossiers = [
                {
                    "drug": d_up,
                    "event": s["event"],
                    "decision": "INVESTIGATE",
                    "confidence": "medium",
                    "priority_score": [
                        3,
                        2,
                        float(s.get("ic025") or 0.0),
                        int((s.get("counts") or {}).get("a", 0)),
                    ],
                    "stats": s,
                }
                for s in ranked
            ]
            records.append(
                {
                    "drug": d_up,
                    "as_of": as_of,
                    "wall_clock_s": per_replay_latency_s,
                    "dossiers": dossiers,
                    "model_stats": {"total_cost_usd": 0.0, "total_calls": 0},
                    "verifier_rejections": 0,
                }
            )
    return records, counts


def run_stage_a_tuning(
    *,
    dev_drugs: list[str],
    test_drugs: set[str],
    dates_by_drug: dict[str, list[str]],
    signals_by_date: dict[str, dict[str, list[dict[str, Any]]]],
    dev_positives: list[Any],
    grid: list[tuple[str, int, float, float, int, str]],
    k: int,
    sig_time_s: float,
    weights: ObjectiveWeights | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None, dict[str, Any] | None, list[str]]:
    """Run grouped CV over ``tune_folds`` ONLY, select one-SE winner, score ``check_fold`` once."""
    assert_dev_only(dev_drugs, test_drugs)
    assert_dev_only(list(dates_by_drug.keys()), test_drugs)
    w = weights or ObjectiveWeights()
    has_ref = len(dev_positives) > 0
    if has_ref:
        assert_dev_only([p.drug for p in dev_positives], test_drugs)

    tune_folds, check_fold = make_grouped_folds(dev_drugs, n_folds=5, seed=42)
    total_replays = max(1, sum(len(dates_by_drug.get(d, [])) for d in dev_drugs))
    per_replay_s = sig_time_s / total_replays
    all_dates = sorted({dt for ds in dates_by_drug.values() for dt in ds})

    rows: list[dict[str, Any]] = []
    for idx, (rule, a_min, ic_thr, prr_thr, pool_sz, p_ord) in enumerate(grid, start=1):
        t0 = time.perf_counter()
        complexity = _config_complexity(rule)
        if has_ref:
            counts_per_replay: list[int] = []
            fold_j: list[float] = []
            fold_sens: list[float] = []
            fold_twd: list[float] = []
            fold_prec: list[float] = []
            for fold_drugs in tune_folds:
                fset = set(fold_drugs)
                f_pos = [p for p in dev_positives if p.drug.upper() in fset]
                f_recs, f_cnts = _build_replay_records(
                    fold_drugs,
                    dates_by_drug,
                    signals_by_date,
                    rule=rule,
                    a_min=a_min,
                    ic_thr=ic_thr,
                    prr_thr=prr_thr,
                    pool_sz=pool_sz,
                    p_ord=p_ord,
                    k=k,
                    per_replay_latency_s=per_replay_s,
                )
                counts_per_replay.extend(f_cnts)
                fm = evaluate_arm_results("StageA", f_recs, f_pos, k=k)
                j_val = compute_objective_j(
                    fm["sensitivity"], fm["twd"], fm["precision_at_k_lower_bound"], 0.0, w
                )
                fold_j.append(j_val)
                fold_sens.append(fm["sensitivity"])
                fold_twd.append(fm["twd"])
                fold_prec.append(fm["precision_at_k_lower_bound"])
            j_mu, j_se = mean_and_se(fold_j)
            sens_mu, _ = mean_and_se(fold_sens)
            twd_mu, _ = mean_and_se(fold_twd)
            prec_mu, _ = mean_and_se(fold_prec)
            ok, g_fails = check_guardrails(0, 0, 0, 0.0, per_replay_s)
            rows.append(
                {
                    "trial_id": f"A-{idx:03d}",
                    "stage": "A",
                    "status": "scored" if ok else "guardrail_failed",
                    "candidate_rule": rule,
                    "a_min": a_min,
                    "ic025_threshold": ic_thr,
                    "prr_threshold": prr_thr,
                    "triage_pool_size": pool_sz,
                    "priority_order": p_ord,
                    "complexity": complexity,
                    "j_mean": round(j_mu, 5),
                    "j_se": round(j_se, 5),
                    "sens_at_k": round(sens_mu, 4),
                    "twd": round(twd_mu, 4),
                    "precision_at_k_lb": round(prec_mu, 4),
                    "mean_candidates_per_drug": round(
                        sum(counts_per_replay) / max(1, len(counts_per_replay)), 2
                    ),
                    "cost_per_replay_usd": 0.0,
                    "latency_p95_s": round(per_replay_s, 4),
                    "guardrails_ok": ok,
                    "duration_s": round(time.perf_counter() - t0, 4),
                    "notes": (
                        "; ".join(g_fails)
                        if g_fails
                        else f"n_dates={len(all_dates)}; check_fold_reserved={len(check_fold)}"
                    ),
                }
            )
        else:
            _, cnts = _build_replay_records(
                dev_drugs,
                dates_by_drug,
                signals_by_date,
                rule=rule,
                a_min=a_min,
                ic_thr=ic_thr,
                prr_thr=prr_thr,
                pool_sz=pool_sz,
                p_ord=p_ord,
                k=k,
                per_replay_latency_s=per_replay_s,
            )
            rows.append(
                {
                    "trial_id": f"A-{idx:03d}",
                    "stage": "A",
                    "status": "blocked_missing_reference_set",
                    "candidate_rule": rule,
                    "a_min": a_min,
                    "ic025_threshold": ic_thr,
                    "prr_threshold": prr_thr,
                    "triage_pool_size": pool_sz,
                    "priority_order": p_ord,
                    "complexity": complexity,
                    "j_mean": "",
                    "j_se": "",
                    "sens_at_k": "",
                    "twd": "",
                    "precision_at_k_lb": "",
                    "mean_candidates_per_drug": round(sum(cnts) / max(1, len(cnts)), 2),
                    "cost_per_replay_usd": 0.0,
                    "latency_p95_s": round(per_replay_s, 4),
                    "guardrails_ok": False,
                    "duration_s": round(time.perf_counter() - t0, 4),
                    "notes": (
                        f"n_dates={len(all_dates)}; dev_n={len(dev_drugs)}; "
                        f"check_fold_size={len(check_fold)}; awaiting human reference_set.parquet"
                    ),
                }
            )

    best = select_one_se(rows)
    check_score: dict[str, Any] | None = None
    if has_ref and best is not None and check_fold:
        cset = set(check_fold)
        c_pos = [p for p in dev_positives if p.drug.upper() in cset]
        c_recs, _ = _build_replay_records(
            check_fold,
            dates_by_drug,
            signals_by_date,
            rule=str(best["candidate_rule"]),
            a_min=int(best["a_min"]),
            ic_thr=float(best["ic025_threshold"]),
            prr_thr=float(best["prr_threshold"]),
            pool_sz=int(best["triage_pool_size"]),
            p_ord=str(best["priority_order"]),
            k=k,
            per_replay_latency_s=per_replay_s,
        )
        cm = evaluate_arm_results("StageA_check_fold", c_recs, c_pos, k=k)
        c_j = compute_objective_j(
            cm["sensitivity"], cm["twd"], cm["precision_at_k_lower_bound"], 0.0, w
        )
        check_score = {
            "trial_id": best["trial_id"],
            "check_fold_drugs": list(check_fold),
            "n_positives": len(c_pos),
            "n_replays": len(c_recs),
            "j": round(c_j, 5),
            "sens_at_k": round(float(cm["sensitivity"]), 4),
            "twd": round(float(cm["twd"]), 4),
            "precision_at_k_lb": round(float(cm["precision_at_k_lower_bound"]), 4),
        }
    return rows, best, check_score, check_fold


def _compute_signals_by_date(
    *,
    views: AsOfViews,
    unique_dates: list[str],
    dev_drugs: list[str],
    aliases: dict[str, set[str]],
    lag_days: int,
) -> tuple[dict[str, dict[str, list[dict[str, Any]]]], float]:
    t0 = time.perf_counter()
    by_date: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for as_of in unique_dates:
        bundle = views.build_as_of_faers_bundle(
            as_of, cohort_aliases=aliases, lag_days=lag_days
        )
        batch = compute_cohort_signals_with_context(
            as_of=as_of,
            cases=bundle.get("demo", []),
            drug_rows=bundle.get("drug", []),
            reac_rows=bundle.get("reac", []),
            cohort_drugs=dev_drugs,
            aliases=aliases,
            min_a=1,
            precomputed_marginals=bundle.get("precomputed_marginals"),
        )
        by_date[as_of] = batch["signals_by_drug"]
    return by_date, time.perf_counter() - t0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default=str(ROOT / "configs" / "final.yaml"))
    parser.add_argument("--amendment", default=str(ROOT / "PROTOCOL_AMENDMENT.md"))
    parser.add_argument(
        "--as-of",
        default="",
        help="Optional single FAERS snapshot override (default: all dev replay dates)",
    )
    parser.add_argument("--end-date", default="2019-12-31")
    parser.add_argument("--max-dates", type=int, default=0, help="0 = all dev replay dates")
    parser.add_argument("--k", type=int, default=None)
    parser.add_argument("--lag-days", type=int, default=None)
    parser.add_argument("--max-trials", type=int, default=108)
    parser.add_argument("--out-csv", default="tuning/trials.csv")
    args = parser.parse_args(argv)

    loaded_cfg = load_final_config(args.config)
    cfg_data = loaded_cfg.data
    cfg_sha256 = loaded_cfg.sha256
    ok_hash, hash_err = verify_config_hash(cfg_sha256, args.amendment)
    if not ok_hash:
        print(f"tune_dev: refusing run ({hash_err}).")
        return 1
    args.k = int(args.k if args.k is not None else cfg_data.get("alert_budget_k", 10))
    args.lag_days = int(
        args.lag_days if args.lag_days is not None else cfg_data.get("lag_days", 90)
    )
    pool_default = int((cfg_data.get("stage_a") or {}).get("triage_pool_size", 50))
    print(f"tune_dev: config={loaded_cfg.path} sha256={cfg_sha256}")

    data_dir = ROOT / settings.data_dir
    split_data = load_split(ROOT / settings.results_dir / "split.json")
    dev_drugs = sorted({str(d).upper() for d in split_data.get("dev", [])})
    test_drugs = {str(d).upper() for d in split_data.get("test", [])}
    assert_dev_only(dev_drugs, test_drugs)

    cohort_dev = [
        c
        for c in split_data.get("cohort", [])
        if str(c.get("ingredient", "")).upper() in set(dev_drugs)
    ]
    dates_by_drug = collect_dev_replay_dates(
        cohort_dev,
        test_drugs=test_drugs,
        end_date=args.end_date,
        explicit_as_of=args.as_of.strip() or None,
        max_dates=args.max_dates,
    )
    unique_dates = sorted({dt for ds in dates_by_drug.values() for dt in ds})

    ref_path = data_dir / "reference_set.parquet"
    has_ref = ref_path.exists()
    dev_positives: list[Any] = []
    if has_ref:
        all_pos = load_reference_set(ref_path)
        dev_positives = [p for p in all_pos if p.drug.upper() in set(dev_drugs)]
        assert_dev_only([p.drug for p in dev_positives], test_drugs)

    umls = get_umls_index(settings.umls_data_dir)
    aliases = umls.build_drug_aliases(cohort_dev)
    views = AsOfViews(":memory:")
    reg = views.register_faers_tree(data_dir / "faers_parquet")
    if "demo" not in reg:
        print("tune_dev: no FAERS Parquet views available.")
        return 1
    signals_by_date, sig_time_s = _compute_signals_by_date(
        views=views,
        unique_dates=unique_dates,
        dev_drugs=dev_drugs,
        aliases=aliases,
        lag_days=args.lag_days,
    )
    views.close()

    grid = build_stage_a_grid(pool_default=pool_default, max_trials=args.max_trials)
    rows, best, check_score, check_fold = run_stage_a_tuning(
        dev_drugs=dev_drugs,
        test_drugs=test_drugs,
        dates_by_drug=dates_by_drug,
        signals_by_date=signals_by_date,
        dev_positives=dev_positives,
        grid=grid,
        k=args.k,
        sig_time_s=sig_time_s,
    )

    out_path = ROOT / args.out_csv
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=TRIAL_FIELDS)
        writer.writeheader()
        writer.writerows(rows)

    summary = {
        "dates_evaluated": unique_dates,
        "n_dates": len(unique_dates),
        "config_sha256": cfg_sha256,
        "lag_days": args.lag_days,
        "dev_drugs_count": len(dev_drugs),
        "test_drugs_sealed_count": len(test_drugs),
        "reference_set_present": has_ref,
        "dev_positives_count": len(dev_positives),
        "trials_logged": len(rows),
        "signal_compute_s": round(sig_time_s, 3),
        "selected_one_se": best["trial_id"] if best else None,
        "check_fold_drugs_count": len(check_fold),
        "check_fold_score": check_score,
    }
    print("TUNE_DEV_SUMMARY=" + json.dumps(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
