"""Step 3: Fair AGENT vs RANDOM (5 seeds) vs ALL comparison using frozen Skeptic outputs.

For each eligible dossier i (excluding SKEPTIC_FAILED / ADVOCATE_FAILED / JUDGE_FAILED /
ALREADY_LABELED):
- Reuses the single frozen Skeptic output and strips `test_request` from objections.
- Turns off Advocate counter-tests and reruns ONLY Advocate and Judge per arm.
- Uses default test parameters (`params={}`) and default menu failure rules in all arms.
- Reports the Skeptic's own chosen parameters and commitments separately.
- Averages RANDOM seeds within each drug FIRST before drug-level paired bootstrap (2,000x).
"""

from __future__ import annotations

import datetime as dt
import random
from collections import defaultdict
from typing import Any

from hindsight.agents.advocate import AdvocateAgent
from hindsight.agents.judge import JudgeAgent
from hindsight.core.ids import input_hash
from hindsight.eval.metrics import bootstrap_ci, paired_bootstrap_diff
from hindsight.orchestrator.commitments import (
    default_commitment_for_test,
    enforce_commitments,
    evaluate_commitment,
)
from hindsight.orchestrator.worker import StepResult, Worker
from hindsight.orchestrator.workflows import ALL_FALSIFICATION_TESTS, Workflow
from hindsight.verifier.check import Verifier

DEFAULT_RANDOM_SEEDS: tuple[int, ...] = (11, 22, 33, 44, 55)
_EXCLUDED_DECISIONS: frozenset[str] = frozenset(
    {"ALREADY_LABELED", "SKEPTIC_FAILED", "ADVOCATE_FAILED", "JUDGE_FAILED"}
)


def strip_test_requests_from_objections(objections: list[Any]) -> list[dict[str, Any]]:
    """Return objection copies with `test_request` and `commitment` removed."""
    cleaned: list[dict[str, Any]] = []
    for ob in objections:
        if not isinstance(ob, dict):
            continue
        cleaned.append(
            {k: v for k, v in ob.items() if k not in ("test_request", "commitment")}
        )
    return cleaned


def _extract_agent_tests_and_params(skeptic_out: dict[str, Any]) -> list[dict[str, Any]]:
    reqs = list(skeptic_out.get("test_request") or [])
    for ob in skeptic_out.get("objections") or []:
        if isinstance(ob, dict) and isinstance(ob.get("test_request"), dict):
            reqs.append(ob["test_request"])
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for r in reqs:
        if not isinstance(r, dict):
            continue
        tname = str(r.get("test_name") or "").strip()
        if tname in ALL_FALSIFICATION_TESTS and tname not in seen:
            seen.add(tname)
            out.append({"test_name": tname, "params": dict(r.get("params") or {})})
        if len(out) >= 3:
            break
    return out


def _run_default_test(
    wf: Workflow,
    *,
    run_id: str,
    step_lbl: str,
    as_of: str,
    drug_up: str,
    ev_name: str,
    tname: str,
    faers_bundle: dict[str, Any],
    feat: dict[str, Any],
    lit_items: list[dict[str, Any]],
    d_aliases: set[str],
    lag_days: int,
) -> dict[str, Any] | None:
    cases = list(faers_bundle.get("demo", []))
    drug_rows = list(faers_bundle.get("drug", []))
    reac_rows = list(faers_bundle.get("reac", []))
    indi_rows = list(faers_bundle.get("indi", []))
    ther_rows = list(faers_bundle.get("ther", []))
    try:
        if tname == "indication_matched_prr":
            ind_val = next(
                (str(r.get("indi_pt") or "").strip() for r in indi_rows if r.get("indi_pt")),
                "",
            )
            resp = wf.gateway.indication_matched_prr(
                run_id, step_lbl, as_of,
                drug=drug_up, event=ev_name, indication=ind_val,
                cases=cases, drug_rows=drug_rows, reac_rows=reac_rows,
                indi_rows=indi_rows, target_aliases=d_aliases, lag_days=lag_days,
            )
        elif tname == "exclude_cosuspect":
            top_co = feat.get("top_co_suspects") or []
            co_val = (
                str(top_co[0].get("drug") or "")
                if top_co and isinstance(top_co[0], dict)
                else ""
            )
            resp = wf.gateway.exclude_cosuspect(
                run_id, step_lbl, as_of,
                drug=drug_up, event=ev_name, cosuspect_drug=co_val,
                cases=cases, drug_rows=drug_rows, reac_rows=reac_rows,
                target_aliases=d_aliases, lag_days=lag_days,
            )
        elif tname == "reporter_stratified":
            resp = wf.gateway.reporter_stratified(
                run_id, step_lbl, as_of,
                drug=drug_up, event=ev_name,
                cases=cases, drug_rows=drug_rows, reac_rows=reac_rows,
                target_aliases=d_aliases, lag_days=lag_days,
            )
        elif tname == "dechallenge_rechallenge":
            resp = wf.gateway.dechallenge_rechallenge(
                run_id, step_lbl, as_of,
                drug=drug_up, event=ev_name,
                cases=cases, drug_rows=drug_rows, reac_rows=reac_rows,
                target_aliases=d_aliases, lag_days=lag_days,
            )
        elif tname == "time_to_onset":
            resp = wf.gateway.time_to_onset(
                run_id, step_lbl, as_of,
                drug=drug_up, event=ev_name,
                cases=cases, drug_rows=drug_rows, reac_rows=reac_rows,
                ther_rows=ther_rows, target_aliases=d_aliases, lag_days=lag_days,
            )
        elif tname == "duplicate_robust":
            resp = wf.gateway.duplicate_robust(
                run_id, step_lbl, as_of,
                drug=drug_up, event=ev_name,
                cases=cases, drug_rows=drug_rows, reac_rows=reac_rows,
                target_aliases=d_aliases, lag_days=lag_days,
            )
        elif tname == "stimulated_reporting":
            resp = wf.gateway.stimulated_reporting(
                run_id, step_lbl, as_of,
                drug=drug_up, event=ev_name,
                quarterly_counts=list(feat.get("quarterly_counts") or []),
                pubmed_records=lit_items,
            )
        else:
            return None
        return resp.items[0] if resp.items else None
    except Exception:
        return None


def _run_advocate_judge_for_tests(
    wf: Workflow,
    *,
    worker: Worker,
    run_id: str,
    arm_tag: str,
    as_of: str,
    drug_up: str,
    ev_name: str,
    dossier: dict[str, Any],
    clean_objections: list[dict[str, Any]],
    test_names: list[str],
    faers_bundle: dict[str, Any],
    d_aliases: set[str],
    lag_days: int,
) -> dict[str, Any]:
    st_match = dict(dossier.get("stats") or {})
    feat = dict(dossier.get("features") or {})
    label_out = dict(dossier.get("label") or {})
    lit_out = dict(dossier.get("literature") or {})
    mech_out = dict(dossier.get("mechanism") or {})
    lit_items = [
        ev for ev in (lit_out.get("evidence") or []) if isinstance(ev, dict)
    ]
    executed: list[dict[str, Any]] = []
    comm_evals: list[dict[str, Any]] = []
    for idx, tname in enumerate(test_names, start=1):
        tr = _run_default_test(
            wf,
            run_id=run_id,
            step_lbl=f"fc_{arm_tag}_{idx}:{drug_up}:{ev_name}",
            as_of=as_of,
            drug_up=drug_up,
            ev_name=ev_name,
            tname=tname,
            faers_bundle=faers_bundle,
            feat=feat,
            lit_items=lit_items,
            d_aliases=d_aliases,
            lag_days=lag_days,
        )
        if tr is not None:
            executed.append(tr)
        comm = default_commitment_for_test(tname, params={})
        comm_evals.append(evaluate_commitment(comm, tr))

    verifier = Verifier(wf.gateway, stats_store=st_match, profiler_store=feat)
    adv_agent = AdvocateAgent(wf.model_gateway, *wf._agent_cfg("advocate"))
    judge_agent = JudgeAgent(wf.model_gateway, *wf._agent_cfg("judge"))
    all_eids = [
        x
        for x in [
            str(st_match.get("evidence_id", "")),
            str(feat.get("evidence_id", "")),
            *[str(e) for e in (label_out.get("evidence_ids") or [])],
            *[str(e.get("evidence_id", "")) for e in lit_items],
            *[str(e) for e in (mech_out.get("evidence_ids") or [])],
            *[str(t.get("evidence_id", "")) for t in executed],
        ]
        if x
    ]

    def _adv() -> StepResult:
        if not clean_objections and not executed:
            return StepResult(
                data={"rebuttals": [], "overall_assessment": "No objections.", "counter_tests": []}
            )
        try:
            out = adv_agent.run(
                verifier=verifier,
                run_id=run_id,
                objections=clean_objections,
                evidence=all_eids,
                test_results=executed,
                falsification_enabled=False,  # counter-tests strictly disabled
                as_of=as_of,
            )
            return StepResult(data=out.model_dump())
        except Exception as exc:
            return StepResult(
                data={"status": "ADVOCATE_FAILED", "rebuttals": [], "counter_tests": []},
                failed=True,
                error=f"{type(exc).__name__}: {exc}",
            )

    adv_res = worker.run_step(
        f"advocate_{arm_tag}:{drug_up}:{ev_name}",
        input_hash(run_id, arm_tag, drug_up, ev_name, as_of, "adv", *test_names),
        _adv,
    )
    if isinstance(adv_res, dict) and str(adv_res.get("status", "")).upper() == "ADVOCATE_FAILED":
        return {
            "drug": drug_up,
            "event": ev_name,
            "as_of": as_of,
            "arm": arm_tag,
            "k_i": len(test_names),
            "test_names": list(test_names),
            "verdict_raw": "ADVOCATE_FAILED",
            "verdict_enforced": "ADVOCATE_FAILED",
            "override_attempt": False,
            "commitments": comm_evals,
            "exclude_from_paired": True,
        }

    def _jdg() -> StepResult:
        try:
            out = judge_agent.run(
                verifier=verifier,
                run_id=run_id,
                drug=drug_up,
                event=ev_name,
                stats=st_match,
                features=feat,
                objections=clean_objections,
                rebuttals=(
                    adv_res.get("rebuttals", []) if isinstance(adv_res, dict) else []
                ),
                test_results=executed,
                require_test_evidence=bool(executed),
                label=label_out,
                literature=lit_out,
                mechanism=mech_out,
                as_of=as_of,
            )
            out.ic025 = float(st_match.get("ic025") or 0.0)
            out.a = int((st_match.get("counts") or {}).get("a", 0))
            return StepResult(data=out.model_dump())
        except Exception as exc:
            return StepResult(
                data={"decision": "JUDGE_FAILED", "confidence": "low"},
                failed=True,
                error=f"{type(exc).__name__}: {exc}",
            )

    jdg_res = worker.run_step(
        f"judge_{arm_tag}:{drug_up}:{ev_name}",
        input_hash(run_id, arm_tag, drug_up, ev_name, as_of, "jdg", *test_names),
        _jdg,
    )
    raw = str((jdg_res or {}).get("decision") or "JUDGE_FAILED").upper()
    if raw == "JUDGE_FAILED":
        return {
            "drug": drug_up,
            "event": ev_name,
            "as_of": as_of,
            "arm": arm_tag,
            "k_i": len(test_names),
            "test_names": list(test_names),
            "verdict_raw": "JUDGE_FAILED",
            "verdict_enforced": "JUDGE_FAILED",
            "override_attempt": False,
            "commitments": comm_evals,
            "exclude_from_paired": True,
        }
    enf = enforce_commitments(raw, comm_evals)
    return {
        "drug": drug_up,
        "event": ev_name,
        "as_of": as_of,
        "arm": arm_tag,
        "k_i": len(test_names),
        "test_names": list(test_names),
        "verdict_raw": enf["verdict_raw"],
        "verdict_enforced": enf["verdict_enforced"],
        "override_attempt": enf["override_attempt"],
        "commitments": comm_evals,
        "exclude_from_paired": False,
    }


def run_fair_comparison(
    wf: Workflow,
    base_dossiers: list[dict[str, Any]],
    *,
    faers_bundle: dict[str, Any],
    drug_aliases_map: dict[str, set[str]] | None = None,
    seeds: tuple[int, ...] = DEFAULT_RANDOM_SEEDS,
    lag_days: int = 90,
    run_id_prefix: str = "fair_cmp",
) -> dict[str, Any]:
    """Run AGENT vs RANDOM (5 seeds) vs ALL using frozen Skeptic outputs and default rules."""
    agent_records: list[dict[str, Any]] = []
    all_records: list[dict[str, Any]] = []
    random_records_by_seed: dict[int, list[dict[str, Any]]] = {s: [] for s in seeds}
    agent_own_report: list[dict[str, Any]] = []
    excluded_dossiers: list[dict[str, str]] = []

    for dos in base_dossiers:
        drug_up = str(dos.get("drug") or "").upper()
        ev_name = str(dos.get("event") or "").lower()
        as_of = str(dos.get("as_of") or "")
        dec_up = str(dos.get("decision") or "").upper()
        if dos.get("exclude_from_paired") or dec_up in _EXCLUDED_DECISIONS:
            excluded_dossiers.append({"drug": drug_up, "event": ev_name, "reason": dec_up})
            continue
        skeptic_out = dict(dos.get("skeptic") or {})
        clean_objs = strip_test_requests_from_objections(
            list(skeptic_out.get("objections") or [])
        )
        chosen_with_params = _extract_agent_tests_and_params(skeptic_out)
        agent_tests = [x["test_name"] for x in chosen_with_params]
        k_i = len(agent_tests)
        # Report Skeptic's own chosen parameters & commitments separately
        agent_own_report.append(
            {
                "drug": drug_up,
                "event": ev_name,
                "as_of": as_of,
                "k_i": k_i,
                "agent_params": chosen_with_params,
                "agent_commitments": list(dos.get("commitments") or []),
            }
        )
        d_aliases = (drug_aliases_map or {}).get(drug_up, {drug_up})
        rid = f"{run_id_prefix}_{input_hash(drug_up, ev_name, as_of)[:12]}"
        wf.journal.create_run(rid, as_of, 28_000_000, 16.0, arm="FAIR_CMP")
        worker = Worker(wf.journal, rid)

        agent_records.append(
            _run_advocate_judge_for_tests(
                wf, worker=worker, run_id=rid, arm_tag="AGENT", as_of=as_of,
                drug_up=drug_up, ev_name=ev_name, dossier=dos,
                clean_objections=clean_objs, test_names=agent_tests,
                faers_bundle=faers_bundle, d_aliases=d_aliases, lag_days=lag_days,
            )
        )
        all_records.append(
            _run_advocate_judge_for_tests(
                wf, worker=worker, run_id=rid, arm_tag="ALL", as_of=as_of,
                drug_up=drug_up, ev_name=ev_name, dossier=dos,
                clean_objections=clean_objs, test_names=list(ALL_FALSIFICATION_TESTS),
                faers_bundle=faers_bundle, d_aliases=d_aliases, lag_days=lag_days,
            )
        )
        for seed in seeds:
            rng = random.Random(f"{seed}:{as_of}:{drug_up}:{ev_name}")
            rand_tests = rng.sample(list(ALL_FALSIFICATION_TESTS), k=k_i)
            random_records_by_seed[seed].append(
                _run_advocate_judge_for_tests(
                    wf, worker=worker, run_id=rid, arm_tag=f"RANDOM_s{seed}", as_of=as_of,
                    drug_up=drug_up, ev_name=ev_name, dossier=dos,
                    clean_objections=clean_objs, test_names=rand_tests,
                    faers_bundle=faers_bundle, d_aliases=d_aliases, lag_days=lag_days,
                )
            )
        wf.journal.finish_run(rid, "completed", {"arm": "FAIR_CMP", "k_i": k_i})

    return {
        "seeds": list(seeds),
        "excluded_dossiers": excluded_dossiers,
        "agent_own_params_and_commitments": agent_own_report,
        "AGENT": agent_records,
        "ALL": all_records,
        "RANDOM_by_seed": random_records_by_seed,
    }


def _drug_level_rate_ci(
    by_drug_num_den: dict[str, tuple[int, int]],
) -> dict[str, Any]:
    num = sum(v[0] for v in by_drug_num_den.values())
    den = sum(v[1] for v in by_drug_num_den.values())
    drug_rates = [n / d for n, d in (by_drug_num_den[k] for k in sorted(by_drug_num_den)) if d > 0]
    if den == 0:
        return {"rate": None, "numerator": 0, "denominator": 0, "ci_95": [None, None]}
    lo, hi = bootstrap_ci(drug_rates, n_resamples=2000)
    return {
        "rate": round(num / den, 4),
        "numerator": num,
        "denominator": den,
        "ci_95": [round(lo, 4), round(hi, 4)],
    }


def _label_free_rates(recs: list[dict[str, Any]]) -> dict[str, Any]:
    c_fail: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    ov_d: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    chg_d: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for r in recs:
        du = str(r.get("drug") or "").upper()
        n_fail = 0
        for ce in r.get("commitments") or []:
            st = str(ce.get("status") or "").upper()
            if st in ("FAILED", "SURVIVED"):
                c_fail[du][1] += 1
                if st == "FAILED":
                    c_fail[du][0] += 1
                    n_fail += 1
        if n_fail > 0:
            ov_d[du][1] += 1
            if bool(r.get("override_attempt")):
                ov_d[du][0] += 1
        chg_d[du][1] += 1
        if str(r.get("verdict_raw")) != str(r.get("verdict_enforced")):
            chg_d[du][0] += 1
    return {
        "commitment_failure_rate": _drug_level_rate_ci(
            {k: (v[0], v[1]) for k, v in c_fail.items()}
        ),
        "override_rate": _drug_level_rate_ci({k: (v[0], v[1]) for k, v in ov_d.items()}),
        "verdicts_changed_by_enforcement": _drug_level_rate_ci(
            {k: (v[0], v[1]) for k, v in chg_d.items()}
        ),
    }


def _build_positive_index(
    positives: list[Any],
) -> tuple[set[tuple[str, str]], dict[tuple[str, str], list[dt.date]]]:
    pos_lookup: set[tuple[str, str]] = set()
    pos_dates: dict[tuple[str, str], list[dt.date]] = defaultdict(list)
    for p in positives:
        d_u = str(getattr(p, "drug", "") or p.get("drug", "")).upper()
        lbl_s = str(getattr(p, "label_date", "") or p.get("label_date", ""))[:10]
        ld = dt.date.fromisoformat(lbl_s) if lbl_s else None
        for pt in getattr(p, "pt_set", []) or p.get("pt_set", []):
            key = (d_u, str(pt).lower())
            pos_lookup.add(key)
            if ld is not None:
                pos_dates[key].append(ld)
    return pos_lookup, pos_dates


def _is_true_positive(
    rec: dict[str, Any],
    pos_lookup: set[tuple[str, str]],
    pos_dates: dict[tuple[str, str], list[dt.date]],
) -> bool:
    key = (str(rec.get("drug", "")).upper(), str(rec.get("event", "")).lower())
    as_of_s = str(rec.get("as_of", ""))[:10]
    if key not in pos_lookup or not as_of_s:
        return False
    fd = dt.date.fromisoformat(as_of_s)
    return any(fd < ld for ld in pos_dates.get(key, []))


def _drug_sens_and_fa(
    recs: list[dict[str, Any]],
    pos_lookup: set[tuple[str, str]],
    pos_dates: dict[tuple[str, str], list[dt.date]],
    *,
    use_enforced: bool = True,
) -> dict[str, tuple[float, float]]:
    field = "verdict_enforced" if use_enforced else "verdict_raw"
    pos_hit: dict[str, list[float]] = defaultdict(list)
    fa_cnt: dict[str, float] = defaultdict(float)
    drugs_seen: set[str] = set()
    for r in recs:
        du = str(r.get("drug", "")).upper()
        drugs_seen.add(du)
        inv = str(r.get(field, "")).upper() == "INVESTIGATE"
        if _is_true_positive(r, pos_lookup, pos_dates):
            pos_hit[du].append(1.0 if inv else 0.0)
        elif inv:
            fa_cnt[du] += 1.0
    return {
        d: ((sum(pos_hit[d]) / len(pos_hit[d])) if pos_hit[d] else 0.0, fa_cnt[d])
        for d in sorted(drugs_seen)
    }


def summarize_fair_comparison(
    comparison: dict[str, Any],
    positives: list[Any] | None = None,
) -> dict[str, Any]:
    """Summarize AGENT vs RANDOM (averaged within drug across seeds FIRST) vs ALL."""
    agent_recs = [r for r in comparison.get("AGENT", []) if not r.get("exclude_from_paired")]
    all_recs = [r for r in comparison.get("ALL", []) if not r.get("exclude_from_paired")]
    rand_by_seed: dict[int, list[dict[str, Any]]] = comparison.get("RANDOM_by_seed", {})
    lf = {"AGENT": _label_free_rates(agent_recs), "ALL": _label_free_rates(all_recs)}
    if not positives:
        return {
            "has_reference_set": False,
            "n_dossiers_agent": len(agent_recs),
            "n_dossiers_all": len(all_recs),
            "seeds": list(comparison.get("seeds") or []),
            "label_free": lf,
            "agent_minus_random_sensitivity": None,
            "agent_minus_random_false_alarms": None,
            "false_alarms_removed": None,
            "true_signals_lost": None,
        }

    pos_lookup, pos_dates = _build_positive_index(positives)
    ag_drug = _drug_sens_and_fa(agent_recs, pos_lookup, pos_dates, use_enforced=True)
    rand_seed_drugs: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for recs in rand_by_seed.values():
        clean_r = [r for r in recs if not r.get("exclude_from_paired")]
        for du, vals in _drug_sens_and_fa(clean_r, pos_lookup, pos_dates).items():
            rand_seed_drugs[du].append(vals)
    common_drugs = sorted(set(ag_drug) & set(rand_seed_drugs))
    ag_sens = [ag_drug[d][0] for d in common_drugs]
    rd_sens = [
        sum(v[0] for v in rand_seed_drugs[d]) / len(rand_seed_drugs[d])
        for d in common_drugs
    ]
    ag_fa = [ag_drug[d][1] for d in common_drugs]
    rd_fa = [
        sum(v[1] for v in rand_seed_drugs[d]) / len(rand_seed_drugs[d])
        for d in common_drugs
    ]
    fa_removed = 0
    ts_lost = 0
    for r in agent_recs:
        raw_inv = str(r.get("verdict_raw", "")).upper() == "INVESTIGATE"
        enf_inv = str(r.get("verdict_enforced", "")).upper() == "INVESTIGATE"
        if raw_inv and not enf_inv:
            if _is_true_positive(r, pos_lookup, pos_dates):
                ts_lost += 1
            else:
                fa_removed += 1
    return {
        "has_reference_set": True,
        "n_dossiers_agent": len(agent_recs),
        "n_dossiers_all": len(all_recs),
        "seeds": list(comparison.get("seeds") or []),
        "label_free": lf,
        "agent_minus_random_sensitivity": paired_bootstrap_diff(ag_sens, rd_sens),
        "agent_minus_random_false_alarms": paired_bootstrap_diff(ag_fa, rd_fa),
        "false_alarms_removed": fa_removed,
        "true_signals_lost": ts_lost,
    }


__all__ = [
    "DEFAULT_RANDOM_SEEDS",
    "run_fair_comparison",
    "strip_test_requests_from_objections",
    "summarize_fair_comparison",
]
