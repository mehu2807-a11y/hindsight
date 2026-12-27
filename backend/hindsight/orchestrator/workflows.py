"""Workflows: full 10-step durable replay(drug_set, T, config)."""

from __future__ import annotations

import datetime as dt
import random
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import create_engine

from hindsight.agents.advocate import AdvocateAgent
from hindsight.agents.judge import JudgeAgent, priority_key
from hindsight.agents.label import LabelAgent
from hindsight.agents.literature import LiteratureAgent
from hindsight.agents.mechanism import MechanismAgent
from hindsight.agents.retrospective import RetrospectiveAgent
from hindsight.agents.skeptic import SkepticAgent
from hindsight.agents.triage import TriageAgent
from hindsight.agents.writer import DossierWriterAgent
from hindsight.core.ids import input_hash
from hindsight.core.ids import run_id as new_run_id
from hindsight.data.cohort.definitions import mask_drug_text
from hindsight.data.faers.normalize import normalize_drug_text
from hindsight.data.umls.loader import UmlsIndex, get_umls_index
from hindsight.gateway.audit import time_lock_receipt
from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.llm.adapters import FakeAdapter
from hindsight.llm.gateway import ModelGateway, ModelMismatchError
from hindsight.memory.store import LessonStore
from hindsight.orchestrator.budgets import Budget
from hindsight.orchestrator.commitments import (
    Commitment,
    commitment_sha256,
    enforce_commitments,
    evaluate_commitment,
)
from hindsight.orchestrator.journal import StepJournal
from hindsight.orchestrator.self_grade import grade_prediction_checks, summarize_self_grades
from hindsight.orchestrator.worker import StepResult, Worker
from hindsight.pipeline.context import StepContext
from hindsight.pipeline.registry import get_step
from hindsight.pipeline.steps import register_all_steps
from hindsight.profiler import features as profiler_features
from hindsight.provenance.merkle import compute_merkle_root
from hindsight.settings import settings
from hindsight.stats.batch import compute_cohort_signals_with_context
from hindsight.stats.filters import build_drug_top_indications, classify_stage_a_candidate
from hindsight.verifier.check import Verifier


@dataclass
class ReplayConfig:
    drug_set: list[str]
    T: str
    alert_budget_k: int = 10
    lag_days: int = 90
    arm: str = "B3"  # B0, B1, B2, B3, A1, A2, P, M
    budget_tokens: int = 1_000_000
    budget_cost_usd: float = 100.0
    budget_wall_clock_seconds: int = 3600
    lease_seconds: float = 300.0
    run_id: str = ""
    masked_id_map: dict[str, str] = field(default_factory=dict)
    drug_classes: dict[str, str] = field(default_factory=dict)
    # Stage A/B hyperparameters (defaults match configs/final.yaml)
    candidate_rule: str = "union"  # evans, ic025, union, all
    a_min: int = 3
    ic025_threshold: float = 0.0
    prr_threshold: float = 2.0
    triage_pool_size: int = 50
    drug_roles: tuple[str, ...] = ("PS", "SS")
    cusum_h: float = 4.0
    priority_order: str = "ic025_then_a"  # ic025_then_a, a_then_ic025
    debate_rounds: int = 1
    max_abstracts: int = 5
    skeptic_severity_threshold: int = 2
    judge_mode: str = "free"  # free, checklist
    judge_samples: int = 1
    judge_temperature: float = 0.0
    # Deterministic Stage A non-ADR artefact filters (logged to gateway audit)
    enable_stage_a_filters: bool = True
    indication_overlap_max: float = 0.35
    filter_product_issues: bool = True
    filter_progression: bool = True
    filter_indication: bool = True
    # Agency ablation controls (B3F_RAND / B3F_ALL)
    rand_test_budget: int = 3
    rand_seed: int = 42
    # Dual-model Judge abstention (B3F_ABSTAIN)
    enable_dual_judge: bool = False
    judge_secondary_model_id: str = ""
    config_sha256: str = ""


ALL_FALSIFICATION_TESTS: tuple[str, ...] = (
    "indication_matched_prr",
    "exclude_cosuspect",
    "reporter_stratified",
    "dechallenge_rechallenge",
    "time_to_onset",
    "duplicate_robust",
    "stimulated_reporting",
)


@dataclass
class EvalConfig:
    protocol_id: str
    arm: str  # B0, B1, B2, B3, A1, A2, P, M
    dev_or_test: str = "dev"
    alert_budget_k: int = 10
    lag_days: int = 90


def _step_meta(agent: Any) -> dict[str, Any]:
    lc = getattr(agent, "last_call", None)
    if lc is None:
        return {}
    return {
        "model_id": lc.model_id,
        "served_model": lc.served_model,
        "tokens": lc.tokens,
        "cost_usd": lc.cost_usd,
        "cache_hit": lc.cache_hit,
        "model_ms": int(round(float(getattr(lc, "latency_s", 0.0) or 0.0) * 1000.0)),
    }


_TRACKED_AGENT_ROLES: frozenset[str] = frozenset(
    {
        "triage",
        "label",
        "literature",
        "skeptic",
        "mechanism",
        "advocate",
        "judge",
        "judge_secondary",
    }
)


def _summarize_role_steps(
    journal: StepJournal, run_id: str
) -> tuple[dict[str, int], dict[str, int], dict[str, int], dict[str, int]]:
    attempts: Counter[str] = Counter()
    failures: Counter[str] = Counter()
    timings_by_role: Counter[str] = Counter()
    step_timings: dict[str, int] = {}
    for step in journal.list_steps(run_id):
        ms = int(step.timing_ms or 0)
        step_timings[step.step_name] = ms
        role = step.step_name.split(":", 1)[0].strip()
        timings_by_role[role] += ms
        if role not in _TRACKED_AGENT_ROLES:
            continue
        attempts[role] += 1
        if step.status == "failed":
            failures[role] += 1
    return (
        dict(sorted(attempts.items())),
        dict(sorted(failures.items())),
        dict(sorted(timings_by_role.items())),
        step_timings,
    )


def _index_by_case(rows: list[dict[str, Any]]) -> dict[int, list[dict[str, Any]]]:
    out: dict[int, list[dict[str, Any]]] = {}
    for r in rows:
        cid = r.get("caseid")
        if cid is not None:
            out.setdefault(int(cid), []).append(r)
    return out


class Workflow:
    def __init__(
        self,
        gateway: TimeLockGateway | None = None,
        model_gateway: ModelGateway | None = None,
        journal: StepJournal | None = None,
        umls_index: UmlsIndex | None = None,
        adapters_by_role: dict[str, Any] | None = None,
        lesson_store: LessonStore | None = None,
        judge_secondary_adapter: Any = None,
    ):
        self.gateway = gateway or TimeLockGateway(":memory:")
        self.model_gateway = model_gateway or ModelGateway(adapter=FakeAdapter())
        self.journal = journal or StepJournal(create_engine("sqlite:///:memory:"))
        self.umls_index = umls_index
        self.adapters_by_role = adapters_by_role or {}
        self.lesson_store = lesson_store
        self.judge_secondary_adapter = judge_secondary_adapter

    def _agent_cfg(self, role: str) -> tuple[str | None, Any]:
        if isinstance(self.model_gateway.adapter, FakeAdapter):
            return None, None
        _, mid, _ = settings.model_for_role(role)
        return mid, self.adapters_by_role.get(role)

    def replay(
        self,
        config: ReplayConfig,
        faers_bundle: dict[str, Any] | None = None,
        labels_by_drug: dict[str, dict[str, Any]] | None = None,
        pubmed_by_pair: dict[tuple[str, str], list[dict[str, Any]]] | None = None,
        class_srlc_entries: list[dict[str, Any]] | None = None,
        placebo_swaps: dict[str, dict[str, Any]] | None = None,
        drug_aliases: dict[str, set[str]] | None = None,
        label_fetcher: Callable[[str, str], dict[str, Any] | None] | None = None,
        pubmed_fetcher: Callable[[str, str, str], list[dict[str, Any]]] | None = None,
        public_srlc_entries: list[dict[str, Any]] | None = None,
        prior_dossiers: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Execute full 10-step durable pharmacovigilance replay under strict time lock."""
        rid = config.run_id or new_run_id()
        as_of = config.T
        arm = config.arm.upper()
        stats_start = (
            self.model_gateway.stats.total_calls,
            self.model_gateway.stats.total_tokens,
            self.model_gateway.stats.total_cost_usd,
            self.model_gateway.stats.cache_hits,
            self.model_gateway.stats.errors,
        )
        history_start = len(self.model_gateway.history)
        bundle = faers_bundle or {}
        labels = {k.upper(): v for k, v in (labels_by_drug or {}).items()}
        pubmed_map = {(k[0].upper(), k[1].lower()): v for k, v in (pubmed_by_pair or {}).items()}
        swaps: dict[str, dict[str, Any]] = placebo_swaps or {}

        budget = Budget(
            tokens=config.budget_tokens,
            cost_usd=config.budget_cost_usd,
            wall_clock_seconds=config.budget_wall_clock_seconds,
        )
        budget.start()
        is_fake_adapter = isinstance(self.model_gateway.adapter, FakeAdapter)
        role_models_meta = {
            r: {
                "provider": "fake" if is_fake_adapter else settings.model_for_role(r)[0],
                "model_id": (
                    "fake-deterministic" if is_fake_adapter else settings.model_for_role(r)[1]
                ),
            }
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
        self.journal.create_run(
            run_id=rid,
            as_of=as_of,
            budget_tokens=config.budget_tokens,
            budget_cost_usd=config.budget_cost_usd,
            arm=arm,
            lag_days=config.lag_days,
            config_sha256=config.config_sha256,
            role_models=role_models_meta,
            mode="fake" if is_fake_adapter else "live",
        )
        worker = Worker(self.journal, rid, lease_seconds=config.lease_seconds)

        # 1. Case view through shared registered @step("case_view") (same code as worker.py)
        register_all_steps()
        step_ctx = StepContext(
            run_id=rid,
            as_of=as_of,
            arm=arm,
            lag_days=config.lag_days,
            gateway=self.gateway,
            model_gateway=self.model_gateway,
            journal=self.journal,
            umls_index=self.umls_index,
        )
        demo_rows = list(bundle.get("demo", []))
        deleted_ids = sorted(int(x) for x in bundle.get("deleted_caseids", []))
        case_res = worker.run_step(
            "case_view",
            input_hash(rid, as_of, config.lag_days, len(demo_rows)),
            lambda: StepResult(
                data=list(
                    get_step("case_view")
                    .execute(
                        step_ctx,
                        {
                            "as_of": as_of,
                            "lag_days": config.lag_days,
                            "demo_rows": demo_rows,
                            "deleted_caseids": deleted_ids,
                        },
                    )
                    .cases
                )
            ),
        )
        as_of_case_list = case_res if isinstance(case_res, list) else []
        drug_rows = list(bundle.get("drug", []))
        reac_rows = list(bundle.get("reac", []))
        outc_rows = list(bundle.get("outc", []))
        indi_rows = list(bundle.get("indi", []))
        rpsr_rows = list(bundle.get("rpsr", []))
        ther_rows = list(bundle.get("ther", []))

        # 2. Signal Miner through shared registered @step("miner") (same code as worker.py)
        umls = (
            self.umls_index
            if self.umls_index is not None
            else get_umls_index(settings.umls_data_dir)
        )
        step_ctx.umls_index = umls
        resolved_aliases = umls.build_drug_aliases([{"ingredient": d} for d in config.drug_set])
        if drug_aliases:
            for dk, syns in drug_aliases.items():
                resolved_aliases.setdefault(dk.upper(), {dk.upper()}).update(
                    s.upper() for s in syns
                )

        batch_ctx = compute_cohort_signals_with_context(
            as_of=as_of,
            cases=as_of_case_list,
            drug_rows=drug_rows,
            reac_rows=reac_rows,
            cohort_drugs=config.drug_set,
            roles=config.drug_roles,
            aliases=resolved_aliases,
            min_a=max(1, int(config.a_min)),
            precomputed_marginals=bundle.get("precomputed_marginals"),
        )

        def _run_miner() -> StepResult:
            m_out = get_step("miner").execute(
                step_ctx,
                {
                    "as_of": as_of,
                    "drug_set": list(config.drug_set),
                    "cases": as_of_case_list,
                    "drug_rows": drug_rows,
                    "reac_rows": reac_rows,
                    "drug_roles": list(config.drug_roles),
                    "drug_aliases": {
                        dk: sorted(syns) for dk, syns in resolved_aliases.items()
                    },
                    "a_min": int(config.a_min),
                    "precomputed_marginals": bundle.get("precomputed_marginals"),
                },
            )
            return StepResult(data=dict(m_out.signals_by_drug))

        signals_by_drug = worker.run_step(
            "signal_miner", input_hash(rid, as_of, *config.drug_set), _run_miner
        )
        if not isinstance(signals_by_drug, dict):
            signals_by_drug = {}

        drugs_by_pid: dict[int, set[str]] = batch_ctx["drugs_by_pid"]
        events_by_pid: dict[int, set[str]] = batch_ctx.get("events_by_pid", {})
        drug_marginals: dict[str, int] = batch_ctx["drug_marginals"]
        event_marginals: dict[str, int] = batch_ctx["event_marginals"]
        total_as_of_cases: int = int(batch_ctx["total_as_of_cases"])

        drugs_by_case = _index_by_case(drug_rows)
        indi_by_case = _index_by_case(indi_rows)
        rpsr_by_case = _index_by_case(rpsr_rows)
        outc_by_case = _index_by_case(outc_rows)
        reac_by_case = _index_by_case(reac_rows)
        cases_by_pid = {
            int(c["primaryid"]): c for c in as_of_case_list if c.get("primaryid") is not None
        }

        verifier = Verifier(self.gateway)
        dossiers: list[dict[str, Any]] = []
        partial_reason: str | None = None
        stage_a_dismissed_by_reason: Counter[str] = Counter()
        not_reviewed_budget_cap = 0

        triage_agent = TriageAgent(self.model_gateway, *self._agent_cfg("triage"))
        label_agent = LabelAgent(self.model_gateway, *self._agent_cfg("label"))
        lit_agent = LiteratureAgent(self.model_gateway, *self._agent_cfg("literature"))
        mech_agent = MechanismAgent(self.model_gateway, *self._agent_cfg("mechanism"))
        skeptic_agent = SkepticAgent(self.model_gateway, *self._agent_cfg("skeptic"))
        advocate_agent = AdvocateAgent(self.model_gateway, *self._agent_cfg("advocate"))
        judge_agent = JudgeAgent(self.model_gateway, *self._agent_cfg("judge"))
        writer_agent = DossierWriterAgent(self.model_gateway, *self._agent_cfg("writer"))
        retro_agent = RetrospectiveAgent(self.model_gateway, *self._agent_cfg("writer"))
        use_falsification = arm in ("B3F", "B3FM", "B3F_ALL", "B3F_RAND", "B3F_ABSTAIN")
        agent_selects_tests = arm in ("B3F", "B3FM", "B3F_ABSTAIN")
        use_dual_judge = bool(config.enable_dual_judge or arm == "B3F_ABSTAIN")
        use_memory = arm == "B3FM" and self.lesson_store is not None
        active_lessons: list[str] = []

        def _execute_falsification_req(
            req: dict[str, Any],
            drug_up: str,
            ev_name: str,
            d_aliases_set: set[str],
            feat_dict: dict[str, Any],
            lit_items_list: list[dict[str, Any]],
            step_lbl: str,
        ) -> dict[str, Any] | None:
            tname = str(req.get("test_name") or "").strip()
            params = dict(req.get("params") or {})
            try:
                if tname == "indication_matched_prr":
                    ind_val = str(params.get("indication") or "")
                    if not ind_val:
                        for ir in indi_rows:
                            ipt = str(ir.get("indi_pt") or "").strip()
                            if ipt:
                                ind_val = ipt
                                break
                    resp = self.gateway.indication_matched_prr(
                        rid,
                        step_lbl,
                        as_of,
                        drug=drug_up,
                        event=ev_name,
                        indication=ind_val,
                        cases=as_of_case_list,
                        drug_rows=drug_rows,
                        reac_rows=reac_rows,
                        indi_rows=indi_rows,
                        target_aliases=d_aliases_set,
                        lag_days=config.lag_days,
                    )
                elif tname == "exclude_cosuspect":
                    co_val = str(params.get("cosuspect_drug") or "")
                    if not co_val:
                        top_co = feat_dict.get("top_co_suspects") or []
                        if top_co and isinstance(top_co[0], dict):
                            co_val = str(top_co[0].get("drug") or "")
                    resp = self.gateway.exclude_cosuspect(
                        rid,
                        step_lbl,
                        as_of,
                        drug=drug_up,
                        event=ev_name,
                        cosuspect_drug=co_val,
                        cases=as_of_case_list,
                        drug_rows=drug_rows,
                        reac_rows=reac_rows,
                        target_aliases=d_aliases_set,
                        lag_days=config.lag_days,
                    )
                elif tname == "reporter_stratified":
                    resp = self.gateway.reporter_stratified(
                        rid,
                        step_lbl,
                        as_of,
                        drug=drug_up,
                        event=ev_name,
                        cases=as_of_case_list,
                        drug_rows=drug_rows,
                        reac_rows=reac_rows,
                        target_aliases=d_aliases_set,
                        lag_days=config.lag_days,
                    )
                elif tname == "dechallenge_rechallenge":
                    resp = self.gateway.dechallenge_rechallenge(
                        rid,
                        step_lbl,
                        as_of,
                        drug=drug_up,
                        event=ev_name,
                        cases=as_of_case_list,
                        drug_rows=drug_rows,
                        reac_rows=reac_rows,
                        target_aliases=d_aliases_set,
                        lag_days=config.lag_days,
                    )
                elif tname == "time_to_onset":
                    resp = self.gateway.time_to_onset(
                        rid,
                        step_lbl,
                        as_of,
                        drug=drug_up,
                        event=ev_name,
                        cases=as_of_case_list,
                        drug_rows=drug_rows,
                        reac_rows=reac_rows,
                        ther_rows=ther_rows,
                        target_aliases=d_aliases_set,
                        lag_days=config.lag_days,
                    )
                elif tname == "duplicate_robust":
                    resp = self.gateway.duplicate_robust(
                        rid,
                        step_lbl,
                        as_of,
                        drug=drug_up,
                        event=ev_name,
                        cases=as_of_case_list,
                        drug_rows=drug_rows,
                        reac_rows=reac_rows,
                        target_aliases=d_aliases_set,
                        lag_days=config.lag_days,
                    )
                elif tname == "stimulated_reporting":
                    resp = self.gateway.stimulated_reporting(
                        rid,
                        step_lbl,
                        as_of,
                        drug=drug_up,
                        event=ev_name,
                        quarterly_counts=list(feat_dict.get("quarterly_counts") or []),
                        pubmed_records=lit_items_list,
                    )
                else:
                    return None
                return resp.items[0] if resp.items else None
            except (ValueError, KeyError, TypeError, ZeroDivisionError) as exc:
                self.gateway._audit(
                    rid, step_lbl, tname or "falsification", "error", as_of, 0, 0,
                    f"{type(exc).__name__}: {exc}",
                )
                return None
            except Exception as exc:
                self.gateway._audit(
                    rid, step_lbl, tname or "falsification", "unexpected_error", as_of, 0, 0,
                    f"{type(exc).__name__}: {exc}",
                )
                return None

        for drug_name in config.drug_set:
            d_up = drug_name.upper()
            cand_signals = signals_by_drug.get(d_up, [])
            masked_name = config.masked_id_map.get(d_up, d_up) if arm == "M" else d_up
            drug_class = config.drug_classes.get(d_up, "")

            if arm == "B0":
                qual_b0 = [x for x in cand_signals if x.get("evans_signal")]
                not_reviewed_budget_cap += max(0, len(qual_b0) - config.alert_budget_k)
                for s in qual_b0[: config.alert_budget_k]:
                    dossiers.append(
                        {
                            "dossier_id": input_hash(rid, d_up, s["event"], as_of, arm)[:16],
                            "run_id": rid,
                            "drug": d_up,
                            "event": s["event"],
                            "as_of": as_of,
                            "decision": "INVESTIGATE",
                            "confidence": "medium",
                            "priority_score": [
                                3,
                                2,
                                float(s.get("ic025") or 0.0),
                                int(s["counts"]["a"]),
                            ],
                            "stats": s,
                            "evidence_ids": [s.get("evidence_id", "")],
                            "time_lock_receipt": time_lock_receipt(self.gateway, rid),
                        }
                    )
                continue

            if arm == "B1":
                qual_b1 = [x for x in cand_signals if x.get("ic_signal")]
                not_reviewed_budget_cap += max(0, len(qual_b1) - config.alert_budget_k)
                for s in qual_b1[: config.alert_budget_k]:
                    dossiers.append(
                        {
                            "dossier_id": input_hash(rid, d_up, s["event"], as_of, arm)[:16],
                            "run_id": rid,
                            "drug": d_up,
                            "event": s["event"],
                            "as_of": as_of,
                            "decision": "INVESTIGATE",
                            "confidence": "medium",
                            "priority_score": [
                                3,
                                2,
                                float(s.get("ic025") or 0.0),
                                int(s["counts"]["a"]),
                            ],
                            "stats": s,
                            "evidence_ids": [s.get("evidence_id", "")],
                            "time_lock_receipt": time_lock_receipt(self.gateway, rid),
                        }
                    )
                continue

            # 3. Case Profiler
            def _passes_cand_rule(sig: dict[str, Any]) -> bool:
                a_c = int(sig.get("counts", {}).get("a", 0))
                if a_c < config.a_min:
                    return False
                ic_v = sig.get("ic025")
                prr_v = sig.get("prr")
                chi2_v = sig.get("chi2")
                is_ev = (
                    prr_v is not None
                    and float(prr_v) >= config.prr_threshold
                    and chi2_v is not None
                    and float(chi2_v) >= 4.0
                    and a_c >= max(3, config.a_min)
                )
                is_ic = ic_v is not None and float(ic_v) > config.ic025_threshold
                rule = config.candidate_rule.lower()
                if rule == "evans":
                    return is_ev
                if rule == "ic025":
                    return is_ic
                if rule == "union":
                    return is_ev or is_ic
                return True

            if arm == "B2":
                b1_pool = [s for s in cand_signals if s.get("ic_signal")]
            else:
                b1_pool = [s for s in cand_signals if _passes_cand_rule(s)]

            # Stage A deterministic non-ADR artefact filters (indication, recall, progression)
            filtered_summary: list[dict[str, Any]] = []
            if config.enable_stage_a_filters and arm not in ("B0", "B1"):
                d_case_ids: set[int] = set()
                pair_case_ids_map: dict[str, set[int]] = {}
                for pid_val, ds_set in drugs_by_pid.items():
                    if d_up not in ds_set:
                        continue
                    c_row = cases_by_pid.get(pid_val)
                    if c_row is None or c_row.get("caseid") is None:
                        continue
                    cid_int = int(c_row["caseid"])
                    d_case_ids.add(cid_int)
                    for ev_pt in events_by_pid.get(pid_val, ()):
                        pair_case_ids_map.setdefault(ev_pt, set()).add(cid_int)
                top_ind = build_drug_top_indications(d_case_ids, indi_by_case)
                kept_pool: list[dict[str, Any]] = []
                # Evaluate top candidates first (avoid synonym lookups across thousands of rare PTs)
                for s in b1_pool:
                    ev_pt = str(s["event"]).lower()
                    ev_syns_f = (
                        umls.pt_synonyms(ev_pt, limit=12)
                        if (
                            umls.available
                            and len(kept_pool) < max(config.triage_pool_size * 2, 60)
                        )
                        else []
                    )
                    drop_reason, ind_frac = classify_stage_a_candidate(
                        event=ev_pt,
                        pair_case_ids=pair_case_ids_map.get(ev_pt, set()),
                        indications_by_case=indi_by_case,
                        drug_top_indications=top_ind,
                        event_synonyms=ev_syns_f,
                        indication_overlap_max=config.indication_overlap_max,
                        filter_product_issues=config.filter_product_issues,
                        filter_progression=config.filter_progression,
                        filter_indication=config.filter_indication,
                    )
                    s["indication_overlap"] = ind_frac
                    if drop_reason:
                        filtered_summary.append({"event": ev_pt, "reason": drop_reason})
                    else:
                        kept_pool.append(s)
                if filtered_summary:
                    self.gateway._audit(
                        rid,
                        f"stage_a_filter:{d_up}",
                        "stage_a_filter",
                        f"top_ind={[x[0] for x in top_ind[:3]]}",
                        as_of,
                        len(kept_pool),
                        len(filtered_summary),
                        "; ".join(
                            f"{f['event']}={f['reason']}" for f in filtered_summary[:8]
                        ),
                    )
                # Preserve non-empty safety fallback only if every single candidate was dropped
                if kept_pool or not b1_pool:
                    for _fa in filtered_summary:
                        stage_a_dismissed_by_reason[str(_fa.get("reason") or "filtered")] += 1
                    b1_pool = kept_pool
            if config.priority_order == "a_then_ic025":
                b1_pool = sorted(
                    b1_pool,
                    key=lambda x: (
                        int(x.get("counts", {}).get("a", 0)),
                        float(x.get("ic025") or -999.0),
                    ),
                    reverse=True,
                )
            profile_map: dict[str, dict[str, Any]] = {}
            d_aliases = resolved_aliases.get(d_up, {d_up})
            for s in b1_pool[: max(config.alert_budget_k * 2, 20)]:
                ev_name = str(s["event"])
                ev_syns = umls.pt_synonyms(ev_name, limit=20) if umls.available else []
                matching_cases = [
                    cases_by_pid[int(r["primaryid"])]
                    for r in reac_rows
                    if (r.get("pt") or "").strip().lower() == ev_name
                    and r.get("primaryid") is not None
                    and int(r["primaryid"]) in cases_by_pid
                    and (
                        d_up in drugs_by_pid.get(int(r["primaryid"]), set())
                        or any(
                            (d.get("prod_ai") or d.get("drugname") or "").strip().upper()
                            in d_aliases
                            and d.get("role_cod") in ("PS", "SS")
                            for d in drugs_by_case.get(
                                int(cases_by_pid[int(r["primaryid"])]["caseid"]), []
                            )
                        )
                    )
                ]
                co_event_counts: Counter[str] = Counter()
                for mc in matching_cases:
                    cid = int(mc["caseid"])
                    seen_co_case: set[str] = set()
                    for dr in drugs_by_case.get(cid, []):
                        if dr.get("role_cod") not in ("PS", "SS"):
                            continue
                        cand = normalize_drug_text(dr.get("prod_ai") or dr.get("drugname"))
                        if cand and cand not in d_aliases and cand not in seen_co_case:
                            co_event_counts[cand] += 1
                            seen_co_case.add(cand)
                class_items: list[dict[str, Any]] = []
                if class_srlc_entries:
                    class_resp = self.gateway.class_srlc(
                        rid, "case_profiler", as_of, d_up, drug_class, class_srlc_entries
                    )
                    class_items = class_resp.items
                feat = profiler_features.compute(
                    drug=d_up,
                    event=ev_name,
                    as_of=as_of,
                    cases=matching_cases,
                    drugs_by_case=drugs_by_case,
                    indications_by_case=indi_by_case,
                    sources_by_case=rpsr_by_case,
                    outcomes_by_case=outc_by_case,
                    reactions_by_case=reac_by_case,
                    drug_marginals=drug_marginals,
                    event_total_cases=event_marginals.get(ev_name, len(matching_cases)),
                    total_as_of_cases=total_as_of_cases,
                    co_suspect_event_counts=dict(co_event_counts),
                    class_srlc_items=class_items,
                    target_drug_aliases=d_aliases,
                    event_synonyms=ev_syns,
                )
                feid = self.gateway.store_computed_evidence(
                    rid, "case_profiler", f"profiler:{d_up}:{ev_name}", as_of, feat
                )
                feat["evidence_id"] = feid
                profile_map[ev_name] = feat

            # 4. Triage
            triage_pool = b1_pool[: max(config.alert_budget_k * 5, config.triage_pool_size)]
            triage_input_sigs = [
                {
                    **s,
                    "drug": masked_name if arm == "M" else d_up,
                    "a": s["counts"]["a"],
                    "evidence_ids": [
                        e
                        for e in (
                            s.get("evidence_id", ""),
                            profile_map.get(s["event"], {}).get("evidence_id", ""),
                        )
                        if e
                    ],
                }
                for s in triage_pool
            ]

            def _run_triage(
                sigs: list[dict[str, Any]] = triage_input_sigs,
                drug_key: str = d_up,
            ) -> StepResult:
                triage_agent.last_call = None
                if not sigs:
                    return StepResult(data={"signals": [], "fallback_used": False})
                try:
                    out = triage_agent.run(
                        verifier=verifier,
                        run_id=rid,
                        signals=sigs,
                        budget_k=config.alert_budget_k,
                        as_of=as_of,
                    )
                    if not out.signals:
                        fb_empty = triage_agent.fallback(sigs, config.alert_budget_k)
                        return StepResult(data=fb_empty.model_dump(), **_step_meta(triage_agent))
                    return StepResult(
                        data={
                            "signals": [
                                s.model_dump()
                                for s in out.signals[: config.alert_budget_k]
                            ],
                            "fallback_used": out.fallback_used,
                        },
                        **_step_meta(triage_agent),
                    )
                except ModelMismatchError:
                    raise
                except Exception as exc:
                    fb = triage_agent.fallback(sigs, config.alert_budget_k)
                    payload = fb.model_dump()
                    payload.update(
                        {
                            "step_failed": True,
                            "error_type": type(exc).__name__,
                            "error": str(exc)[:300],
                        }
                    )
                    return StepResult(
                        data=payload,
                        failed=True,
                        error=f"{type(exc).__name__}: {exc}",
                        **_step_meta(triage_agent),
                    )

            triage_res = worker.run_step(
                f"triage:{d_up}",
                input_hash(rid, d_up, as_of, arm, len(triage_input_sigs)),
                _run_triage,
            )
            chosen = triage_res.get("signals", []) if isinstance(triage_res, dict) else []

            produced_before_drug = len(dossiers)
            if arm == "B2":
                for ts in chosen[: config.alert_budget_k]:
                    ev_n = str(ts.get("event", ""))
                    st_match: dict[str, Any] = next(
                        (x for x in cand_signals if x["event"] == ev_n), {}
                    )
                    dossiers.append(
                        {
                            "dossier_id": input_hash(rid, d_up, ev_n, as_of, arm)[:16],
                            "run_id": rid,
                            "drug": d_up,
                            "event": ev_n,
                            "as_of": as_of,
                            "decision": "INVESTIGATE",
                            "confidence": "medium",
                            "priority_score": [
                                3,
                                2,
                                float(st_match.get("ic025") or 0.0),
                                int(st_match.get("counts", {}).get("a", 0)),
                            ],
                            "stats": st_match,
                            "evidence_ids": ts.get("evidence_ids", []),
                            "time_lock_receipt": time_lock_receipt(self.gateway, rid),
                        }
                    )
                not_reviewed_budget_cap += max(
                    0, len(b1_pool) - (len(dossiers) - produced_before_drug)
                )
                continue

            if arm == "NAMES_ONLY":
                for ts in chosen[: config.alert_budget_k]:
                    ev_n = str(ts.get("event", "")).lower()

                    def _step_names_only(du: str = d_up, evn: str = ev_n) -> StepResult:
                        judge_agent.last_call = None
                        try:
                            out = judge_agent.run(
                                verifier=None,
                                run_id=rid,
                                drug=du,
                                event=evn,
                                stats={},
                                features={},
                                objections=[],
                                rebuttals=[],
                                test_results=[],
                                require_test_evidence=False,
                                label={},
                                literature={},
                                mechanism={},
                                names_only=True,
                                as_of=as_of,
                            )
                            out.ic025 = 0.0
                            out.a = 0
                            return StepResult(data=out.model_dump(), **_step_meta(judge_agent))
                        except ModelMismatchError:
                            raise
                        except Exception as exc:
                            return StepResult(
                                data={
                                    "decision": "JUDGE_FAILED",
                                    "confidence": "low",
                                    "error_type": type(exc).__name__,
                                    "error": str(exc)[:300],
                                    "reasons": [],
                                    "ic025": 0.0,
                                    "a": 0,
                                    "p_label_change_24m": 0.0,
                                },
                                failed=True,
                                error=f"{type(exc).__name__}: {exc}",
                                **_step_meta(judge_agent),
                            )

                    no_out = worker.run_step(
                        f"judge:{d_up}:{ev_n}",
                        input_hash(rid, d_up, ev_n, as_of, "names_only"),
                        _step_names_only,
                    )
                    jd = dict(no_out) if isinstance(no_out, dict) else {"decision": "JUDGE_FAILED"}
                    dec_no = str(jd.get("decision") or "JUDGE_FAILED").upper()
                    dos_no: dict[str, Any] = {
                        "dossier_id": input_hash(rid, d_up, ev_n, as_of, arm)[:16],
                        "run_id": rid,
                        "drug": d_up,
                        "event": ev_n,
                        "as_of": as_of,
                        "decision": dec_no,
                        "verdict_raw": dec_no,
                        "verdict_enforced": dec_no,
                        "override_attempt": False,
                        "confidence": str(jd.get("confidence") or "low"),
                        "p_label_change_24m": float(jd.get("p_label_change_24m") or 0.0),
                        "priority_score": list(priority_key(jd)),
                        "exclude_from_paired": dec_no == "JUDGE_FAILED",
                        "evidence_ids": [],
                        "names_only": True,
                        "judge": jd,
                        "time_lock_receipt": time_lock_receipt(self.gateway, rid),
                    }
                    self.journal.save_dossier(dos_no, run_id=rid)
                    dossiers.append(dos_no)
                not_reviewed_budget_cap += max(
                    0, len(b1_pool) - (len(dossiers) - produced_before_drug)
                )
                continue

            # 5. Fan-out per triaged signal
            for ts in chosen[: config.alert_budget_k]:
                reason_exhausted = budget.exhaustion_reason(
                    self.model_gateway.stats.total_tokens,
                    self.model_gateway.stats.total_cost_usd,
                )
                if reason_exhausted:
                    partial_reason = reason_exhausted
                    break

                ev_name = str(ts.get("event", "")).lower()
                st_match = next((x for x in cand_signals if x["event"] == ev_name), {})
                feat = profile_map.get(ev_name, {})
                verifier.stats_store = st_match
                verifier.profiler_store = feat

                raw_label = labels.get(d_up)
                if raw_label is None and label_fetcher is not None:
                    raw_label = label_fetcher(d_up, as_of)
                label_gw_resp = self.gateway.label_version(
                    rid, f"label:{d_up}:{ev_name}", as_of, raw_label
                )
                label_rec = label_gw_resp.items[0] if label_gw_resp.items else None
                if arm == "M" and label_rec:
                    label_rec = {
                        **label_rec,
                        "_content": mask_drug_text(
                            str(label_rec.get("_content", "")), d_up, masked_name
                        ),
                    }

                lit_raw: list[dict[str, Any]] = []
                if arm != "A2":
                    if arm == "P" and d_up in swaps:
                        lit_raw = list(swaps[d_up].get("pubmed", []))
                    elif (d_up, ev_name) in pubmed_map:
                        lit_raw = list(pubmed_map.get((d_up, ev_name), []))
                    elif pubmed_fetcher is not None:
                        lit_raw = list(pubmed_fetcher(d_up, ev_name, as_of))
                lit_gw_resp = self.gateway.pubmed_records(
                    rid, f"literature:{d_up}:{ev_name}", as_of, lit_raw
                )
                lit_items = lit_gw_resp.items
                if arm == "M":
                    lit_items = [
                        {
                            **it,
                            "title": mask_drug_text(str(it.get("title", "")), d_up, masked_name),
                            "abstract": mask_drug_text(
                                str(it.get("abstract", "")), d_up, masked_name
                            ),
                        }
                        for it in lit_items
                    ]

                ev_syns_step = umls.pt_synonyms(ev_name, limit=20) if umls.available else []
                d_syns_step = (
                    umls.drug_synonyms(d_up, limit=10)
                    if (umls.available and arm != "M")
                    else []
                )
                mech_hint = (
                    "; ".join(umls.drug_mechanisms(d_up, limit=5))
                    if (umls.available and arm != "M")
                    else ""
                )

                mech_evidence: list[dict[str, Any]] = []
                if arm == "P" and d_up in swaps:
                    mech_evidence = list(swaps[d_up].get("mechanism_evidence", []))
                else:
                    meta_drug_label = masked_name if arm == "M" else d_up
                    meta_text = (
                        f"Drug: {meta_drug_label}; "
                        f"Drug Class: {drug_class or 'unknown'}; "
                        f"Mechanism (as of {as_of}): {mech_hint or 'none'}"
                    )
                    meta_resp = self.gateway.drug_metadata(
                        rid,
                        f"mechanism:{d_up}:{ev_name}",
                        as_of,
                        {
                            "drug": meta_drug_label,
                            "drug_class": drug_class,
                            "mechanism": mech_hint,
                            "_content": meta_text,
                        },
                    )
                    if meta_resp.evidence_ids:
                        mech_evidence.append(
                            {"evidence_id": meta_resp.evidence_ids[0], "text": meta_text}
                        )
                    if label_rec:
                        sec_map = label_rec.get("sections") or {}
                        lbl_excerpt = ""
                        for sec_key in (
                            "clinical_pharmacology",
                            "mechanism_of_action",
                            "boxed_warning",
                            "warnings_and_precautions",
                            "adverse_reactions",
                        ):
                            val = sec_map.get(sec_key)
                            if val:
                                lbl_excerpt = f"[{sec_key}] {str(val)[:1000]}"
                                break
                        if not lbl_excerpt:
                            lbl_excerpt = str(label_rec.get("_content", ""))[:1200]
                        mech_evidence.append(
                            {
                                "evidence_id": label_rec.get("evidence_id", ""),
                                "text": lbl_excerpt,
                            }
                        )
                    for it in lit_items[:3]:
                        mech_evidence.append(
                            {
                                "evidence_id": it.get("evidence_id", ""),
                                "text": str(it.get("abstract", ""))[:400],
                            }
                        )

                def _step_label(
                    lrec: dict[str, Any] | None = label_rec,
                    evn: str = ev_name,
                    esyns: list[str] = ev_syns_step,
                ) -> StepResult:
                    label_agent.last_call = None
                    try:
                        out = label_agent.investigate(
                            label_record=lrec,
                            event=evn,
                            as_of=as_of,
                            synonyms=esyns,
                            verifier=verifier,
                            run_id=rid,
                        )
                        return StepResult(data=out.model_dump(), **_step_meta(label_agent))
                    except ModelMismatchError:
                        raise
                    except Exception as exc:
                        return StepResult(
                            data={
                                "status": "UNKNOWN",
                                "section": "",
                                "quote": "",
                                "evidence_ids": [],
                                "injections_neutralized": [],
                                "step_failed": True,
                                "error_type": type(exc).__name__,
                                "error": str(exc)[:300],
                            },
                            failed=True,
                            error=f"{type(exc).__name__}: {exc}",
                            **_step_meta(label_agent),
                        )

                def _step_lit(
                    litems: list[dict[str, Any]] = lit_items,
                    evn: str = ev_name,
                    d_vis: str = masked_name if arm == "M" else d_up,
                    dsyns: list[str] = d_syns_step,
                    esyns: list[str] = ev_syns_step,
                ) -> StepResult:
                    if arm == "A2":
                        return StepResult(
                            data={
                                "queries": [],
                                "evidence": [],
                                "summary": "Literature disabled in ablation A2.",
                                "injections_neutralized": [],
                            }
                        )
                    lit_agent.last_call = None
                    q_list = lit_agent.build_queries(
                        d_vis, evn, drug_synonyms=dsyns, event_synonyms=esyns
                    )
                    try:
                        out = lit_agent.investigate(
                            drug=d_vis,
                            event=evn,
                            as_of=as_of,
                            abstracts=litems,
                            queries=q_list,
                            verifier=verifier,
                            run_id=rid,
                        )
                        return StepResult(data=out.model_dump(), **_step_meta(lit_agent))
                    except ModelMismatchError:
                        raise
                    except Exception as exc:
                        return StepResult(
                            data={
                                "queries": q_list,
                                "evidence": [],
                                "summary": f"Literature step failed ({type(exc).__name__}).",
                                "injections_neutralized": [],
                                "step_failed": True,
                                "error_type": type(exc).__name__,
                                "error": str(exc)[:300],
                            },
                            failed=True,
                            error=f"{type(exc).__name__}: {exc}",
                            **_step_meta(lit_agent),
                        )

                def _step_mech(
                    mev: list[dict[str, Any]] = mech_evidence,
                    evn: str = ev_name,
                    d_vis: str = masked_name if arm == "M" else d_up,
                    d_cls: str = drug_class,
                    m_hint: str = mech_hint,
                ) -> StepResult:
                    mech_agent.last_call = None
                    try:
                        out = mech_agent.run(
                            verifier=verifier,
                            run_id=rid,
                            drug=d_vis,
                            drug_class=d_cls,
                            mechanism=m_hint,
                            event=evn,
                            evidence=mev,
                            as_of=as_of,
                        )
                        return StepResult(data=out.model_dump(), **_step_meta(mech_agent))
                    except ModelMismatchError:
                        raise
                    except Exception as exc:
                        return StepResult(
                            data={
                                "plausibility": "unknown",
                                "rationale": "Insufficient mechanistic evidence.",
                                "quote": "",
                                "evidence_ids": [],
                                "step_failed": True,
                                "error_type": type(exc).__name__,
                                "error": str(exc)[:300],
                            },
                            failed=True,
                            error=f"{type(exc).__name__}: {exc}",
                            **_step_meta(mech_agent),
                        )

                with ThreadPoolExecutor(max_workers=3) as pool:
                    fut_lab = pool.submit(
                        worker.run_step,
                        f"label:{d_up}:{ev_name}",
                        input_hash(rid, d_up, ev_name, as_of, "label", arm),
                        _step_label,
                    )
                    fut_lit = pool.submit(
                        worker.run_step,
                        f"literature:{d_up}:{ev_name}",
                        input_hash(rid, d_up, ev_name, as_of, "lit", arm),
                        _step_lit,
                    )
                    fut_mech = pool.submit(
                        worker.run_step,
                        f"mechanism:{d_up}:{ev_name}",
                        input_hash(rid, d_up, ev_name, as_of, "mech", arm),
                        _step_mech,
                    )
                    label_out = fut_lab.result()
                    lit_out = fut_lit.result()
                    mech_out = fut_mech.result()

                is_already_labeled = (
                    isinstance(label_out, dict)
                    and str(label_out.get("status", "")).upper() == "LABELED"
                )
                executed_tests: list[dict[str, Any]] = []
                if use_memory and self.lesson_store is not None:
                    active_lessons = [
                        ls.text
                        for ls in self.lesson_store.retrieve(
                            as_of=as_of,
                            query=f"{d_up} {ev_name}",
                            drug_class=drug_class,
                            top_k=3,
                        )
                    ]
                sk_failed = False
                adv_failed = False
                commitment_evals: list[dict[str, Any]] = []
                if is_already_labeled:
                    sec_lbl = str(label_out.get("section") or "").strip()
                    lbl_eids = list(label_out.get("evidence_ids") or [])
                    skeptic_out: Any = {"objections": [], "test_request": []}
                    advocate_out: Any = {
                        "rebuttals": [],
                        "overall_assessment": "Skipped: event already labeled at T.",
                        "counter_tests": [],
                    }
                    judge_dict: dict[str, Any] = {
                        "decision": "ALREADY_LABELED",
                        "confidence": "high",
                        "reasons": [
                            {
                                "reason": (
                                    f"Already labeled in {sec_lbl}"
                                    if sec_lbl
                                    else "Already labeled in FDA SPL as of T"
                                ),
                                "evidence_ids": lbl_eids,
                            }
                        ],
                        "ic025": float(st_match.get("ic025") or 0.0),
                        "a": int(st_match.get("counts", {}).get("a", 0)),
                        "p_label_change_24m": 0.0,
                        "cited_test_evidence_ids": [],
                    }
                else:
                    def _step_skeptic(
                        stm: dict[str, Any] = st_match,
                        ft: dict[str, Any] = feat,
                        lo: Any = label_out,
                        lito: Any = lit_out,
                        lsns: list[str] = active_lessons,
                    ) -> StepResult:
                        if arm == "A1":
                            return StepResult(data={"objections": [], "test_request": []})
                        try:
                            out = skeptic_agent.run(
                                verifier=verifier,
                                run_id=rid,
                                stats=stm,
                                features=ft,
                                label=lo,
                                literature=lito,
                                falsification_enabled=agent_selects_tests,
                                lessons=lsns,
                                as_of=as_of,
                            )
                            return StepResult(
                                data=out.model_dump(),
                                model_id=(
                                    skeptic_agent.last_call.model_id
                                    if skeptic_agent.last_call
                                    else ""
                                ),
                                served_model=(
                                    skeptic_agent.last_call.served_model
                                    if skeptic_agent.last_call
                                    else ""
                                ),
                                tokens=(
                                    skeptic_agent.last_call.tokens if skeptic_agent.last_call else 0
                                ),
                                cost_usd=(
                                    skeptic_agent.last_call.cost_usd
                                    if skeptic_agent.last_call
                                    else 0.0
                                ),
                                cache_hit=(
                                    skeptic_agent.last_call.cache_hit
                                    if skeptic_agent.last_call
                                    else False
                                ),
                            )
                        except ModelMismatchError:
                            raise
                        except Exception as exc:
                            return StepResult(
                                data={
                                    "status": "SKEPTIC_FAILED",
                                    "objections": [],
                                    "test_request": [],
                                    "step_failed": True,
                                    "error_type": type(exc).__name__,
                                    "error": str(exc)[:300],
                                },
                                failed=True,
                                error=f"{type(exc).__name__}: {exc}",
                                **_step_meta(skeptic_agent),
                            )

                    skeptic_out = worker.run_step(
                        f"skeptic:{d_up}:{ev_name}",
                        input_hash(rid, d_up, ev_name, as_of, "skeptic", arm),
                        _step_skeptic,
                    )
                    sk_failed = isinstance(skeptic_out, dict) and (
                        bool(skeptic_out.get("step_failed"))
                        or str(skeptic_out.get("status") or "").upper() == "SKEPTIC_FAILED"
                    )

                    locked_commitments: list[dict[str, Any]] = []
                    commitment_evals = []
                    if agent_selects_tests and isinstance(skeptic_out, dict) and not sk_failed:
                        sk_reqs = list(skeptic_out.get("test_request") or [])
                        for ob in skeptic_out.get("objections") or []:
                            if isinstance(ob, dict) and ob.get("test_request"):
                                sk_reqs.append(ob["test_request"])
                        raw_comms: list[dict[str, Any]] = [
                            c
                            for c in (skeptic_out.get("commitments") or [])
                            if isinstance(c, dict)
                        ]
                        if not raw_comms:
                            for req in sk_reqs[:3]:
                                if isinstance(req, dict) and isinstance(
                                    req.get("commitment"), dict
                                ):
                                    raw_comms.append(req["commitment"])
                        # Step 2c: Validate & journal EVERY commitment BEFORE any test runs.
                        for c_idx, raw_c in enumerate(raw_comms[:3], start=1):
                            try:
                                c_obj = Commitment.model_validate(raw_c)
                            except (ValueError, TypeError):
                                continue
                            c_hash = commitment_sha256(c_obj)

                            def _lock_commitment(
                                co: Commitment = c_obj, ch: str = c_hash
                            ) -> StepResult:
                                return StepResult(
                                    data={
                                        "commitment": co.model_dump(),
                                        "commitment_sha256": ch,
                                        "locked_at": dt.datetime.now(dt.timezone.utc)
                                        .isoformat()
                                        .replace("+00:00", "Z"),
                                    }
                                )

                            locked_rec = worker.run_step(
                                f"commitment_{c_idx}:{d_up}:{ev_name}",
                                input_hash(rid, d_up, ev_name, as_of, c_idx, c_hash),
                                _lock_commitment,
                            )
                            if isinstance(locked_rec, dict):
                                locked_commitments.append(locked_rec)
                        # Execute tests as journaled steps strictly AFTER commitments are locked.
                        for r_idx, req in enumerate(sk_reqs[:3], start=1):
                            if isinstance(req, dict):

                                def _run_sk_test(
                                    rq: dict[str, Any] = req,
                                    ix: int = r_idx,
                                    du: str = d_up,
                                    evn: str = ev_name,
                                    da: set[str] = d_aliases,
                                    ft: dict[str, Any] = feat,
                                    li: list[dict[str, Any]] = lit_items,
                                ) -> StepResult:
                                    return StepResult(
                                        data=_execute_falsification_req(
                                            rq,
                                            du,
                                            evn,
                                            da,
                                            ft,
                                            li,
                                            f"falsify_skeptic_{ix}:{du}:{evn}",
                                        )
                                        or {}
                                    )

                                t_res = worker.run_step(
                                    f"falsify_skeptic_{r_idx}:{d_up}:{ev_name}",
                                    input_hash(
                                        rid,
                                        d_up,
                                        ev_name,
                                        as_of,
                                        r_idx,
                                        str(req.get("test_name") or ""),
                                        arm,
                                    ),
                                    _run_sk_test,
                                )
                                if isinstance(t_res, dict) and t_res.get("test_name"):
                                    executed_tests.append(t_res)
                        for lc in locked_commitments:
                            c_dict = lc.get("commitment") or {}
                            tname = str(c_dict.get("test_name") or "")
                            matched_tr = next(
                                (
                                    tr
                                    for tr in executed_tests
                                    if str(tr.get("test_name") or "") == tname
                                ),
                                None,
                            )
                            ev_res = evaluate_commitment(c_dict, matched_tr)
                            ev_res["locked_at"] = str(lc.get("locked_at") or "")
                            ev_res["test_result"] = matched_tr
                            commitment_evals.append(ev_res)
                    elif arm == "B3F_ALL":
                        for r_idx, tname in enumerate(ALL_FALSIFICATION_TESTS, start=1):
                            t_res = _execute_falsification_req(
                                {"test_name": tname, "params": {}},
                                d_up,
                                ev_name,
                                d_aliases,
                                feat,
                                lit_items,
                                f"falsify_all_{r_idx}:{d_up}:{ev_name}",
                            )
                            if t_res is not None:
                                executed_tests.append(t_res)
                    elif arm == "B3F_RAND":
                        rng = random.Random(f"{config.rand_seed}:{as_of}:{d_up}:{ev_name}")
                        k_rand = min(len(ALL_FALSIFICATION_TESTS), max(0, config.rand_test_budget))
                        chosen = rng.sample(list(ALL_FALSIFICATION_TESTS), k=k_rand)
                        for r_idx, tname in enumerate(chosen, start=1):
                            t_res = _execute_falsification_req(
                                {"test_name": tname, "params": {}},
                                d_up,
                                ev_name,
                                d_aliases,
                                feat,
                                lit_items,
                                f"falsify_rand_{r_idx}:{d_up}:{ev_name}",
                            )
                            if t_res is not None:
                                executed_tests.append(t_res)

                    all_eids_pre = [
                        x
                        for x in [
                            str(st_match.get("evidence_id", "")),
                            str(feat.get("evidence_id", "")),
                            *(
                                [str(e) for e in label_out.get("evidence_ids", [])]
                                if isinstance(label_out, dict)
                                else []
                            ),
                            *(
                                [
                                    str(e.get("evidence_id", ""))
                                    for e in lit_out.get("evidence", [])
                                ]
                                if isinstance(lit_out, dict)
                                else []
                            ),
                            *(
                                [str(e) for e in mech_out.get("evidence_ids", [])]
                                if isinstance(mech_out, dict)
                                else []
                            ),
                            *[str(tr.get("evidence_id", "")) for tr in executed_tests],
                        ]
                        if x
                    ]

                    def _step_advocate(
                        so: Any = skeptic_out,
                        eids: list[str] = all_eids_pre,
                        et: list[dict[str, Any]] = executed_tests,
                    ) -> StepResult:
                        objs = so.get("objections", []) if isinstance(so, dict) else []
                        if not objs and not et:
                            return StepResult(
                                data={
                                    "rebuttals": [],
                                    "overall_assessment": "No Skeptic objections to rebut.",
                                    "counter_tests": [],
                                }
                            )
                        try:
                            out = advocate_agent.run(
                                verifier=verifier,
                                run_id=rid,
                                objections=objs,
                                evidence=eids,
                                test_results=et,
                                falsification_enabled=agent_selects_tests,
                                as_of=as_of,
                            )
                            return StepResult(
                                data=out.model_dump(),
                                model_id=(
                                    advocate_agent.last_call.model_id
                                    if advocate_agent.last_call
                                    else ""
                                ),
                                served_model=(
                                    advocate_agent.last_call.served_model
                                    if advocate_agent.last_call
                                    else ""
                                ),
                                tokens=(
                                    advocate_agent.last_call.tokens
                                    if advocate_agent.last_call
                                    else 0
                                ),
                                cost_usd=(
                                    advocate_agent.last_call.cost_usd
                                    if advocate_agent.last_call
                                    else 0.0
                                ),
                                cache_hit=(
                                    advocate_agent.last_call.cache_hit
                                    if advocate_agent.last_call
                                    else False
                                ),
                            )
                        except ModelMismatchError:
                            raise
                        except Exception as exc:
                            return StepResult(
                                data={
                                    "status": "ADVOCATE_FAILED",
                                    "rebuttals": [],
                                    "overall_assessment": "See verified stats and case profile.",
                                    "counter_tests": [],
                                    "step_failed": True,
                                    "error_type": type(exc).__name__,
                                    "error": str(exc)[:300],
                                },
                                failed=True,
                                error=f"{type(exc).__name__}: {exc}",
                                **_step_meta(advocate_agent),
                            )

                    if sk_failed:
                        advocate_out = {
                            "status": "SKIPPED_SKEPTIC_FAILED",
                            "rebuttals": [],
                            "overall_assessment": "Skipped: Skeptic call failed.",
                            "counter_tests": [],
                        }
                        adv_failed = False
                    else:
                        advocate_out = worker.run_step(
                            f"advocate:{d_up}:{ev_name}",
                            input_hash(rid, d_up, ev_name, as_of, "advocate", arm),
                            _step_advocate,
                        )
                        adv_failed = isinstance(advocate_out, dict) and (
                            bool(advocate_out.get("step_failed"))
                            or str(advocate_out.get("status") or "").upper() == "ADVOCATE_FAILED"
                        )

                    if agent_selects_tests and isinstance(advocate_out, dict):
                        adv_reqs = list(advocate_out.get("counter_tests") or [])[:2]
                        for r_idx, req in enumerate(adv_reqs, start=1):
                            if isinstance(req, dict):
                                t_res = _execute_falsification_req(
                                    req,
                                    d_up,
                                    ev_name,
                                    d_aliases,
                                    feat,
                                    lit_items,
                                    f"falsify_advocate_{r_idx}:{d_up}:{ev_name}",
                                )
                                if t_res is not None:
                                    executed_tests.append(t_res)

                    def _step_judge(
                        stm: dict[str, Any] = st_match,
                        ft: dict[str, Any] = feat,
                        so: Any = skeptic_out,
                        ao: Any = advocate_out,
                        lo: Any = label_out,
                        lito: Any = lit_out,
                        mo: Any = mech_out,
                        evn: str = ev_name,
                        d_vis: str = masked_name if arm == "M" else d_up,
                        et: list[dict[str, Any]] = executed_tests,
                        lsns: list[str] = active_lessons,
                    ) -> StepResult:
                        try:
                            out = judge_agent.run(
                                verifier=verifier,
                                run_id=rid,
                                drug=d_vis,
                                event=evn,
                                stats=stm,
                                features=ft,
                                objections=(
                                    so.get("objections", []) if isinstance(so, dict) else []
                                ),
                                rebuttals=(
                                    ao.get("rebuttals", []) if isinstance(ao, dict) else []
                                ),
                                test_results=et,
                                require_test_evidence=bool(use_falsification and et),
                                lessons=lsns,
                                label=lo,
                                literature=lito,
                                mechanism=mo,
                                as_of=as_of,
                            )
                            out.ic025 = float(stm.get("ic025") or 0.0)
                            out.a = int(stm.get("counts", {}).get("a", 0))
                            return StepResult(
                                data=out.model_dump(),
                                model_id=(
                                    judge_agent.last_call.model_id if judge_agent.last_call else ""
                                ),
                                served_model=(
                                    judge_agent.last_call.served_model
                                    if judge_agent.last_call
                                    else ""
                                ),
                                tokens=judge_agent.last_call.tokens if judge_agent.last_call else 0,
                                cost_usd=(
                                    judge_agent.last_call.cost_usd if judge_agent.last_call else 0.0
                                ),
                                cache_hit=(
                                    judge_agent.last_call.cache_hit
                                    if judge_agent.last_call
                                    else False
                                ),
                            )
                        except ModelMismatchError:
                            raise
                        except Exception as exc:
                            return StepResult(
                                data={
                                    "decision": "JUDGE_FAILED",
                                    "confidence": "low",
                                    "error_type": type(exc).__name__,
                                    "error": str(exc)[:300],
                                    "reasons": [
                                        {
                                            "reason": (
                                                f"Judge call failed ({type(exc).__name__}); "
                                                "no statistical fallback used"
                                            ),
                                            "evidence_ids": [stm.get("evidence_id", "")],
                                        }
                                    ],
                                    "ic025": float(stm.get("ic025") or 0.0),
                                    "a": int(stm.get("counts", {}).get("a", 0)),
                                    "p_label_change_24m": 0.0,
                                    "cited_test_evidence_ids": [],
                                },
                                failed=True,
                                error=f"{type(exc).__name__}: {exc}",
                                **_step_meta(judge_agent),
                            )

                    if sk_failed:
                        judge_dict = {
                            "decision": "SKEPTIC_FAILED",
                            "confidence": "low",
                            "reasons": [
                                {
                                    "reason": "Skeptic call failed; excluded from paired results",
                                    "evidence_ids": [str(st_match.get("evidence_id", ""))],
                                }
                            ],
                            "ic025": float(st_match.get("ic025") or 0.0),
                            "a": int(st_match.get("counts", {}).get("a", 0)),
                            "p_label_change_24m": 0.0,
                            "cited_test_evidence_ids": [],
                            "exclude_from_paired": True,
                        }
                    elif adv_failed:
                        judge_dict = {
                            "decision": "ADVOCATE_FAILED",
                            "confidence": "low",
                            "reasons": [
                                {
                                    "reason": "Advocate call failed; excluded from paired results",
                                    "evidence_ids": [str(st_match.get("evidence_id", ""))],
                                }
                            ],
                            "ic025": float(st_match.get("ic025") or 0.0),
                            "a": int(st_match.get("counts", {}).get("a", 0)),
                            "p_label_change_24m": 0.0,
                            "cited_test_evidence_ids": [],
                            "exclude_from_paired": True,
                        }
                    else:
                        judge_out = worker.run_step(
                            f"judge:{d_up}:{ev_name}",
                            input_hash(rid, d_up, ev_name, as_of, "judge", arm),
                            _step_judge,
                        )
                        judge_dict = dict(judge_out) if isinstance(judge_out, dict) else {}

                    if use_dual_judge and not sk_failed and not adv_failed:
                        sec_adapter = (
                            self.judge_secondary_adapter
                            or self.adapters_by_role.get("judge_secondary")
                        )
                        sec_model_id = config.judge_secondary_model_id or (
                            "gemini-3.5-flash-lite"
                            if sec_adapter is not None and not isinstance(sec_adapter, FakeAdapter)
                            else None
                        )
                        sec_judge = JudgeAgent(
                            self.model_gateway,
                            model_id=sec_model_id,
                            adapter_override=sec_adapter,
                        )

                        def _step_judge_secondary(
                            stm: dict[str, Any] = st_match,
                            ft: dict[str, Any] = feat,
                            so: Any = skeptic_out,
                            ao: Any = advocate_out,
                            lo: Any = label_out,
                            lito: Any = lit_out,
                            mo: Any = mech_out,
                            evn: str = ev_name,
                            d_vis: str = masked_name if arm == "M" else d_up,
                            et: list[dict[str, Any]] = executed_tests,
                            lsns: list[str] = active_lessons,
                            sj: JudgeAgent = sec_judge,
                        ) -> StepResult:
                            try:
                                out = sj.run(
                                    verifier=verifier,
                                    run_id=rid,
                                    drug=d_vis,
                                    event=evn,
                                    stats=stm,
                                    features=ft,
                                    objections=(
                                        so.get("objections", []) if isinstance(so, dict) else []
                                    ),
                                    rebuttals=(
                                        ao.get("rebuttals", []) if isinstance(ao, dict) else []
                                    ),
                                    test_results=et,
                                    require_test_evidence=bool(use_falsification and et),
                                    lessons=lsns,
                                    label=lo,
                                    literature=lito,
                                    mechanism=mo,
                                    as_of=as_of,
                                )
                                out.ic025 = float(stm.get("ic025") or 0.0)
                                out.a = int(stm.get("counts", {}).get("a", 0))
                                return StepResult(
                                    data=out.model_dump(),
                                    model_id=sj.last_call.model_id if sj.last_call else "",
                                    served_model=(
                                        sj.last_call.served_model if sj.last_call else ""
                                    ),
                                    tokens=sj.last_call.tokens if sj.last_call else 0,
                                    cost_usd=sj.last_call.cost_usd if sj.last_call else 0.0,
                                    cache_hit=sj.last_call.cache_hit if sj.last_call else False,
                                )
                            except ModelMismatchError:
                                raise
                            except Exception as exc:
                                return StepResult(
                                    data={
                                        "decision": "JUDGE_FAILED",
                                        "confidence": "low",
                                        "error_type": type(exc).__name__,
                                        "error": str(exc)[:300],
                                        "reasons": [],
                                        "ic025": float(stm.get("ic025") or 0.0),
                                        "a": int(stm.get("counts", {}).get("a", 0)),
                                        "p_label_change_24m": 0.0,
                                        "cited_test_evidence_ids": [],
                                    },
                                    failed=True,
                                    error=f"{type(exc).__name__}: {exc}",
                                    **_step_meta(sj),
                                )

                        sec_out = worker.run_step(
                            f"judge_secondary:{d_up}:{ev_name}",
                            input_hash(rid, d_up, ev_name, as_of, "judge_secondary", arm),
                            _step_judge_secondary,
                        )
                        sec_dict = dict(sec_out) if isinstance(sec_out, dict) else {}
                        p_dec = str(judge_dict.get("decision") or "MONITOR").upper()
                        s_dec = str(sec_dict.get("decision") or "MONITOR").upper()
                        disagreed = p_dec != s_dec
                        p_prob = float(judge_dict.get("p_label_change_24m") or 0.0)
                        s_prob = float(sec_dict.get("p_label_change_24m") or 0.0)
                        judge_dict["p_label_change_24m"] = round(0.5 * (p_prob + s_prob), 4)
                        judge_dict["dual_judge"] = {
                            "primary_decision": p_dec,
                            "secondary_decision": s_dec,
                            "primary_served_model": (
                                judge_agent.last_call.served_model
                                if judge_agent.last_call
                                else ""
                            ),
                            "secondary_served_model": (
                                sec_judge.last_call.served_model if sec_judge.last_call else ""
                            ),
                            "disagreement": disagreed,
                        }
                        if p_dec == "JUDGE_FAILED" or s_dec == "JUDGE_FAILED":
                            judge_dict["decision"] = "JUDGE_FAILED"
                            judge_dict["confidence"] = "low"
                            judge_dict["abstained"] = False
                            if s_dec == "JUDGE_FAILED" and not judge_dict.get("error_type"):
                                judge_dict["error_type"] = sec_dict.get("error_type", "unknown")
                        elif disagreed:
                            judge_dict["decision"] = "NEEDS_HUMAN"
                            judge_dict["confidence"] = "low"
                            judge_dict["abstained"] = True
                        else:
                            judge_dict["abstained"] = False

                all_eids = [
                    x
                    for x in [
                        str(st_match.get("evidence_id", "")),
                        str(feat.get("evidence_id", "")),
                        *(
                            [str(e) for e in label_out.get("evidence_ids", [])]
                            if isinstance(label_out, dict)
                            else []
                        ),
                        *(
                            [str(e.get("evidence_id", "")) for e in lit_out.get("evidence", [])]
                            if isinstance(lit_out, dict)
                            else []
                        ),
                        *(
                            [str(e) for e in mech_out.get("evidence_ids", [])]
                            if isinstance(mech_out, dict)
                            else []
                        ),
                        *[str(tr.get("evidence_id", "")) for tr in executed_tests],
                    ]
                    if x
                ]

                dossier_id = input_hash(rid, d_up, ev_name, as_of, arm)[:16]
                tl_receipt = time_lock_receipt(self.gateway, rid)
                ver_summary = {
                    "rejection_count": verifier.rejection_counter,
                    "total_checked": verifier.total_checked,
                }
                verified_sections = {
                    "drug": d_up,
                    "event": ev_name,
                    "as_of": as_of,
                    "arm": arm,
                    "stats": st_match,
                    "quarterly_counts": feat.get("quarterly_counts", []),
                    "features": feat,
                    "label": label_out,
                    "literature": lit_out,
                    "mechanism": mech_out,
                    "skeptic": skeptic_out,
                    "advocate": advocate_out,
                    "judge": judge_dict,
                    "verifier_summary": ver_summary,
                    "time_lock_receipt": tl_receipt,
                }
                verdict_raw = str(judge_dict.get("decision", "MONITOR")).upper()
                enf = enforce_commitments(verdict_raw, commitment_evals)
                verdict_enforced = str(enf["verdict_enforced"])
                override_attempt = bool(enf["override_attempt"])
                if override_attempt:
                    self.gateway._audit(
                        rid,
                        f"enforcement:{d_up}:{ev_name}",
                        "OVERRIDE_ATTEMPT",
                        f"raw={verdict_raw} cap={enf['enforced_cap']}",
                        as_of,
                        1,
                        0,
                        f"failed={enf['failed_commitment_hashes']}",
                    )
                judge_dict["verdict_raw"] = verdict_raw
                judge_dict["verdict_enforced"] = verdict_enforced
                judge_dict["override_attempt"] = override_attempt
                judge_dict["enforced_cap"] = enf["enforced_cap"]
                judge_dict["decision"] = verdict_enforced

                dossier_obj = writer_agent.build_deterministic_dossier(
                    dossier_id=dossier_id,
                    drug=d_up,
                    event=ev_name,
                    as_of=as_of,
                    verified=verified_sections,
                    evidence_ids=all_eids,
                ).model_dump()
                dossier_obj["run_id"] = rid
                dossier_obj["decision"] = verdict_enforced
                dossier_obj["verdict_raw"] = verdict_raw
                dossier_obj["verdict_enforced"] = verdict_enforced
                dossier_obj["override_attempt"] = override_attempt
                dossier_obj["enforced_cap"] = enf["enforced_cap"]
                dossier_obj["commitments"] = commitment_evals
                dossier_obj["confidence"] = judge_dict.get("confidence", "low")
                dossier_obj["exclude_from_paired"] = str(
                    dossier_obj["decision"]
                ).upper() in ("SKEPTIC_FAILED", "ADVOCATE_FAILED", "JUDGE_FAILED")
                dossier_obj["p_label_change_24m"] = float(
                    judge_dict.get("p_label_change_24m") or 0.0
                )
                dossier_obj["priority_score"] = list(priority_key(judge_dict))
                dossier_obj.update(
                    {
                        "stats": st_match,
                        "quarterly_counts": feat.get("quarterly_counts", []),
                        "features": feat,
                        "label": label_out,
                        "literature": lit_out,
                        "mechanism": mech_out,
                        "skeptic": skeptic_out,
                        "advocate": advocate_out,
                        "falsification_tests": executed_tests,
                        "tests_executed_count": len(executed_tests),
                        "lessons_used": active_lessons,
                        "judge": judge_dict,
                    }
                )
                self.journal.save_dossier(dossier_obj, run_id=rid)
                dossiers.append(dossier_obj)

            not_reviewed_budget_cap += max(
                0, len(b1_pool) - (len(dossiers) - produced_before_drug)
            )
            if partial_reason:
                break

        dossiers.sort(
            key=lambda d: tuple(d.get("priority_score", [0, 0, 0.0, 0])), reverse=True
        )
        lessons_written = 0
        if use_memory and self.lesson_store is not None and public_srlc_entries:
            new_lessons = retro_agent.reflect_and_store(
                gateway=self.gateway,
                lesson_store=self.lesson_store,
                run_id=rid,
                as_of=as_of,
                public_srlc_entries=public_srlc_entries,
                prior_dossiers=list(prior_dossiers or []),
            )
            lessons_written = len(new_lessons)
        already_labeled_count = sum(
            1 for d in dossiers if str(d.get("decision", "")).upper() == "ALREADY_LABELED"
        )
        skeptic_failed_count = sum(
            1 for d in dossiers if str(d.get("decision", "")).upper() == "SKEPTIC_FAILED"
        )
        advocate_failed_count = sum(
            1 for d in dossiers if str(d.get("decision", "")).upper() == "ADVOCATE_FAILED"
        )
        judge_failed_count = sum(
            1 for d in dossiers if str(d.get("decision", "")).upper() == "JUDGE_FAILED"
        )
        excluded_from_paired_count = (
            skeptic_failed_count + advocate_failed_count + judge_failed_count
        )
        all_comm_evals = [
            ce
            for d in dossiers
            for ce in (d.get("commitments") or [])
            if isinstance(ce, dict)
        ]
        commitments_made = len(all_comm_evals)
        commitments_failed = sum(
            1 for ce in all_comm_evals if str(ce.get("status", "")).upper() == "FAILED"
        )
        commitments_survived = sum(
            1 for ce in all_comm_evals if str(ce.get("status", "")).upper() == "SURVIVED"
        )
        commitments_not_evaluable = sum(
            1 for ce in all_comm_evals if str(ce.get("status", "")).upper() == "NOT_EVALUABLE"
        )
        override_attempts = sum(1 for d in dossiers if bool(d.get("override_attempt")))
        verdicts_changed = sum(
            1
            for d in dossiers
            if d.get("verdict_raw")
            and d.get("verdict_enforced")
            and str(d.get("verdict_raw")) != str(d.get("verdict_enforced"))
        )
        total_tests_executed = sum(int(d.get("tests_executed_count", 0)) for d in dossiers)
        served_judge_model = (
            judge_agent.last_call.served_model
            if judge_agent.last_call and judge_agent.last_call.served_model
            else ""
        )
        role_attempts, role_failures, step_timing_by_role_ms, step_timings_ms = (
            _summarize_role_steps(self.journal, rid)
        )
        model_errors_count = max(0, self.model_gateway.stats.errors - stats_start[4])
        replay_errors: list[str] = [
            f"{mc.model_id}: {mc.error}"
            for mc in self.model_gateway.history[history_start:]
            if mc.error
        ]
        if model_errors_count > 0 and len(replay_errors) < model_errors_count:
            for idx in range(len(replay_errors), model_errors_count):
                replay_errors.append(f"model_stats.error:{idx + 1}")
        final_status = "partial_result" if partial_reason else "completed"
        j_steps = self.journal.list_steps(rid)
        j_tokens = sum(int(s.tokens or 0) for s in j_steps)
        j_cost = sum(float(s.cost or 0.0) for s in j_steps)
        j_cache_hits = sum(1 for s in j_steps if s.cache_hit)
        j_calls = sum(1 for s in j_steps if (s.model_id or s.served_model) and not s.cache_hit)
        receipt_hashes = [
            s.receipt_hash for s in j_steps if s.status == "completed" and s.receipt_hash
        ]
        merkle_root = compute_merkle_root(receipt_hashes)
        stage_a_dismissed_total = sum(stage_a_dismissed_by_reason.values())
        alerts_found_total = len(dossiers) + stage_a_dismissed_total + not_reviewed_budget_cap
        result_summary = {
            "run_id": rid,
            "status": final_status,
            "partial_reason": partial_reason,
            "errors": replay_errors,
            "as_of": as_of,
            "arm": arm,
            "dossier_count": len(dossiers),
            "alerts_found_total": alerts_found_total,
            "stage_a_dismissed_by_reason": dict(sorted(stage_a_dismissed_by_reason.items())),
            "not_reviewed_budget_cap": not_reviewed_budget_cap,
            "receipt_count": len(receipt_hashes),
            "merkle_root": merkle_root,
            "already_labeled_count": already_labeled_count,
            "skeptic_failed_count": skeptic_failed_count,
            "advocate_failed_count": advocate_failed_count,
            "judge_failed_count": judge_failed_count,
            "excluded_from_paired_count": excluded_from_paired_count,
            "commitments_made": commitments_made,
            "commitments_failed": commitments_failed,
            "commitments_survived": commitments_survived,
            "commitments_not_evaluable": commitments_not_evaluable,
            "override_attempts": override_attempts,
            "verdicts_changed": verdicts_changed,
            "role_attempts": role_attempts,
            "role_failures": role_failures,
            "step_timing_by_role_ms": step_timing_by_role_ms,
            "step_timings_ms": step_timings_ms,
            "total_tests_executed": total_tests_executed,
            "served_judge_model": served_judge_model,
            "lessons_written": lessons_written,
            "dossiers": dossiers,
            "verifier_rejections": verifier.rejection_counter,
            "time_lock_receipt": time_lock_receipt(self.gateway, rid),
            "model_stats": {
                "total_calls": j_calls,
                "total_tokens": j_tokens,
                "total_cost_usd": round(j_cost, 6),
                "cache_hits": j_cache_hits,
                "errors": model_errors_count,
            },
        }
        self.journal.finish_run(rid, final_status, result_summary)
        return result_summary

    def grade_pending_checks(
        self,
        *,
        predictions: list[dict[str, Any]],
        eval_as_of: str,
        faers_bundle: dict[str, Any] | None = None,
        faers_bundles_by_date: dict[str, dict[str, Any]] | None = None,
        lag_days: int = 90,
        run_id: str = "",
        outcome_by_pair: dict[tuple[str, str], int] | None = None,
    ) -> dict[str, Any]:
        """Grade Judge checks at T+k strictly via gateway <= T+k and store MISS lessons."""
        rid = run_id or new_run_id()
        retro = RetrospectiveAgent(self.model_gateway, *self._agent_cfg("writer"))
        graded, written = grade_prediction_checks(
            predictions=predictions,
            gateway=self.gateway,
            eval_as_of=eval_as_of,
            faers_bundle=faers_bundle,
            faers_bundles_by_date=faers_bundles_by_date,
            lag_days=lag_days,
            run_id=rid,
            lesson_store=self.lesson_store,
            retro_agent=retro,
        )
        return {
            "graded": graded,
            "summary": summarize_self_grades(graded, outcome_by_pair=outcome_by_pair),
            "lessons_written": len(written),
        }


__all__ = ["Workflow", "ReplayConfig", "EvalConfig"]
