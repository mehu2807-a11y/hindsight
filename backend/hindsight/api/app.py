"""FastAPI application: read-only replay/precomputed public API + admin-gated live runs."""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import os
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from hindsight.api.deps import (
    SlidingWindowRateLimiter,
    demo_snapshot_active,
    get_gateway,
    get_journal,
    resolve_path,
)
from hindsight.api.pilot import load_pilot, pilot_signals_for_drug
from hindsight.data.cohort.definitions import load_split, replay_dates
from hindsight.data.umls.loader import get_umls_index
from hindsight.eval.bundle import export_evidence_bundle
from hindsight.eval.reveal import (
    candidate_queue_path,
    decide_review_candidate,
    get_review_candidates,
    get_review_disagreements,
    reveal_label_changes_checked,
)
from hindsight.orchestrator.funnel import aggregate_funnels, compute_run_funnel
from hindsight.pipeline.dag import list_pipeline_dags
from hindsight.provenance.signal_record import build_signal_record, render_signal_record_markdown
from hindsight.settings import settings

app = FastAPI(
    title="Hindsight Pharmacovigilance API",
    version="0.1.0",
    description=(
        "Time-locked, evidence-locked pharmacovigilance signal investigation API. "
        "Research tool; not medical advice."
    ),
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        settings.web_origin,
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:4173",
        "http://127.0.0.1:4173",
        "http://localhost:8080",
        "http://127.0.0.1:8080",
    ],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

_public_limiter = SlidingWindowRateLimiter(max_requests=240, window_seconds=60.0)
_run_limiter = SlidingWindowRateLimiter(max_requests=20, window_seconds=60.0)


def _enforce_rate_limit(request: Request, limiter: SlidingWindowRateLimiter) -> None:
    host = request.client.host if request.client else "local"
    if not limiter.allow(host):
        raise HTTPException(status_code=429, detail="Rate limit exceeded")


def _check_admin(x_admin_token: str | None) -> None:
    expected = settings.admin_token or os.environ.get("ADMIN_TOKEN", "")
    if not expected:
        raise HTTPException(
            status_code=403,
            detail="Admin token not configured on server; public replay mode is read-only",
        )
    if x_admin_token != expected:
        raise HTTPException(status_code=401, detail="Invalid or missing X-Admin-Token")


def _contains_synthetic(obj: Any) -> bool:
    if isinstance(obj, str):
        return "synthetic_" in obj.lower()
    if isinstance(obj, dict):
        return any(_contains_synthetic(k) or _contains_synthetic(v) for k, v in obj.items())
    if isinstance(obj, list):
        return any(_contains_synthetic(x) for x in obj)
    return False


def _strip_synthetic(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [it for it in items if not _contains_synthetic(it)]


class RunCreateRequest(BaseModel):
    drug_set: list[str] = Field(..., min_length=1)
    T: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    alert_budget_k: int | None = Field(default=None, ge=1, le=50)
    lag_days: int | None = Field(default=None, ge=0, le=365)
    arm: str = Field(default="B3")
    mode: str = Field(default="live", pattern="^(live|fake)$")
    idempotency_key: str | None = None


class ReviewDecisionRequest(BaseModel):
    status: str = Field(..., pattern="^(approved|rejected|pending)$")
    term: str | None = None
    event_term: str | None = None
    reviewer_slot: int | None = Field(default=None, ge=1, le=2)
    reviewer_id: str | None = None


class HumanDecisionRequest(BaseModel):
    agree_or_override: str = Field(..., pattern="^(agree|override)$")
    final_decision: str = Field(..., pattern="^(INVESTIGATE|MONITOR|DISMISS|NEEDS_HUMAN)$")
    rationale: str = Field(..., min_length=1)


def _hash_reviewer_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _load_reviewer_token_hashes() -> dict[str, str]:
    """Load `{reviewer_id: sha256_hex}` strictly from REVIEWER_TOKEN_HASHES env var."""
    raw = os.environ.get("REVIEWER_TOKEN_HASHES", "").strip()
    if not raw:
        return {}
    loaded = json.loads(raw)
    if not isinstance(loaded, dict):
        return {}
    return {
        str(rev_id).strip(): str(tok_hash).strip().lower()
        for rev_id, tok_hash in loaded.items()
        if str(rev_id).strip() and str(tok_hash).strip()
    }


def _resolve_reviewer_from_token(x_reviewer_token: str | None) -> str:
    token_hashes = _load_reviewer_token_hashes()
    if not token_hashes:
        raise HTTPException(
            status_code=403,
            detail="REVIEWER_TOKEN_HASHES not configured; human decision writes disabled",
        )
    if not x_reviewer_token:
        raise HTTPException(status_code=401, detail="Missing X-Reviewer-Token")
    cand_hash = _hash_reviewer_token(x_reviewer_token)
    for reviewer_id, expected_hash in token_hashes.items():
        if hmac.compare_digest(cand_hash, expected_hash):
            return reviewer_id
    raise HTTPException(status_code=401, detail="Invalid X-Reviewer-Token")


class HealthResponse(BaseModel):
    status: str
    replay_mode: bool
    umls_available: bool
    protocol_commit: str
    disclaimer: str


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    umls_idx = get_umls_index(settings.umls_data_dir)
    return HealthResponse(
        status="ok",
        replay_mode=settings.replay_mode,
        umls_available=umls_idx.available,
        protocol_commit=settings.protocol_frozen_commit or "unfrozen",
        disclaimer=(
            "Research tool. Signals are hypotheses, not causal findings. Not medical advice."
        ),
    )


@app.get("/overview")
def overview(request: Request) -> dict[str, Any]:
    """Live platform snapshot derived strictly from real local datasets and databases."""
    _enforce_rate_limit(request, _public_limiter)
    data_dir = resolve_path(settings.data_dir)
    results_dir = resolve_path(settings.results_dir)
    ledger_dir = resolve_path(settings.ledger_dir)

    cohort_path = data_dir / "cohort_2015_2016.json"
    cohort_raw: list[dict[str, Any]] = []
    if cohort_path.exists():
        loaded = json.loads(cohort_path.read_text(encoding="utf-8"))
        if isinstance(loaded, list):
            cohort_raw = _strip_synthetic(loaded)

    by_year: dict[str, int] = {}
    for item in cohort_raw:
        yr = str(item.get("approval_date") or "")[:4]
        if yr:
            by_year[yr] = by_year.get(yr, 0) + 1

    split = load_split(results_dir / "split.json")
    dev_n = len(split.get("dev", []))
    test_n = len(split.get("test", []))

    demo_dir = data_dir / "faers_parquet" / "demo"
    quarters = sorted(
        p.name.removeprefix("quarter=")
        for p in demo_dir.iterdir()
        if p.is_dir() and p.name.startswith("quarter=")
    ) if demo_dir.exists() else []

    qpath = candidate_queue_path(data_dir)
    srlc_counts = {"total": 0, "pending": 0, "approved": 0, "rejected": 0}
    srlc_sections: dict[str, int] = {}
    if qpath.exists():
        for row in get_review_candidates(qpath):
            srlc_counts["total"] += 1
            st = str(row.get("status", "pending")).lower()
            if st in ("approved", "rejected"):
                srlc_counts[st] += 1
            else:
                srlc_counts["pending"] += 1
            sec = str(row.get("section", "")).strip() or "Other"
            srlc_sections[sec] = srlc_sections.get(sec, 0) + 1

    journal = get_journal()
    _, run_total = journal.list_runs(limit=1, offset=0)
    _, dossier_total = journal.list_dossiers(limit=1, offset=0)

    ledger_entries = (
        len(list(ledger_dir.rglob("predictions.json"))) if ledger_dir.exists() else 0
    )
    umls_idx = get_umls_index(settings.umls_data_dir)
    manifest_path = results_dir / "manifest.json"
    eval_status = "missing"
    if manifest_path.exists():
        m = json.loads(manifest_path.read_text(encoding="utf-8"))
        eval_status = str(m.get("status", "placeholder"))

    return {
        "status": "ok",
        "replay_mode": settings.replay_mode,
        "umls_available": umls_idx.available,
        "protocol_commit": settings.protocol_frozen_commit or "unfrozen",
        "eval_status": eval_status,
        "reference_set_ready": (data_dir / "reference_set.parquet").exists(),
        "cohort": {
            "total": len(cohort_raw),
            "by_year": by_year,
            "dev_count": dev_n,
            "test_count": test_n,
        },
        "faers": {
            "parsed_quarters_count": len(quarters),
            "earliest_quarter": quarters[0] if quarters else None,
            "latest_quarter": quarters[-1] if quarters else None,
            "quarters": quarters,
        },
        "srlc_queue": {
            **srlc_counts,
            "by_section": srlc_sections,
        },
        "runs_total": run_total,
        "dossiers_total": dossier_total,
        "ledger_entries": ledger_entries,
        "disclaimer": (
            "Research tool. Signals are hypotheses, not causal findings. Not medical advice."
        ),
    }


@app.get("/drugs")
def list_drugs(
    request: Request,
    q: str | None = Query(default=None),
    split: str | None = Query(default=None, pattern="^(dev|test|unassigned)$"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    _enforce_rate_limit(request, _public_limiter)
    data_dir = resolve_path(settings.data_dir)
    cohort_path = data_dir / "cohort_2015_2016.json"
    split_data = load_split(resolve_path(settings.results_dir) / "split.json")
    dev_set = {d.upper() for d in split_data.get("dev", [])}
    test_set = {d.upper() for d in split_data.get("test", [])}

    q_low = (q or "").strip().lower()
    drugs_list: list[dict[str, Any]] = []
    if cohort_path.exists():
        raw = json.loads(cohort_path.read_text(encoding="utf-8"))
        for item in raw if isinstance(raw, list) else []:
            ing = str(item.get("ingredient", "")).upper()
            split_tag = "dev" if ing in dev_set else ("test" if ing in test_set else "unassigned")
            if split and split_tag != split:
                continue
            if q_low:
                hay = " ".join(
                    str(item.get(k, ""))
                    for k in ("ingredient", "brand", "application_number", "drug_class", "nda_bla")
                ).lower()
                if q_low not in hay:
                    continue
            drugs_list.append({**item, "split": split_tag})

    drugs_list = _strip_synthetic(drugs_list)
    total = len(drugs_list)
    return {
        "drugs": drugs_list[offset : offset + limit],
        "pagination": {"total": total, "limit": limit, "offset": offset},
    }


@app.get("/drugs/{drug_id}/timeline")
def timeline(
    drug_id: str,
    request: Request,
    reveal: bool = Query(
        default=False,
        description="Overlay ground-truth SrLC label-change dates (Time Machine reveal mode only)",
    ),
) -> dict[str, Any]:
    _enforce_rate_limit(request, _public_limiter)
    drug_norm = drug_id.strip().upper()
    if _contains_synthetic(drug_norm):
        raise HTTPException(
            status_code=400, detail="Synthetic sources are blocked in production API"
        )

    data_dir = resolve_path(settings.data_dir)
    cohort_path = data_dir / "cohort_2015_2016.json"
    approval_date = "2016-01-01"
    if cohort_path.exists():
        for item in json.loads(cohort_path.read_text(encoding="utf-8")):
            if (
                str(item.get("ingredient", "")).upper() == drug_norm
                or str(item.get("brand", "")).upper() == drug_norm
            ):
                approval_date = str(item.get("approval_date") or approval_date)
                drug_norm = str(item.get("ingredient", drug_norm)).upper()
                break

    q_dates = replay_dates(approval_date, end="2019-12-31")
    journal = get_journal()
    all_dossiers, _ = journal.list_dossiers(limit=2000, offset=0, drug=drug_norm)
    drug_dossiers = [
        d for d in _strip_synthetic(all_dossiers) if str(d.get("drug", "")).upper() == drug_norm
    ]

    # Fresh clones have no journal database; fall back to the committed pilot decisions.
    # The single demo run is not mixed into the pilot timeline: it used different inputs.
    if demo_snapshot_active():
        drug_dossiers = []
    pilot_by_date = (
        {}
        if drug_dossiers
        else pilot_signals_for_drug(resolve_path(settings.results_dir), drug_norm)
    )
    signals_source = "journal" if drug_dossiers else ("pilot_v2" if pilot_by_date else "none")

    flags_by_date: list[dict[str, Any]] = []
    for qd in q_dates:
        matched = [d for d in drug_dossiers if d.get("as_of") == qd]
        top_ic025 = max(
            [float(d.get("stats", {}).get("ic025") or 0.0) for d in matched], default=0.0
        )
        ev_count = sum(len(d.get("evidence_ids", [])) for d in matched)
        flags_by_date.append(
            {
                "as_of": qd,
                "signals": [
                    {
                        "dossier_id": d.get("dossier_id"),
                        "event": d.get("event"),
                        "decision": d.get("decision"),
                        "confidence": d.get("confidence"),
                        "ic025": d.get("stats", {}).get("ic025"),
                        "prr": d.get("stats", {}).get("prr"),
                        "a": d.get("stats", {}).get("counts", {}).get("a"),
                    }
                    for d in matched
                ],
                "top_ic025": top_ic025,
                "evidence_count": ev_count,
            }
        )

    for point in flags_by_date:
        pilot_sigs = pilot_by_date.get(str(point["as_of"]), [])
        if pilot_sigs:
            point["signals"] = pilot_sigs
            point["top_ic025"] = max(float(s["ic025"] or 0.0) for s in pilot_sigs)
            point["evidence_count"] = sum(int(s["evidence_count"]) for s in pilot_sigs)
        elif signals_source == "pilot_v2":
            point["top_ic025"] = None  # not replayed at this date; do not plot as zero

    label_changes: list[dict[str, Any]] = []
    reveal_status = "disabled"
    if reveal:
        ledger_dir = resolve_path(settings.ledger_dir)
        is_sealed = ledger_dir.exists() and any(ledger_dir.rglob("predictions.sha256"))
        latest_as_of = max((str(qd) for qd in q_dates), default="")
        data_end_date = ""
        fc_path = resolve_path(settings.results_dir) / "faers_counts.json"
        if fc_path.exists():
            try:
                fc_keys = sorted(json.loads(fc_path.read_text(encoding="utf-8")).keys())
                if fc_keys:
                    lq = fc_keys[-1]  # e.g. 2026Q3
                    q_end_map = {"Q1": "03-31", "Q2": "06-30", "Q3": "09-30", "Q4": "12-31"}
                    data_end_date = f"{lq[:4]}-{q_end_map.get(lq[4:], '12-31')}"
            except Exception:
                data_end_date = ""
        label_changes, reveal_status = reveal_label_changes_checked(
            data_dir / "reference_set.parquet",
            drug_norm,
            is_sealed=is_sealed,
            as_of=latest_as_of,
            data_end_date=data_end_date,
        )

    return {
        "drug_id": drug_norm,
        "approval_date": approval_date,
        "replay_dates": q_dates,
        "flags": flags_by_date,
        "label_change_dates": label_changes,
        "reveal": reveal,
        "reveal_status": reveal_status,
        "signals_source": signals_source,
    }


@app.get("/architecture/pipelines")
def architecture_pipelines(request: Request) -> dict[str, Any]:
    """Serve live pipeline DAG definitions directly from configs/pipelines/*.yaml."""
    _enforce_rate_limit(request, _public_limiter)
    dags = [dag.to_dict() for dag in list_pipeline_dags()]
    return {"count": len(dags), "pipelines": dags}


@app.post("/runs", status_code=202)
def create_run(
    body: RunCreateRequest,
    request: Request,
    response: Response,
    x_admin_token: str | None = Header(None),
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    _enforce_rate_limit(request, _run_limiter)
    _check_admin(x_admin_token)
    if _contains_synthetic(body.drug_set):
        raise HTTPException(
            status_code=400, detail="Synthetic drugs are not permitted in production runs"
        )

    from hindsight.core.config import check_settings_match_final_config, load_final_config
    from hindsight.core.ids import input_hash
    from hindsight.core.ids import run_id as new_run_id

    cfg_path = resolve_path("configs/final.yaml")
    loaded_cfg = load_final_config(cfg_path)
    cfg_data = loaded_cfg.data
    effective_lag = int(
        body.lag_days if body.lag_days is not None else cfg_data.get("lag_days", 90)
    )
    effective_k = int(
        body.alert_budget_k
        if body.alert_budget_k is not None
        else cfg_data.get("alert_budget_k", 10)
    )
    stage_b_models = dict(((cfg_data.get("stage_b") or {}).get("models")) or {})
    role_names = (
        "triage",
        "label",
        "literature",
        "skeptic",
        "mechanism",
        "advocate",
        "judge",
        "writer",
    )
    run_mode = body.mode.strip().lower()
    if run_mode != "fake":
        mismatches = check_settings_match_final_config(cfg_data, settings)
        if mismatches:
            raise HTTPException(
                status_code=400,
                detail=f"Settings do not match configs/final.yaml: {'; '.join(mismatches)}",
            )
        key_by_provider = {
            "anthropic": settings.anthropic_api_key,
            "openai": settings.openai_api_key,
            "google": settings.google_api_key,
            "gemini": settings.google_api_key,
            "vertex": settings.google_api_key,
        }
        missing_keys = sorted(
            {
                f"{r}:{settings.model_for_role(r)[0]}"
                for r in role_names
                if not key_by_provider.get(settings.model_for_role(r)[0])
            }
        )
        if missing_keys:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Missing live API keys for roles: {', '.join(missing_keys)}. "
                    "Pass mode='fake' explicitly for fake-adapter smoke runs."
                ),
            )

    journal = get_journal()
    eff_ikey = (body.idempotency_key or idempotency_key or "").strip() or None
    if eff_ikey:
        existing = journal.get_run_by_idempotency_key(eff_ikey)
        if existing is not None:
            response.status_code = 200
            return {
                "run_id": existing["run_id"],
                "status": existing["status"],
                "mode": existing.get("mode") or run_mode,
                "lag_days": existing.get("lag_days"),
                "config_sha256": existing.get("config_sha256") or loaded_cfg.sha256,
                "idempotency_key": eff_ikey,
                "deduplicated": True,
            }

    rid = new_run_id()
    role_models_meta = {
        r: {
            "provider": "fake" if run_mode == "fake" else settings.model_for_role(r)[0],
            "model_id": (
                "fake-deterministic"
                if run_mode == "fake"
                else str(stage_b_models.get(r) or settings.model_for_role(r)[1])
            ),
        }
        for r in role_names
    }
    journal.create_run(
        run_id=rid,
        as_of=body.T,
        budget_tokens=settings.budget_tokens,
        budget_cost_usd=settings.budget_cost_usd,
        arm=body.arm.upper(),
        lag_days=effective_lag,
        config_sha256=loaded_cfg.sha256,
        role_models=role_models_meta,
        mode=run_mode,
        idempotency_key=eff_ikey,
    )
    journal.finish_run(
        rid,
        "queued",
        {
            "drug_set": [d.upper() for d in body.drug_set],
            "T": body.T,
            "alert_budget_k": effective_k,
            "lag_days": effective_lag,
            "arm": body.arm.upper(),
            "mode": run_mode,
            "config_sha256": loaded_cfg.sha256,
        },
    )
    journal.enqueue_step(
        rid,
        "case_view",
        input_hash(rid, body.T, effective_lag, *sorted(d.upper() for d in body.drug_set)),
        step_version="1",
        input_json=json.dumps(
            {
                "as_of": body.T,
                "lag_days": effective_lag,
                "demo_rows": [],
                "deleted_caseids": [],
            },
            sort_keys=True,
        ),
    )
    return {
        "run_id": rid,
        "status": "queued",
        "mode": run_mode,
        "lag_days": effective_lag,
        "alert_budget_k": effective_k,
        "config_sha256": loaded_cfg.sha256,
        "idempotency_key": eff_ikey,
        "deduplicated": False,
    }


@app.get("/runs")
def list_runs(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    _enforce_rate_limit(request, _public_limiter)
    items, total = get_journal().list_runs(limit=limit, offset=offset)
    return {
        "runs": _strip_synthetic(items),
        "pagination": {"total": total, "limit": limit, "offset": offset},
    }


@app.get("/runs/{run_id}")
def get_run(run_id: str, request: Request) -> dict[str, Any]:
    _enforce_rate_limit(request, _public_limiter)
    rec = get_journal().get_run(run_id)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
    return rec


@app.get("/runs/{run_id}/funnel")
def get_run_funnel(run_id: str, request: Request) -> dict[str, Any]:
    _enforce_rate_limit(request, _public_limiter)
    journal = get_journal()
    rec = journal.get_run(run_id)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
    return compute_run_funnel(rec)


@app.get("/funnel")
def get_workload_funnel(
    request: Request,
    limit: int = Query(default=25, ge=1, le=200),
) -> dict[str, Any]:
    _enforce_rate_limit(request, _public_limiter)
    journal = get_journal()
    runs_meta, _ = journal.list_runs(limit=limit, offset=0)
    funnels: list[dict[str, Any]] = []
    for rm in runs_meta:
        rid = str(rm.get("run_id") or "")
        if not rid or _contains_synthetic(rm):
            continue
        full = journal.get_run(rid)
        if full is not None:
            funnels.append(compute_run_funnel(full))
    return aggregate_funnels(funnels)


@app.get("/runs/{run_id}/trace")
def trace(run_id: str, request: Request) -> dict[str, Any]:
    _enforce_rate_limit(request, _public_limiter)
    steps = get_journal().list_steps(run_id)
    step_dicts = []
    for s in steps:
        parsed_out: Any = {}
        if s.output:
            try:
                parsed_out = json.loads(s.output)
            except json.JSONDecodeError:
                parsed_out = {"raw": s.output}
        step_dicts.append(
            {
                "id": s.id,
                "step_name": s.step_name,
                "status": s.status,
                "attempt": s.attempt,
                "model_id": s.model_id,
                "tokens": s.tokens,
                "cost_usd": s.cost,
                "timing_ms": s.timing_ms,
                "cache_hit": s.cache_hit,
                "input_hash": s.input_hash,
                "output": parsed_out,
                "verifier_passed": s.verifier_passed,
                "verifier_failures": s.verifier_failures,
                "error": s.error,
            }
        )
    return {"run_id": run_id, "steps": step_dicts}


@app.get("/dossiers")
def list_dossiers(
    request: Request,
    drug: str | None = Query(default=None),
    decision: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    _enforce_rate_limit(request, _public_limiter)
    items, db_total = get_journal().list_dossiers(
        limit=limit, offset=offset, drug=drug, decision=decision
    )
    clean = _strip_synthetic(items)
    dropped_syn = len(items) - len(clean)
    return {
        "dossiers": clean,
        "demo_snapshot": demo_snapshot_active(),
        "pagination": {"total": max(0, db_total - dropped_syn), "limit": limit, "offset": offset},
    }


@app.get("/dossiers/{dossier_id}")
def get_dossier(dossier_id: str, request: Request) -> dict[str, Any]:
    _enforce_rate_limit(request, _public_limiter)
    dos = get_journal().get_dossier(dossier_id)
    if dos is None or _contains_synthetic(dos):
        raise HTTPException(status_code=404, detail=f"Dossier {dossier_id} not found")
    return dos


@app.get("/dossiers/{dossier_id}/bundle")
def download_dossier_bundle(dossier_id: str, request: Request) -> Response:
    _enforce_rate_limit(request, _public_limiter)
    dos = get_journal().get_dossier(dossier_id)
    if dos is None or _contains_synthetic(dos):
        raise HTTPException(status_code=404, detail=f"Dossier {dossier_id} not found")
    gw = get_gateway()
    steps = get_journal().list_steps(str(dos.get("run_id") or ""))
    model_calls = [
        {
            "step_name": s.step_name,
            "model_id": s.model_id,
            "tokens": s.tokens,
            "cost_usd": s.cost,
            "cache_hit": s.cache_hit,
            "timing_ms": s.timing_ms,
        }
        for s in steps
    ]
    zip_bytes = export_evidence_bundle(dos, gw, model_calls=model_calls)
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="evidence_bundle_{dossier_id}.zip"'},
    )


@app.get("/dossiers/{dossier_id}/signal-record")
def export_signal_record(
    dossier_id: str,
    request: Request,
    format: str = Query(default="json", pattern="^(json|md)$"),
) -> Response:
    _enforce_rate_limit(request, _public_limiter)
    journal = get_journal()
    dos = journal.get_dossier(dossier_id)
    if dos is None or _contains_synthetic(dos):
        raise HTTPException(status_code=404, detail=f"Dossier {dossier_id} not found")
    run_id = str(dos.get("run_id") or "")
    run_rec = journal.get_run(run_id) if run_id else None
    steps = journal.list_steps(run_id) if run_id else []
    human_decisions = journal.list_human_decisions(dossier_id)
    same_drug, _ = journal.list_dossiers(limit=2000, offset=0, drug=str(dos.get("drug") or ""))
    ev_low = str(dos.get("event") or "").lower()
    matching_dates = sorted(
        str(d.get("as_of") or "")
        for d in same_drug
        if str(d.get("event") or "").lower() == ev_low and str(d.get("as_of") or "")
    )
    det_date = matching_dates[0] if matching_dates else str(dos.get("as_of") or "")
    from hindsight.core.config import load_final_config

    fallback_sha = ""
    cfg_path = resolve_path("configs/final.yaml")
    if cfg_path.exists():
        fallback_sha = load_final_config(cfg_path).sha256
    record = build_signal_record(
        dos,
        human_decisions=human_decisions,
        run_record=run_rec,
        steps=steps,
        gateway=get_gateway(),
        detection_date=det_date,
        fallback_config_sha256=fallback_sha,
    )
    if format == "md":
        md_text = render_signal_record_markdown(record)
        return Response(
            content=md_text,
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="signal_record_{dossier_id}.md"'
            },
        )
    return Response(
        content=json.dumps(record, indent=2, sort_keys=True, default=str),
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="signal_record_{dossier_id}.json"'
        },
    )


@app.get("/evidence/{evidence_id}")
def get_evidence_item(evidence_id: str, request: Request) -> dict[str, Any]:
    _enforce_rate_limit(request, _public_limiter)
    ev = get_gateway().get_evidence(evidence_id)
    if ev is None or _contains_synthetic(ev):
        raise HTTPException(status_code=404, detail=f"Evidence {evidence_id} not found")
    return ev


@app.get("/eval/{protocol_id}")
def get_eval(protocol_id: str, request: Request) -> dict[str, Any]:
    _enforce_rate_limit(request, _public_limiter)
    results_root = resolve_path(settings.results_dir)
    manifest_path = results_root / "manifest.json"
    manifest: dict[str, Any] = (
        json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest_path.exists()
        else {"status": "placeholder"}
    )
    proto_dir = results_root / protocol_id
    arms: dict[str, Any] = {}
    if proto_dir.exists():
        for arm_dir in sorted(proto_dir.iterdir()):
            mfile = arm_dir / "metrics.json"
            if arm_dir.is_dir() and mfile.exists():
                arms[arm_dir.name] = json.loads(mfile.read_text(encoding="utf-8"))
    if not arms and isinstance(manifest.get("arms"), dict):
        arms = manifest["arms"]
    scal_path = results_root / "scalability.json"
    scalability = json.loads(scal_path.read_text(encoding="utf-8")) if scal_path.exists() else None
    return {
        "protocol_id": protocol_id,
        "manifest": manifest,
        "arms": arms,
        "scalability": scalability,
        "curated_cases": _strip_synthetic(manifest.get("curated_cases", []))
        if isinstance(manifest.get("curated_cases"), list)
        else [],
    }


@app.get("/pilot")
def get_pilot(request: Request) -> dict[str, Any]:
    """Real development-pilot decisions committed under results/pilot_v2."""
    _enforce_rate_limit(request, _public_limiter)
    return load_pilot(resolve_path(settings.results_dir))


@app.get("/ledger")
def get_ledger(request: Request) -> dict[str, Any]:
    _enforce_rate_limit(request, _public_limiter)
    ledger_root = resolve_path(settings.ledger_dir)
    entries: list[dict[str, Any]] = []
    if ledger_root.exists():
        for p in sorted(ledger_root.rglob("predictions.json"), reverse=True):
            payload = json.loads(p.read_text(encoding="utf-8"))
            sha_file = p.with_suffix(".sha256")
            sha_val = sha_file.read_text(encoding="utf-8").split()[0] if sha_file.exists() else ""
            entries.append(
                {
                    "date": payload.get("sealed_date") or p.parent.name,
                    "as_of": payload.get("as_of"),
                    "sha256": sha_val,
                    "disclaimer": payload.get(
                        "disclaimer", "These cannot be evaluated until future label changes occur."
                    ),
                    "predictions": _strip_synthetic(payload.get("predictions", [])),
                }
            )
    return {
        "note": "These cannot be evaluated until future label changes occur.",
        "ledger": entries,
    }


@app.get("/audit/{run_id}")
def get_audit(run_id: str, request: Request) -> dict[str, Any]:
    _enforce_rate_limit(request, _public_limiter)
    entries = get_gateway().audit_for_run(run_id)
    return {"run_id": run_id, "audit": _strip_synthetic(entries)}


@app.post("/dossiers/{dossier_id}/decisions", status_code=201)
def add_human_decision(
    dossier_id: str,
    body: HumanDecisionRequest,
    request: Request,
    x_reviewer_token: str | None = Header(None, alias="X-Reviewer-Token"),
) -> dict[str, Any]:
    _enforce_rate_limit(request, _run_limiter)
    reviewer_id = _resolve_reviewer_from_token(x_reviewer_token)
    clean_rat = body.rationale.strip()
    if not clean_rat:
        raise HTTPException(status_code=422, detail="rationale must be non-empty")
    journal = get_journal()
    dossier = journal.get_dossier(dossier_id)
    if dossier is None:
        raise HTTPException(status_code=404, detail="Dossier not found")
    created_at = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
    rec = journal.append_human_decision(
        dossier_id=dossier_id,
        run_id=str(dossier.get("run_id") or ""),
        reviewer_id=reviewer_id,
        agree_or_override=body.agree_or_override,
        final_decision=body.final_decision,
        rationale=clean_rat,
        created_at=created_at,
    )
    return rec


@app.get("/dossiers/{dossier_id}/decisions")
def get_human_decisions(dossier_id: str, request: Request) -> dict[str, Any]:
    _enforce_rate_limit(request, _public_limiter)
    journal = get_journal()
    if journal.get_dossier(dossier_id) is None:
        raise HTTPException(status_code=404, detail="Dossier not found")
    items = journal.list_human_decisions(dossier_id)
    return {"dossier_id": dossier_id, "count": len(items), "decisions": items}


@app.get("/review/srlc")
def list_srlc_review_queue(request: Request) -> dict[str, Any]:
    _enforce_rate_limit(request, _public_limiter)
    qpath = candidate_queue_path(resolve_path(settings.data_dir))
    cands = get_review_candidates(qpath)
    disagreements = [c for c in cands if c.get("disagreement")]
    return {
        "queue_file": qpath.name,
        "candidates": cands,
        "disagreement_count": len(disagreements),
    }


@app.get("/review/srlc/disagreements")
def list_srlc_review_disagreements(request: Request) -> dict[str, Any]:
    _enforce_rate_limit(request, _public_limiter)
    qpath = candidate_queue_path(resolve_path(settings.data_dir))
    dis = get_review_disagreements(qpath)
    return {"queue_file": qpath.name, "count": len(dis), "disagreements": dis}


@app.post("/review/srlc/{index}")
def update_srlc_review_item(
    index: int,
    body: ReviewDecisionRequest,
    request: Request,
    x_admin_token: str | None = Header(None),
) -> dict[str, Any]:
    _enforce_rate_limit(request, _run_limiter)
    _check_admin(x_admin_token)
    data_dir = resolve_path(settings.data_dir)
    qpath = candidate_queue_path(data_dir)
    chosen_term = body.term if (body.term is not None and body.term.strip()) else body.event_term
    approved_count = decide_review_candidate(
        qpath,
        data_dir / "reference_set.parquet",
        index,
        body.status,
        event_term=chosen_term,
        reviewer_slot=body.reviewer_slot,
        reviewer_id=body.reviewer_id,
    )
    if approved_count is None:
        raise HTTPException(status_code=404, detail="Candidate index out of range")
    updated = get_review_candidates(qpath)[index]
    return {
        "index": index,
        "status": updated["status"],
        "disagreement": updated["disagreement"],
        "approved_total": approved_count,
    }


_portal_dir = resolve_path("site")
if _portal_dir.is_dir():
    app.mount("/portal", StaticFiles(directory=str(_portal_dir), html=True), name="portal")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)


__all__ = ["app"]
