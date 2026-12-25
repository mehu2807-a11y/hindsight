"""Dev-only Stage A tuning harness (strictly isolated from test split).

When data/reference_set.parquet is absent, runs a real unlabeled Stage A FAERS
diagnostic sweep over dev drugs only and logs status=blocked_missing_reference_set
to tuning/trials.csv without fabricating any label-based metric.
When data/reference_set.parquet exists, scores Stage A configurations via grouped
cross-validation over dev drugs (reserving one untouched check fold) and selects
via the one-SE rule (docs/EVAL_OBJECTIVE.md).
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
from hindsight.data.cohort.definitions import load_split  # noqa: E402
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default=str(ROOT / "configs" / "final.yaml"))
    parser.add_argument("--amendment", default=str(ROOT / "PROTOCOL_AMENDMENT.md"))
    parser.add_argument("--as-of", default="2018-06-30", help="FAERS snapshot date for Stage A")
    parser.add_argument("--k", type=int, default=None)
    parser.add_argument("--lag-days", type=int, default=None)
    parser.add_argument("--max-trials", type=int, default=36)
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
    assert_dev_only([str(c.get("ingredient", "")) for c in cohort_dev], test_drugs)

    ref_path = data_dir / "reference_set.parquet"
    has_ref = ref_path.exists()
    dev_positives: list[Any] = []
    if has_ref:
        all_pos = load_reference_set(ref_path)
        dev_positives = [p for p in all_pos if p.drug.upper() in set(dev_drugs)]
        assert_dev_only([p.drug for p in dev_positives], test_drugs)

    umls = get_umls_index(settings.umls_data_dir)
    aliases = umls.build_drug_aliases(cohort_dev)
    pq_root = data_dir / "faers_parquet"
    views = AsOfViews(":memory:")
    reg = views.register_faers_tree(pq_root)
    if "demo" not in reg:
        print("tune_dev: no FAERS Parquet views available.")
        return 1
    bundle = views.build_as_of_faers_bundle(
        args.as_of, cohort_aliases=aliases, lag_days=args.lag_days
    )
    views.close()

    t_sig0 = time.perf_counter()
    batch = compute_cohort_signals_with_context(
        as_of=args.as_of,
        cases=bundle.get("demo", []),
        drug_rows=bundle.get("drug", []),
        reac_rows=bundle.get("reac", []),
        cohort_drugs=dev_drugs,
        aliases=aliases,
        min_a=1,
        precomputed_marginals=bundle.get("precomputed_marginals"),
    )
    sig_time_s = time.perf_counter() - t_sig0
    signals_by_drug: dict[str, list[dict[str, Any]]] = batch["signals_by_drug"]
    tune_folds, check_fold = make_grouped_folds(dev_drugs, n_folds=5, seed=42)

    grid = list(
        itertools.product(
            ("evans", "ic025", "union"),
            (2, 3, 5),
            (-0.5, 0.0, 0.5),
            (2.0, 3.0),
            (pool_default,),
            ("ic025_then_a", "a_then_ic025"),
        )
    )[: args.max_trials]

    weights = ObjectiveWeights()
    rows: list[dict[str, Any]] = []
    for idx, (rule, a_min, ic_thr, prr_thr, pool_sz, p_ord) in enumerate(grid, start=1):
        t0 = time.perf_counter()
        counts_per_drug: list[int] = []
        fold_j: list[float] = []
        fold_sens: list[float] = []
        fold_twd: list[float] = []
        fold_prec: list[float] = []

        if has_ref and dev_positives:
            for fold_drugs in tune_folds:
                fset = set(fold_drugs)
                f_pos = [p for p in dev_positives if p.drug.upper() in fset]
                f_recs: list[dict[str, Any]] = []
                for d_up in fold_drugs:
                    ranked = _filter_and_rank(
                        signals_by_drug.get(d_up, []),
                        rule,
                        a_min,
                        ic_thr,
                        prr_thr,
                        pool_sz,
                        p_ord,
                        k=args.k,
                    )
                    counts_per_drug.append(len(ranked))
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
                    f_recs.append(
                        {
                            "drug": d_up,
                            "as_of": args.as_of,
                            "wall_clock_s": sig_time_s / max(1, len(dev_drugs)),
                            "dossiers": dossiers,
                            "model_stats": {"total_cost_usd": 0.0, "total_calls": 0},
                            "verifier_rejections": 0,
                        }
                    )
                fm = evaluate_arm_results("StageA", f_recs, f_pos, k=args.k)
                j_val = compute_objective_j(
                    fm["sensitivity"], fm["twd"], fm["precision_at_k_lower_bound"], 0.0, weights
                )
                fold_j.append(j_val)
                fold_sens.append(fm["sensitivity"])
                fold_twd.append(fm["twd"])
                fold_prec.append(fm["precision_at_k_lower_bound"])
            j_mu, j_se = mean_and_se(fold_j)
            sens_mu, _ = mean_and_se(fold_sens)
            twd_mu, _ = mean_and_se(fold_twd)
            prec_mu, _ = mean_and_se(fold_prec)
            ok, g_fails = check_guardrails(0, 0, 0, 0.0, sig_time_s)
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
                    "j_mean": round(j_mu, 5),
                    "j_se": round(j_se, 5),
                    "sens_at_k": round(sens_mu, 4),
                    "twd": round(twd_mu, 4),
                    "precision_at_k_lb": round(prec_mu, 4),
                    "mean_candidates_per_drug": round(
                        sum(counts_per_drug) / max(1, len(counts_per_drug)), 2
                    ),
                    "cost_per_replay_usd": 0.0,
                    "latency_p95_s": round(sig_time_s, 4),
                    "guardrails_ok": ok,
                    "duration_s": round(time.perf_counter() - t0, 4),
                    "notes": "; ".join(g_fails) if g_fails else f"check_fold={check_fold}",
                }
            )
        else:
            for d_up in dev_drugs:
                ranked = _filter_and_rank(
                    signals_by_drug.get(d_up, []),
                    rule,
                    a_min,
                    ic_thr,
                    prr_thr,
                    pool_sz,
                    p_ord,
                    k=args.k,
                )
                counts_per_drug.append(len(ranked))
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
                    "j_mean": "",
                    "j_se": "",
                    "sens_at_k": "",
                    "twd": "",
                    "precision_at_k_lb": "",
                    "mean_candidates_per_drug": round(
                        sum(counts_per_drug) / max(1, len(counts_per_drug)), 2
                    ),
                    "cost_per_replay_usd": 0.0,
                    "latency_p95_s": round(sig_time_s, 4),
                    "guardrails_ok": False,
                    "duration_s": round(time.perf_counter() - t0, 4),
                    "notes": (
                        f"as_of={args.as_of}; dev_n={len(dev_drugs)}; "
                        f"check_fold_size={len(check_fold)}; awaiting human reference_set.parquet"
                    ),
                }
            )

    out_path = ROOT / args.out_csv
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=TRIAL_FIELDS)
        writer.writeheader()
        writer.writerows(rows)

    best = select_one_se(rows)
    summary = {
        "as_of": args.as_of,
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
    }
    print("TUNE_DEV_SUMMARY=" + json.dumps(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
