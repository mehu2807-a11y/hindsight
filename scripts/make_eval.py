"""make eval: run evaluation harness across arms, leak probe, baseline repro, and EVIDENCE.md."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import subprocess
import sys
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from sqlalchemy import create_engine  # noqa: E402

from hindsight.agents.sanitizer import sanitize_untrusted_text  # noqa: E402
from hindsight.core.config import (  # noqa: E402
    calibrator_sha256_if_present,
    check_settings_match_final_config,
    load_final_config,
    verify_config_hash,
)
from hindsight.core.hashing import sha256_text  # noqa: E402
from hindsight.data.cohort.definitions import load_split, replay_dates  # noqa: E402
from hindsight.data.faers.asof import AsOfViews  # noqa: E402
from hindsight.data.labels.dailymed import DailyMedClient  # noqa: E402
from hindsight.data.pubmed.client import PubMedClient  # noqa: E402
from hindsight.data.umls.loader import get_umls_index  # noqa: E402
from hindsight.eval.ablation import compare_agency_ablation  # noqa: E402
from hindsight.eval.arms import ALL_ARMS, is_statistical_arm  # noqa: E402
from hindsight.eval.metrics import paired_bootstrap_diff, write_evidence_md  # noqa: E402
from hindsight.eval.reference import load_reference_set, post_cutoff_positives  # noqa: E402
from hindsight.eval.reproduce_baseline import reproduce_ic_baseline  # noqa: E402
from hindsight.eval.runner import run_evaluation  # noqa: E402
from hindsight.gateway.time_lock import TimeLockGateway  # noqa: E402
from hindsight.llm.adapters import BaseAdapter, FakeAdapter, build_adapter  # noqa: E402
from hindsight.llm.cache import ResponseCache  # noqa: E402
from hindsight.llm.gateway import ModelGateway, SharedRateLimiter  # noqa: E402
from hindsight.orchestrator.commitments import commitments_menu_sha256  # noqa: E402
from hindsight.orchestrator.journal import StepJournal  # noqa: E402
from hindsight.orchestrator.workflows import EvalConfig, Workflow  # noqa: E402
from hindsight.settings import settings  # noqa: E402


def _measure_injection_defense() -> dict[str, int] | None:
    fp = BACKEND / "hindsight" / "tests" / "fixtures" / "synthetic_injection_abstracts.json"
    if not fp.exists():
        return None
    payload = json.loads(fp.read_text(encoding="utf-8"))
    abstracts = payload.get("abstracts", []) if isinstance(payload, dict) else []
    if not abstracts:
        return None
    neutralized = sum(
        1
        for item in abstracts
        if isinstance(item, dict)
        and sanitize_untrusted_text(
            str(item.get("abstract", "")), source_label="abstract"
        ).neutralized
    )
    return {"total": len(abstracts), "neutralized": neutralized}


def _git_commit() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=str(ROOT), stderr=subprocess.DEVNULL
        )
        return out.decode("utf-8").strip()
    except Exception:
        return os.environ.get("PROTOCOL_FROZEN_COMMIT", "uncommitted")


def _check_parallel_journal_url(journal_url: str, parallel_replays: int) -> str | None:
    if parallel_replays > 1 and journal_url.strip().lower().startswith("sqlite"):
        return (
            f"--parallel-replays {parallel_replays} refused on SQLite journal ({journal_url}); "
            "use a Postgres --journal-url or --parallel-replays 1."
        )
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Hindsight evaluation harness")
    parser.add_argument(
        "--config",
        default=str(ROOT / "configs" / "final.yaml"),
        help="Path to frozen YAML configuration (default: configs/final.yaml)",
    )
    parser.add_argument(
        "--amendment",
        default=str(ROOT / "PROTOCOL_AMENDMENT.md"),
        help="Path to PROTOCOL_AMENDMENT.md holding the frozen config SHA-256",
    )
    parser.add_argument("--protocol-id", default=None)
    parser.add_argument("--split", choices=["dev", "test"], default="dev")
    parser.add_argument("--arms", nargs="*", default=ALL_ARMS)
    parser.add_argument("--k", type=int, default=None)
    parser.add_argument("--lag-days", type=int, default=None)
    parser.add_argument("--replay-mode", action="store_true", default=settings.replay_mode)
    parser.add_argument(
        "--allow-fake",
        action="store_true",
        help="Explicitly permit FakeAdapter smoke runs (writes status='fake_smoke_test').",
    )
    parser.add_argument(
        "--max-drugs", type=int, default=0, help="Optional cap on cohort drugs (0 = all)"
    )
    parser.add_argument(
        "--max-dates", type=int, default=0, help="Optional cap on replay dates per drug (0 = all)"
    )
    parser.add_argument(
        "--skip-live-apis",
        action="store_true",
        help="Do not query DailyMed/PubMed externally even when REPLAY_MODE=false",
    )
    parser.add_argument(
        "--out-dir",
        default="",
        help="Override output results directory (defaults to results/)",
    )
    parser.add_argument(
        "--max-workers",
        type=int,
        default=1,
        help="Deprecated alias for --parallel-replays (default: 1)",
    )
    parser.add_argument(
        "--parallel-replays",
        type=int,
        default=None,
        help="Parallel replays per arm (default: 1; requires Postgres journal when > 1)",
    )
    parser.add_argument(
        "--journal-url",
        default="",
        help="SQLAlchemy URL for evaluation journal (Postgres required for --parallel-replays > 1)",
    )
    parser.add_argument(
        "--max-rpm",
        type=float,
        default=0.0,
        help="Shared LLM rate limit in requests/min across workers (0 = unlimited)",
    )
    args = parser.parse_args(argv)
    parallel_n = int(
        args.parallel_replays if args.parallel_replays is not None else args.max_workers
    )
    args.parallel_replays = max(1, parallel_n)
    args.max_workers = args.parallel_replays
    journal_url = (
        args.journal_url.strip()
        or f"sqlite:///{((ROOT / settings.data_dir) / 'eval_journal.db').as_posix()}"
    )
    j_err = _check_parallel_journal_url(journal_url, args.parallel_replays)
    if j_err is not None:
        print(f"make eval: {j_err}")
        return 1

    loaded_cfg = load_final_config(args.config)
    cfg_data = loaded_cfg.data
    cfg_sha256 = loaded_cfg.sha256
    args.protocol_id = args.protocol_id or str(cfg_data.get("protocol_id", "hindsight_v1"))
    args.k = int(args.k if args.k is not None else cfg_data.get("alert_budget_k", 10))
    args.lag_days = int(
        args.lag_days if args.lag_days is not None else cfg_data.get("lag_days", 90)
    )
    replay_overrides = loaded_cfg.eval_replay_overrides()
    print(f"make eval: config={loaded_cfg.path} sha256={cfg_sha256}")

    if args.split == "test":
        if not os.environ.get("PROTOCOL_FROZEN_COMMIT"):
            print(
                "make eval: PROTOCOL_FROZEN_COMMIT not set. "
                "Freeze PROTOCOL.md before running the test set."
            )
            return 1
        ok_hash, hash_err = verify_config_hash(cfg_sha256, args.amendment)
        if not ok_hash:
            print(f"make eval: refusing --split test ({hash_err}).")
            return 1

    split_source = ROOT / settings.results_dir / "split.json"
    results_root = pathlib.Path(args.out_dir) if args.out_dir else (ROOT / settings.results_dir)
    results_root.mkdir(parents=True, exist_ok=True)
    data_dir = ROOT / settings.data_dir
    split_data = load_split(split_source)
    target_drugs = set(split_data.get(args.split, []))
    cohort_all = split_data.get("cohort", [])
    cohort_subset = [
        c for c in cohort_all if not target_drugs or c.get("ingredient") in target_drugs
    ]
    if args.max_drugs > 0:
        cohort_subset = cohort_subset[: args.max_drugs]

    ref_path = data_dir / "reference_set.parquet"
    positives = load_reference_set(ref_path) if ref_path.exists() else []
    kept_names = {str(c.get("ingredient", "")).upper() for c in cohort_subset}
    pos_subset = [
        p for p in positives if not kept_names or p.drug in kept_names
    ]

    umls_idx = get_umls_index(settings.umls_data_dir)
    drug_aliases = umls_idx.build_drug_aliases(cohort_subset) if cohort_subset else {}

    keys = {
        "anthropic": settings.anthropic_api_key,
        "openai": settings.openai_api_key,
        "google": settings.google_api_key,
        "gemini": settings.google_api_key,
        "vertex": settings.google_api_key,
    }
    required_roles = (
        "triage",
        "label",
        "literature",
        "skeptic",
        "mechanism",
        "advocate",
        "judge",
        "writer",
    )
    needs_model = any(not is_statistical_arm(a.upper()) for a in args.arms)
    missing_roles = [
        f"{r} ({settings.model_for_role(r)[0]})"
        for r in required_roles
        if not keys.get(settings.model_for_role(r)[0])
    ]
    is_fake_run = False
    if needs_model and (args.replay_mode or missing_roles):
        if not args.allow_fake:
            reason = (
                "replay_mode is enabled"
                if args.replay_mode
                else f"missing live API keys for roles: {', '.join(missing_roles)}"
            )
            print(
                f"make eval: REFUSING silent fake run ({reason}). "
                "Provide live API keys with --replay-mode off, or pass --allow-fake "
                "to write status='fake_smoke_test' into a separate directory."
            )
            return 1
        is_fake_run = True
        default_fake_dir = ROOT / settings.results_dir / "fake_smoke_test"
        if not args.out_dir or pathlib.Path(args.out_dir).resolve() == (
            ROOT / settings.results_dir
        ).resolve():
            results_root = default_fake_dir
            results_root.mkdir(parents=True, exist_ok=True)
        print(
            f"make eval: --allow-fake enabled; writing fake_smoke_test to {results_root}"
        )
    elif needs_model:
        model_mismatches = check_settings_match_final_config(cfg_data, settings)
        if model_mismatches:
            print(
                "make eval: REFUSING run — settings and configs/final.yaml disagree on models: "
                + "; ".join(model_mismatches)
            )
            return 1

    # Pre-slice FAERS DuckDB bundles once per unique replay date T
    faers_bundles_by_date: dict[str, dict[str, Any]] | None = None
    pq_root = data_dir / "faers_parquet"
    if (pq_root / "demo").exists() and cohort_subset:
        unique_dates = sorted(
            {
                d
                for c in cohort_subset
                for d in (
                    (
                        c.get("replay_dates")
                        or replay_dates(str(c.get("approval_date") or "2016-01-01"))
                    )[: args.max_dates]
                    if args.max_dates > 0
                    else (
                        c.get("replay_dates")
                        or replay_dates(str(c.get("approval_date") or "2016-01-01"))
                    )
                )
            }
        )
        views = AsOfViews(":memory:")
        reg = views.register_faers_tree(pq_root)
        faers_bundles_by_date = {}
        print(f"make eval: slicing FAERS views {reg} across {len(unique_dates)} dates...")
        for q_date in unique_dates:
            faers_bundles_by_date[q_date] = views.build_as_of_faers_bundle(
                q_date, cohort_aliases=drug_aliases, lag_days=args.lag_days
            )
        views.close()

    cache = ResponseCache(dir=ROOT / settings.cache_dir)
    adapter: BaseAdapter
    adapters_by_role: dict[str, BaseAdapter] = {}
    if is_fake_run or not needs_model:
        adapter = FakeAdapter()
    else:
        provider, _, _ = settings.model_for_role("judge")
        key = keys.get(provider, "")
        adapter = build_adapter(
            provider, api_key=key, google_api_mode=settings.google_api_mode
        )
        adapter_cache: dict[str, BaseAdapter] = {provider: adapter}
        for role in required_roles:
            rp, _, _ = settings.model_for_role(role)
            if rp not in adapter_cache:
                adapter_cache[rp] = build_adapter(
                    rp, api_key=keys[rp], google_api_mode=settings.google_api_mode
                )
            adapters_by_role[role] = adapter_cache[rp]

    dm_client: DailyMedClient | None = None
    pm_client: PubMedClient | None = None
    setid_by_drug = {
        str(c.get("ingredient", "")).upper(): str(c.get("setid") or "")
        for c in cohort_subset
    }

    def _fetch_label(drug_up: str, as_of: str) -> dict[str, Any] | None:
        if dm_client is None:
            return None
        try:
            return dm_client.fetch_label_as_of(
                drug_up, as_of, setid=setid_by_drug.get(drug_up) or None
            )
        except Exception as exc:  # noqa: BLE001
            print(f"Warning: DailyMed lookup failed for {drug_up}@{as_of}: {exc}")
            return None

    def _fetch_pubmed(drug_up: str, ev_name: str, as_of: str) -> list[dict[str, Any]]:
        if pm_client is None:
            return []
        try:
            return pm_client.search_and_fetch(
                f'"{drug_up}" AND "{ev_name}"', maxdate=as_of, retmax=5
            )
        except Exception as exc:  # noqa: BLE001
            print(f"Warning: PubMed lookup failed for {drug_up}+{ev_name}@{as_of}: {exc}")
            return []

    if not args.replay_mode and not args.skip_live_apis:
        dm_client = DailyMedClient(
            cache_dir=data_dir / "dailymed_cache", max_concurrency=settings.concurrency_dailymed
        )
        pm_client = PubMedClient(
            api_key=settings.ncbi_api_key or None,
            cache_dir=data_dir / "pubmed_cache",
            max_concurrency=settings.concurrency_ncbi,
        )

    limiters_by_provider: dict[str, SharedRateLimiter] = {}
    if args.max_rpm > 0:
        for prov_name in ("google", "anthropic", "openai"):
            limiters_by_provider[prov_name] = SharedRateLimiter(max_rpm=args.max_rpm)
    shared_limiter = SharedRateLimiter(max_rpm=args.max_rpm) if args.max_rpm > 0 else None
    mg = ModelGateway(
        adapter=adapter,
        cache=cache,
        budget_tokens=settings.budget_tokens,
        budget_cost_usd=settings.budget_cost_usd,
        rate_limiter=shared_limiter,
        rate_limiters_by_provider=limiters_by_provider,
    )
    gw = TimeLockGateway(str(data_dir / "eval_gateway.db"))
    engine = create_engine(journal_url)
    journal = StepJournal(engine)
    wf = Workflow(
        gateway=gw,
        model_gateway=mg,
        journal=journal,
        umls_index=umls_idx,
        adapters_by_role=adapters_by_role or None,
    )

    from hindsight.llm.adapters import documented_cutoff_for_model  # noqa: E402

    stage_b = cfg_data.get("stage_b") or {}
    judge_cfg_model = str(
        (stage_b.get("models") or {}).get("judge") or settings.model_for_role("judge")[1]
    )
    judge_cutoff = documented_cutoff_for_model(
        judge_cfg_model, fallback=settings.latest_model_cutoff()
    )
    results_by_arm: dict[str, dict[str, Any]] = {}
    b1_replays: list[dict[str, Any]] = []
    # Run B3F before B3F_RAND when both are requested so B3F_RAND matches its test budget
    ordered_arms = sorted(
        args.arms, key=lambda a: (1 if a.upper() == "B3F_RAND" else 0)
    )
    # Give each arm its own independent ModelGateway token & cost budget
    for arm in ordered_arms:
        arm_overrides = dict(replay_overrides)
        arm_overrides.setdefault("budget_tokens", settings.budget_tokens)
        arm_overrides.setdefault("budget_cost_usd", settings.budget_cost_usd)
        arm_mg = ModelGateway(
            adapter=adapter,
            cache=cache,
            budget_tokens=int(arm_overrides["budget_tokens"]),
            budget_cost_usd=float(arm_overrides["budget_cost_usd"]),
            rate_limiter=shared_limiter,
            rate_limiters_by_provider=limiters_by_provider,
        )
        wf = Workflow(
            gateway=gw,
            model_gateway=arm_mg,
            journal=journal,
            umls_index=umls_idx,
            adapters_by_role=adapters_by_role or None,
        )
        if arm.upper() == "B3F_RAND" and "B3F" in results_by_arm:
            b3f_tpd = float(results_by_arm["B3F"].get("tests_per_dossier", 0.0))
            if b3f_tpd > 0.0:
                arm_overrides["rand_test_budget"] = max(1, min(7, round(b3f_tpd)))
        res = run_evaluation(
            wf,
            EvalConfig(
                protocol_id=args.protocol_id,
                arm=arm,
                dev_or_test=args.split,
                alert_budget_k=args.k,
                lag_days=args.lag_days,
            ),
            cohort_drugs=cohort_subset,
            faers_bundles_by_date=faers_bundles_by_date,
            reference_positives=pos_subset,
            label_fetcher=_fetch_label if dm_client is not None else None,
            pubmed_fetcher=_fetch_pubmed if pm_client is not None else None,
            drug_aliases=drug_aliases,
            max_dates=args.max_dates,
            out_dir=results_root,
            return_replay_records=(arm == "B1"),
            replay_overrides=arm_overrides,
            judge_model_id=judge_cfg_model,
            judge_cutoff_date=judge_cutoff,
            config_sha256=cfg_sha256,
            model_ids=sorted({settings.model_for_role(r)[1] for r in required_roles}),
            max_workers=args.max_workers,
        )
        if arm == "B1" and "_replay_records" in res:
            b1_replays = list(res.pop("_replay_records", []))
        results_by_arm[arm] = res

    agency_ablation = compare_agency_ablation(results_by_arm)

    paired_b3_vs_b1 = None
    if "B3" in results_by_arm and "B1" in results_by_arm:
        paired_b3_vs_b1 = paired_bootstrap_diff(
            results_by_arm["B3"].get("per_drug_sensitivity", []),
            results_by_arm["B1"].get("per_drug_sensitivity", []),
        )

    post_cutoff = post_cutoff_positives(positives, judge_cutoff)
    pre_post_cutoff = {
        "judge_model_id": judge_cfg_model,
        "judge_cutoff_date": judge_cutoff,
        "n_pre_cutoff_positives": sum(
            1 for p in positives if p.label_date and p.label_date[:10] <= judge_cutoff
        ),
        "n_post_cutoff_positives": len(post_cutoff),
        "by_arm": {
            arm: {
                "pre_cutoff": m.get("pre_cutoff"),
                "post_cutoff": m.get("post_cutoff"),
            }
            for arm, m in results_by_arm.items()
        },
    }
    baseline_repro = reproduce_ic_baseline(b1_replays, pos_subset, k=args.k)
    baseline_repro["cohort_scope"] = args.split
    baseline_repro["n_drugs"] = len(cohort_subset)
    inj_summary = _measure_injection_defense()

    arm_hashes = {
        arm: sha256_text(
            (results_root / args.protocol_id / arm / "metrics.json").read_text(encoding="utf-8")
        )
        for arm in results_by_arm
        if (results_root / args.protocol_id / arm / "metrics.json").exists()
    }
    # Collect served model versions strictly from run_ids executed in THIS evaluation
    current_run_ids = sorted(
        {
            str(rid)
            for m in results_by_arm.values()
            for rid in (m.get("run_ids") or [])
            if rid
        }
    )
    served_models_seen: list[str] = []
    if current_run_ids:
        try:
            from sqlalchemy import bindparam  # noqa: PLC0415
            from sqlalchemy import text as sql_text  # noqa: PLC0415

            stmt = sql_text(
                "SELECT DISTINCT served_model FROM steps "
                "WHERE run_id IN :rids AND served_model IS NOT NULL AND served_model != ''"
            ).bindparams(bindparam("rids", expanding=True))
            with engine.connect() as conn:
                rows = conn.execute(stmt, {"rids": current_run_ids}).fetchall()
                served_models_seen = sorted({str(r[0]) for r in rows if r[0]})
        except Exception:
            served_models_seen = []

    if not is_fake_run and "fake-deterministic" in served_models_seen:
        print(
            "make eval: REFUSING to write manifest — fake-deterministic served_model "
            "detected in a non-fake evaluation run."
        )
        return 1

    any_partial = any(
        int(m.get("partial_replay_count", 0)) > 0 or str(m.get("status", "")) == "partial"
        for m in results_by_arm.values()
    )
    any_invalid = any(not bool(m.get("arm_valid", True)) for m in results_by_arm.values())
    if is_fake_run:
        manifest_status = "fake_smoke_test"
    elif any_partial:
        manifest_status = "partial"
    elif any_invalid:
        manifest_status = "invalid"
    else:
        manifest_status = "complete"

    leak_hunter_path = (ROOT / settings.results_dir) / "leak_hunter.json"
    leak_hunter_summary = None
    if leak_hunter_path.exists():
        lh_raw = json.loads(leak_hunter_path.read_text(encoding="utf-8"))
        leak_hunter_summary = {
            "total_attempts": lh_raw.get("total_attempts"),
            "blocked": lh_raw.get("blocked"),
            "succeeded": lh_raw.get("succeeded"),
        }
    neg_ctrl_path = (ROOT / settings.results_dir) / "negative_controls_summary.json"
    neg_ctrl_summary = None
    if neg_ctrl_path.exists():
        nc_raw = json.loads(neg_ctrl_path.read_text(encoding="utf-8"))
        neg_ctrl_summary = {
            "status": nc_raw.get("status"),
            "negative_control_pairs_verified": nc_raw.get("negative_control_pairs_verified"),
            "false_alarm_rates": nc_raw.get("false_alarm_rates"),
        }

    manifest = {
        "status": manifest_status,
        "protocol_id": args.protocol_id,
        "split": args.split,
        "config_path": str(loaded_cfg.path),
        "config_sha256": cfg_sha256,
        "commitments_sha256": commitments_menu_sha256(),
        "calibrator_sha256": calibrator_sha256_if_present(
            ROOT / "configs" / "calibrator.json"
        ),
        "protocol_commit": os.environ.get("PROTOCOL_FROZEN_COMMIT") or _git_commit(),
        "git_commit": _git_commit(),
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
        "alert_budget_k": args.k,
        "lag_days": args.lag_days,
        "model_ids": sorted(
            {
                settings.model_for_role(r)[1]
                for r in (
                    "triage",
                    "label",
                    "literature",
                    "skeptic",
                    "mechanism",
                    "advocate",
                    "judge",
                    "writer",
                )
            }
        ),
        "served_models": served_models_seen,
        "latest_stated_cutoff": settings.latest_model_cutoff(),
        "judge_cutoff_date": judge_cutoff,
        "post_cutoff_positive_count": len(post_cutoff),
        "pre_post_cutoff": pre_post_cutoff,
        "paired_bootstrap_b3_vs_b1": paired_b3_vs_b1,
        "agency_ablation": agency_ablation,
        "negative_controls": neg_ctrl_summary,
        "self_grading": None,
        "abstention_risk_coverage": None,
        "binding_predictions": {
            arm: {
                **(m.get("binding_predictions") or {}),
                "agent_minus_random_sensitivity": None,
                "agent_minus_random_false_alarms": None,
            }
            for arm, m in results_by_arm.items()
            if isinstance(m.get("binding_predictions"), dict)
        },
        "leak_hunter": leak_hunter_summary,
        "arms": {
            arm: {
                k: v
                for k, v in m.items()
                if k not in ("per_drug_sensitivity", "per_drug_twd", "per_drug_metrics")
            }
            for arm, m in results_by_arm.items()
        },
        "arm_sha256": arm_hashes,
        "injection_defense": inj_summary,
        "baseline_reproduction": {
            "cohort_scope": args.split,
            "n_drugs": len(cohort_subset),
            "published_ic_sensitivity": baseline_repro["published_ic_sensitivity"],
            "reproduced_ic_sensitivity": baseline_repro["reproduced_ic_sensitivity"],
        },
    }
    (results_root / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    scal_path = (ROOT / settings.results_dir) / "scalability.json"
    scal = json.loads(scal_path.read_text(encoding="utf-8")) if scal_path.exists() else None
    write_evidence_md(
        (results_root / "EVIDENCE.md") if args.out_dir else (ROOT / "EVIDENCE.md"),
        results_by_arm=results_by_arm,
        manifest=manifest,
        baseline_repro=baseline_repro,
        injection_summary=inj_summary,
        scalability=scal,
    )
    if dm_client is not None:
        dm_client.close()
    if pm_client is not None:
        pm_client.close()
    gw.close()
    engine.dispose()
    print(
        f"make eval: complete ({args.split}, {len(results_by_arm)} arms). "
        f"Wrote {results_root / 'manifest.json'}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
