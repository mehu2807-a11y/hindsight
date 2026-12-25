"""Generate a real SHA-256 sealed prediction ledger snapshot on the latest FAERS quarter.

Defaults to --split dev (enforcing assert_dev_only) so the 47 test-split drugs stay
100% sealed until PROTOCOL_FROZEN_COMMIT is approved by humans.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import sys
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from sqlalchemy import create_engine  # noqa: E402

from hindsight.agents.literature import LiteratureAgent, strip_salt_name  # noqa: E402
from hindsight.core.config import load_final_config, verify_config_hash  # noqa: E402
from hindsight.data.cohort.definitions import load_split  # noqa: E402
from hindsight.data.faers.asof import AsOfViews  # noqa: E402
from hindsight.data.labels.dailymed import DailyMedClient  # noqa: E402
from hindsight.data.pubmed.client import PubMedClient  # noqa: E402
from hindsight.data.umls.loader import get_umls_index  # noqa: E402
from hindsight.eval.objective import assert_dev_only  # noqa: E402
from hindsight.gateway.time_lock import TimeLockGateway  # noqa: E402
from hindsight.ledger.sealed import verify_predictions, write_predictions  # noqa: E402
from hindsight.llm.adapters import BaseAdapter, build_adapter  # noqa: E402
from hindsight.llm.cache import ResponseCache  # noqa: E402
from hindsight.llm.gateway import ModelGateway  # noqa: E402
from hindsight.orchestrator.journal import StepJournal  # noqa: E402
from hindsight.orchestrator.workflows import ReplayConfig, Workflow  # noqa: E402
from hindsight.settings import settings  # noqa: E402


def split_ledger_predictions(
    dossiers: list[dict[str, Any]], drug: str, as_of: str, run_id: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Separate novel ledger predictions from ALREADY_LABELED items (excluded from ledger)."""
    kept: list[dict[str, Any]] = []
    already_labeled: list[dict[str, Any]] = []
    for dos in dossiers:
        dec = str(dos.get("decision") or "").upper()
        if dec == "JUDGE_FAILED":
            continue
        st = dos.get("stats") or {}
        entry = {
            "drug": drug,
            "pt": dos.get("event"),
            "as_of": as_of,
            "decision": dos.get("decision"),
            "confidence": dos.get("confidence"),
            "stats": {
                "a": (st.get("counts") or {}).get("a"),
                "prr": st.get("prr"),
                "ic025": st.get("ic025"),
            },
            "evidence_ids": dos.get("evidence_ids", []),
            "dossier_id": dos.get("dossier_id"),
            "run_id": run_id,
        }
        if dec == "ALREADY_LABELED":
            already_labeled.append(entry)
        else:
            kept.append(entry)
    return kept, already_labeled


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default=str(ROOT / "configs" / "final.yaml"))
    parser.add_argument("--amendment", default=str(ROOT / "PROTOCOL_AMENDMENT.md"))
    parser.add_argument("--as-of", default="2026-09-30")
    parser.add_argument("--split", choices=["dev", "all"], default="dev")
    parser.add_argument("--max-drugs", type=int, default=5)
    parser.add_argument("--k", type=int, default=1)
    parser.add_argument("--lag-days", type=int, default=None)
    parser.add_argument("--skip-live-apis", action="store_true")
    args = parser.parse_args(argv)

    loaded_cfg = load_final_config(args.config)
    cfg_sha256 = loaded_cfg.sha256
    ok_hash, hash_err = verify_config_hash(cfg_sha256, args.amendment)
    if not ok_hash:
        print(f"make_ledger: refusing run ({hash_err}).")
        return 1
    cfg_kwargs = loaded_cfg.eval_replay_overrides()
    args.lag_days = int(
        args.lag_days if args.lag_days is not None else loaded_cfg.data.get("lag_days", 90)
    )
    print(f"make_ledger: config={loaded_cfg.path} sha256={cfg_sha256}")

    if args.split == "all" and not os.environ.get("PROTOCOL_FROZEN_COMMIT"):
        print("make_ledger: refusing --split all without PROTOCOL_FROZEN_COMMIT.")
        return 1

    data_dir = ROOT / settings.data_dir
    split = load_split(ROOT / settings.results_dir / "split.json")
    dev_set = {str(d).upper() for d in split.get("dev", [])}
    test_set = {str(d).upper() for d in split.get("test", [])}
    cohort = [
        c
        for c in split.get("cohort", [])
        if args.split == "all" or str(c.get("ingredient", "")).upper() in dev_set
    ]
    if args.max_drugs > 0:
        cohort = cohort[: args.max_drugs]
    drug_names = [str(c.get("ingredient", "")).upper() for c in cohort]
    if args.split == "dev":
        assert_dev_only(drug_names, test_set)

    umls = get_umls_index(settings.umls_data_dir)
    aliases = umls.build_drug_aliases(cohort)

    print(
        f"make_ledger: slicing FAERS at as_of={args.as_of} (lag_days={args.lag_days}) "
        f"for {len(drug_names)} drugs..."
    )
    views = AsOfViews(":memory:")
    views.register_faers_tree(data_dir / "faers_parquet")
    bundle = views.build_as_of_faers_bundle(
        args.as_of, cohort_aliases=aliases, lag_days=args.lag_days
    )
    views.close()
    print(f"make_ledger: sliced {len(bundle.get('demo', []))} matching cases.")

    keys = {
        "google": settings.google_api_key,
        "anthropic": settings.anthropic_api_key,
        "openai": settings.openai_api_key,
    }
    p0, _, _ = settings.model_for_role("judge")
    k0 = keys.get(p0, "")
    if not k0:
        print("make_ledger: missing API key for judge provider.")
        return 1
    primary = build_adapter(p0, api_key=k0, google_api_mode=settings.google_api_mode)
    adapter_cache: dict[str, BaseAdapter] = {p0: primary}
    by_role: dict[str, BaseAdapter] = {}
    for role in (
        "triage",
        "label",
        "literature",
        "skeptic",
        "mechanism",
        "advocate",
        "judge",
        "writer",
    ):
        rp, _, _ = settings.model_for_role(role)
        if keys.get(rp):
            if rp not in adapter_cache:
                adapter_cache[rp] = build_adapter(
                    rp, api_key=keys[rp], google_api_mode=settings.google_api_mode
                )
            by_role[role] = adapter_cache[rp]

    dm = (
        None
        if args.skip_live_apis
        else DailyMedClient(cache_dir=data_dir / "dailymed_cache")
    )
    pm = (
        None
        if args.skip_live_apis
        else PubMedClient(
            api_key=settings.ncbi_api_key or None, cache_dir=data_dir / "pubmed_cache"
        )
    )
    setids = {str(c.get("ingredient", "")).upper(): str(c.get("setid") or "") for c in cohort}
    brands = {str(c.get("ingredient", "")).upper(): str(c.get("brand") or "") for c in cohort}
    lit_helper = LiteratureAgent(ModelGateway(adapter=primary))

    gw = TimeLockGateway(str(data_dir / "gateway.db"))
    eng = create_engine(f"sqlite:///{(data_dir / 'hindsight.db').as_posix()}")
    journal = StepJournal(eng)
    mg = ModelGateway(
        adapter=primary,
        cache=ResponseCache(ROOT / settings.cache_dir),
        budget_tokens=settings.budget_tokens,
        budget_cost_usd=settings.budget_cost_usd,
    )
    wf = Workflow(
        gateway=gw,
        model_gateway=mg,
        journal=journal,
        umls_index=umls,
        adapters_by_role=by_role,
    )

    predictions: list[dict[str, Any]] = []
    already_labeled_excluded: list[dict[str, Any]] = []
    total_cost = 0.0
    total_tokens = 0
    total_rej = 0
    total_judge_failed = 0
    try:
        for c in cohort:
            d_up = str(c.get("ingredient", "")).upper()
            d_cls = str(c.get("drug_class") or "")
            d_brand = brands.get(d_up, "")

            def _fetch_pm(
                dn: str,
                ev: str,
                T: str,
                _brand: str = d_brand,
            ) -> list[dict[str, Any]]:
                assert pm is not None
                d_syns = [_brand] if _brand else []
                ev_syns = umls.pt_synonyms(ev, limit=4) if umls.available else []
                qs = lit_helper.build_queries(
                    strip_salt_name(dn), ev, drug_synonyms=d_syns, event_synonyms=ev_syns
                )
                q_str = qs[0] if qs else f'"{strip_salt_name(dn)}"[tiab] AND "{ev}"[tiab]'
                return pm.search_and_fetch(q_str, maxdate=T, retmax=10)

            res = wf.replay(
                ReplayConfig(
                    drug_set=[d_up],
                    T=args.as_of,
                    alert_budget_k=args.k,
                    lag_days=args.lag_days,
                    arm="B3",
                    drug_classes={d_up: d_cls} if d_cls else {},
                    **cfg_kwargs,
                ),
                faers_bundle=bundle,
                drug_aliases={d_up: aliases.get(d_up, {d_up})},
                label_fetcher=(
                    (lambda dn, T: dm.fetch_label_as_of(dn, T, setid=setids.get(dn) or None))
                    if dm
                    else None
                ),
                pubmed_fetcher=_fetch_pm if pm else None,
            )
            ms = res.get("model_stats") or {}
            total_cost += float(ms.get("total_cost_usd", 0.0))
            total_tokens += int(ms.get("total_tokens", 0))
            total_rej += int(res.get("verifier_rejections", 0))
            total_judge_failed += int(res.get("judge_failed_count", 0))
            kept_preds, excluded_lbl = split_ledger_predictions(
                res.get("dossiers", []), d_up, args.as_of, str(res.get("run_id") or "")
            )
            predictions.extend(kept_preds)
            already_labeled_excluded.extend(excluded_lbl)
    finally:
        if dm:
            dm.close()
        if pm:
            pm.close()
        gw.close()
        eng.dispose()

    today_s = dt.date.today().isoformat()
    out_file = ROOT / settings.ledger_dir / today_s / "predictions.json"
    info = write_predictions(out_file, predictions, as_of=args.as_of)
    ok = verify_predictions(out_file, info["sha256"])
    print(
        json.dumps(
            {
                "split": args.split,
                "as_of": args.as_of,
                "config_sha256": cfg_sha256,
                "drugs_run": drug_names,
                "predictions": len(predictions),
                "judge_failed_excluded": total_judge_failed,
                "already_labeled_excluded": len(already_labeled_excluded),
                "already_labeled_events": [
                    f"{e['drug']}:{e['pt']}" for e in already_labeled_excluded
                ],
                "total_tokens": total_tokens,
                "total_cost_usd": round(total_cost, 6),
                "verifier_rejections": total_rej,
                "sha256": info["sha256"],
                "sha256_verified": ok,
                "path": info["path"],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
