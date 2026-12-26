"""Durable step journal: runs, steps, leases, SKIP LOCKED claiming, traces, dossiers."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa
from opentelemetry import trace
from sqlalchemy import text

tracer = trace.get_tracer("hindsight.orchestrator")


@dataclass
class StepRecord:
    id: int
    run_id: str
    step_name: str
    input_hash: str
    status: str
    attempt: int
    lease_expiry: float | None
    output: str | None
    error: str | None
    model_id: str
    tokens: int
    cost: float
    timing_ms: int
    cache_hit: bool
    verifier_passed: bool
    verifier_failures: list[str]
    served_model: str = ""
    step_version: str = "1"
    input_json: str = "{}"
    queue_ms: int = 0
    model_ms: int = 0
    tool_ms: int = 0
    receipt_hash: str = ""


class StepJournal:
    def __init__(self, engine: sa.Engine):
        self.engine = engine
        self._is_postgres = engine.dialect.name.startswith("postgres")
        self._init_schema()

    def _init_schema(self) -> None:
        pk_col = "SERIAL PRIMARY KEY" if self._is_postgres else "INTEGER PRIMARY KEY AUTOINCREMENT"
        with self.engine.begin() as conn:
            if not self._is_postgres and ":memory:" not in str(self.engine.url):
                conn.execute(text("PRAGMA journal_mode=WAL"))
                conn.execute(text("PRAGMA synchronous=NORMAL"))
                conn.execute(text("PRAGMA busy_timeout=5000"))
            conn.execute(
                text(
                    """
                    CREATE TABLE IF NOT EXISTS runs (
                        id TEXT PRIMARY KEY,
                        status TEXT DEFAULT 'running',
                        created_at REAL,
                        updated_at REAL,
                        budget_tokens INTEGER,
                        budget_cost_usd REAL,
                        as_of TEXT,
                        arm TEXT DEFAULT 'B3',
                        lag_days INTEGER,
                        config_sha256 TEXT DEFAULT '',
                        role_models TEXT DEFAULT '{{}}',
                        mode TEXT DEFAULT '',
                        idempotency_key TEXT,
                        result TEXT
                    )
                    """
                )
            )
            conn.execute(
                text(
                    f"""
                    CREATE TABLE IF NOT EXISTS steps (
                        id {pk_col},
                        run_id TEXT,
                        step_name TEXT,
                        step_version TEXT DEFAULT '1',
                        input_hash TEXT,
                        input_json TEXT DEFAULT '{{}}',
                        status TEXT DEFAULT 'pending',
                        attempt INTEGER DEFAULT 0,
                        lease_expiry REAL,
                        output TEXT,
                        error TEXT,
                        model_id TEXT DEFAULT '',
                        served_model TEXT DEFAULT '',
                        tokens INTEGER DEFAULT 0,
                        cost REAL DEFAULT 0,
                        timing_ms INTEGER DEFAULT 0,
                        queue_ms INTEGER DEFAULT 0,
                        model_ms INTEGER DEFAULT 0,
                        tool_ms INTEGER DEFAULT 0,
                        receipt_hash TEXT DEFAULT '',
                        cache_hit INTEGER DEFAULT 0,
                        verifier_passed INTEGER DEFAULT 1,
                        verifier_failures TEXT DEFAULT '[]',
                        created_at REAL,
                        updated_at REAL,
                        UNIQUE(run_id, step_name, input_hash)
                    )
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TABLE IF NOT EXISTS dossiers (
                        dossier_id TEXT PRIMARY KEY,
                        run_id TEXT,
                        drug TEXT,
                        event TEXT,
                        as_of TEXT,
                        decision TEXT,
                        confidence TEXT,
                        payload TEXT,
                        created_at REAL
                    )
                    """
                )
            )
            conn.execute(
                text(
                    f"""
                    CREATE TABLE IF NOT EXISTS human_decisions (
                        id {pk_col},
                        dossier_id TEXT NOT NULL,
                        run_id TEXT NOT NULL,
                        reviewer_id TEXT NOT NULL,
                        agree_or_override TEXT NOT NULL,
                        final_decision TEXT NOT NULL,
                        rationale TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        supersedes_id INTEGER
                    )
                    """
                )
            )
            # Safe migration for pre-existing DBs lacking served_model
            cols = (
                [
                    r[1]
                    for r in conn.execute(text("PRAGMA table_info(steps)")).fetchall()
                ]
                if not self._is_postgres
                else [
                    r[0]
                    for r in conn.execute(
                        text(
                            "SELECT column_name FROM information_schema.columns "
                            "WHERE table_name = 'steps'"
                        )
                    ).fetchall()
                ]
            )
            if "served_model" not in cols:
                conn.execute(text("ALTER TABLE steps ADD COLUMN served_model TEXT DEFAULT ''"))
            if "step_version" not in cols:
                conn.execute(text("ALTER TABLE steps ADD COLUMN step_version TEXT DEFAULT '1'"))
            if "input_json" not in cols:
                conn.execute(text("ALTER TABLE steps ADD COLUMN input_json TEXT DEFAULT '{}'"))
            if "queue_ms" not in cols:
                conn.execute(text("ALTER TABLE steps ADD COLUMN queue_ms INTEGER DEFAULT 0"))
            if "model_ms" not in cols:
                conn.execute(text("ALTER TABLE steps ADD COLUMN model_ms INTEGER DEFAULT 0"))
            if "tool_ms" not in cols:
                conn.execute(text("ALTER TABLE steps ADD COLUMN tool_ms INTEGER DEFAULT 0"))
            if "receipt_hash" not in cols:
                conn.execute(text("ALTER TABLE steps ADD COLUMN receipt_hash TEXT DEFAULT ''"))
            run_cols = (
                [r[1] for r in conn.execute(text("PRAGMA table_info(runs)")).fetchall()]
                if not self._is_postgres
                else [
                    r[0]
                    for r in conn.execute(
                        text(
                            "SELECT column_name FROM information_schema.columns "
                            "WHERE table_name = 'runs'"
                        )
                    ).fetchall()
                ]
            )
            if "lag_days" not in run_cols:
                conn.execute(text("ALTER TABLE runs ADD COLUMN lag_days INTEGER"))
            if "config_sha256" not in run_cols:
                conn.execute(text("ALTER TABLE runs ADD COLUMN config_sha256 TEXT DEFAULT ''"))
            if "role_models" not in run_cols:
                conn.execute(text("ALTER TABLE runs ADD COLUMN role_models TEXT DEFAULT '{}'"))
            if "mode" not in run_cols:
                conn.execute(text("ALTER TABLE runs ADD COLUMN mode TEXT DEFAULT ''"))
            if "idempotency_key" not in run_cols:
                conn.execute(text("ALTER TABLE runs ADD COLUMN idempotency_key TEXT"))

    def create_run(
        self,
        run_id: str,
        as_of: str,
        budget_tokens: int,
        budget_cost_usd: float,
        arm: str = "B3",
        *,
        lag_days: int | None = None,
        config_sha256: str = "",
        role_models: dict[str, Any] | None = None,
        mode: str = "",
        idempotency_key: str | None = None,
    ) -> None:
        now = time.time()
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO runs "
                    "(id, status, created_at, updated_at, budget_tokens, "
                    "budget_cost_usd, as_of, arm, lag_days, config_sha256, "
                    "role_models, mode, idempotency_key) "
                    "VALUES (:id, 'running', :now, :now, :bt, :bc, :asof, :arm, "
                    ":lag, :csha, :rm, :mode, :ikey) "
                    "ON CONFLICT (id) DO NOTHING"
                ),
                {
                    "id": run_id,
                    "now": now,
                    "bt": budget_tokens,
                    "bc": budget_cost_usd,
                    "asof": as_of,
                    "arm": arm,
                    "lag": lag_days,
                    "csha": config_sha256,
                    "rm": json.dumps(role_models or {}, sort_keys=True),
                    "mode": mode,
                    "ikey": idempotency_key,
                },
            )

    def finish_run(self, run_id: str, status: str, result: dict[str, Any] | None = None) -> None:
        now = time.time()
        payload = json.dumps(result or {}, default=str)
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE runs SET status = :st, result = :res, updated_at = :now WHERE id = :id"
                ),
                {"st": status, "res": payload, "now": now, "id": run_id},
            )

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self.engine.begin() as conn:
            row = conn.execute(
                text(
                    "SELECT id, status, created_at, updated_at, budget_tokens, "
                    "budget_cost_usd, as_of, arm, result, lag_days, config_sha256, "
                    "role_models, mode, idempotency_key FROM runs WHERE id = :id"
                ),
                {"id": run_id},
            ).fetchone()
        if not row:
            return None
        return {
            "run_id": row[0],
            "status": row[1],
            "created_at": row[2],
            "updated_at": row[3],
            "budget_tokens": row[4],
            "budget_cost_usd": row[5],
            "as_of": row[6],
            "arm": row[7],
            "result": json.loads(row[8]) if row[8] else {},
            "lag_days": int(row[9]) if row[9] is not None else None,
            "config_sha256": str(row[10] or ""),
            "role_models": json.loads(row[11]) if row[11] else {},
            "mode": str(row[12] or ""),
            "idempotency_key": str(row[13]) if row[13] is not None else None,
        }

    def get_run_by_idempotency_key(self, idempotency_key: str) -> dict[str, Any] | None:
        if not idempotency_key:
            return None
        with self.engine.begin() as conn:
            row = conn.execute(
                text("SELECT id FROM runs WHERE idempotency_key = :ikey LIMIT 1"),
                {"ikey": idempotency_key},
            ).fetchone()
        return self.get_run(str(row[0])) if row else None

    def enqueue_step(
        self,
        run_id: str,
        step_name: str,
        input_hash: str,
        *,
        step_version: str = "1",
        input_json: str = "{}",
    ) -> None:
        now = time.time()
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO steps (
                        run_id, step_name, step_version, input_hash, input_json,
                        status, attempt, created_at, updated_at
                    )
                    VALUES (:run, :step, :ver, :ih, :ij, 'pending', 0, :now, :now)
                    ON CONFLICT (run_id, step_name, input_hash) DO NOTHING
                    """
                ),
                {
                    "run": run_id,
                    "step": step_name,
                    "ver": str(step_version),
                    "ih": input_hash,
                    "ij": input_json,
                    "now": now,
                },
            )

    def claim_step(
        self,
        run_id: str,
        step_name: str,
        input_hash: str,
        lease_seconds: float = 300.0,
        *,
        step_version: str = "1",
        input_json: str = "{}",
    ) -> int | None:
        """Idempotently enqueue and claim a step using FOR UPDATE SKIP LOCKED on Postgres."""
        now = time.time()
        expiry = now + lease_seconds
        params = {
            "run": run_id,
            "step": step_name,
            "ver": str(step_version),
            "ih": input_hash,
            "ij": input_json,
            "exp": expiry,
            "now": now,
        }
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO steps (
                        run_id, step_name, step_version, input_hash, input_json,
                        status, attempt, lease_expiry, created_at, updated_at
                    )
                    VALUES (:run, :step, :ver, :ih, :ij, 'pending', 0, :exp, :now, :now)
                    ON CONFLICT (run_id, step_name, input_hash) DO NOTHING
                    """
                ),
                params,
            )
            if self._is_postgres:
                picked = conn.execute(
                    text(
                        """
                        SELECT id FROM steps
                        WHERE run_id = :run AND step_name = :step
                          AND input_hash = :ih AND status IN ('pending', 'failed')
                        FOR UPDATE SKIP LOCKED
                        LIMIT 1
                        """
                    ),
                    params,
                ).fetchone()
                if not picked:
                    return None
                row = conn.execute(
                    text(
                        """
                        UPDATE steps
                        SET status = 'claimed', attempt = attempt + 1,
                            error = NULL, lease_expiry = :exp, updated_at = :now
                        WHERE id = :sid
                        RETURNING id
                        """
                    ),
                    {"sid": picked[0], "exp": expiry, "now": now},
                ).fetchone()
            else:
                row = conn.execute(
                    text(
                        """
                        UPDATE steps
                        SET status = 'claimed', attempt = attempt + 1,
                            error = NULL, lease_expiry = :exp, updated_at = :now
                        WHERE run_id = :run AND step_name = :step
                          AND input_hash = :ih AND status IN ('pending', 'failed')
                        RETURNING id
                        """
                    ),
                    params,
                ).fetchone()
        return int(row[0]) if row else None

    def claim_next_pending(
        self, run_id: str | None = None, lease_seconds: float = 300.0
    ) -> StepRecord | None:
        """Claim next pending (or expired-lease) step using SKIP LOCKED on Postgres."""
        now = time.time()
        expiry = now + lease_seconds
        with self.engine.begin() as conn:
            where_run = "AND run_id = :run" if run_id else ""
            if self._is_postgres:
                picked = conn.execute(
                    text(
                        f"""
                        SELECT id FROM steps
                        WHERE (status = 'pending' OR (status = 'claimed' AND lease_expiry < :now))
                        {where_run}
                        ORDER BY id ASC
                        FOR UPDATE SKIP LOCKED
                        LIMIT 1
                        """
                    ),
                    {"now": now, "run": run_id},
                ).fetchone()
            else:
                picked = conn.execute(
                    text(
                        f"""
                        SELECT id FROM steps
                        WHERE (status = 'pending' OR (status = 'claimed' AND lease_expiry < :now))
                        {where_run}
                        ORDER BY id ASC
                        LIMIT 1
                        """
                    ),
                    {"now": now, "run": run_id},
                ).fetchone()
            if not picked:
                return None
            row = conn.execute(
                text(
                    """
                    UPDATE steps
                    SET status = 'claimed', attempt = attempt + 1,
                        lease_expiry = :exp, updated_at = :now
                    WHERE id = :sid
                      AND (status = 'pending' OR (status = 'claimed' AND lease_expiry < :now))
                    RETURNING id, run_id, step_name, input_hash, status, attempt, lease_expiry,
                              output, error, model_id, tokens, cost, timing_ms, cache_hit,
                              verifier_passed, verifier_failures, served_model,
                              step_version, input_json
                    """
                ),
                {"sid": picked[0], "exp": expiry, "now": now},
            ).fetchone()
        if not row:
            return None
        return self._row_to_record(row)

    def resume_claimed(
        self,
        run_id: str,
        lease_seconds: float = 300.0,
        step_name: str | None = None,
        input_hash: str | None = None,
    ) -> list[int]:
        """Reclaim steps whose lease expired (e.g., worker killed mid-step)."""
        now = time.time()
        clauses = ["status = 'claimed'", "lease_expiry < :now", "run_id = :run"]
        params: dict[str, Any] = {
            "exp": now + lease_seconds,
            "now": now,
            "run": run_id,
        }
        if step_name is not None:
            clauses.append("step_name = :step")
            params["step"] = step_name
        if input_hash is not None:
            clauses.append("input_hash = :ih")
            params["ih"] = input_hash
        where_sql = " AND ".join(clauses)
        with self.engine.begin() as conn:
            rows = conn.execute(
                text(
                    f"""
                    UPDATE steps
                    SET status = 'claimed', attempt = attempt + 1,
                        lease_expiry = :exp, updated_at = :now
                    WHERE {where_sql}
                    RETURNING id
                    """
                ),
                params,
            ).fetchall()
        return [int(r[0]) for r in rows]

    def complete_step(
        self,
        step_id: int,
        output: str,
        cost: float,
        timing_ms: int,
        model_id: str = "",
        served_model: str = "",
        tokens: int = 0,
        cache_hit: bool = False,
        verifier_passed: bool = True,
        verifier_failures: list[str] | None = None,
        queue_ms: int = 0,
        model_ms: int = 0,
        tool_ms: int = 0,
        receipt_hash: str = "",
    ) -> None:
        now = time.time()
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    UPDATE steps
                    SET status='completed', output=:out, error=NULL, cost=:c, timing_ms=:t,
                        queue_ms=:qms, model_ms=:mms, tool_ms=:tms, receipt_hash=:rh,
                        model_id=:mid, served_model=:smid, tokens=:tok, cache_hit=:ch,
                        verifier_passed=:vp, verifier_failures=:vf, updated_at=:now
                    WHERE id=:id
                    """
                ),
                {
                    "out": output,
                    "c": cost,
                    "t": timing_ms,
                    "qms": queue_ms,
                    "mms": model_ms,
                    "tms": tool_ms,
                    "rh": receipt_hash,
                    "mid": model_id,
                    "smid": served_model,
                    "tok": tokens,
                    "ch": 1 if cache_hit else 0,
                    "vp": 1 if verifier_passed else 0,
                    "vf": json.dumps(verifier_failures or []),
                    "now": now,
                    "id": step_id,
                },
            )

    def fail_step(self, step_id: int, error: str) -> None:
        now = time.time()
        with self.engine.begin() as conn:
            conn.execute(
                text("UPDATE steps SET status='failed', error=:err, updated_at=:now WHERE id=:id"),
                {"err": error, "now": now, "id": step_id},
            )

    def step_status(self, run_id: str, step_name: str, input_hash: str) -> str | None:
        with self.engine.begin() as conn:
            row = conn.execute(
                text(
                    "SELECT status FROM steps "
                    "WHERE run_id=:run AND step_name=:step AND input_hash=:ih"
                ),
                {"run": run_id, "step": step_name, "ih": input_hash},
            ).fetchone()
        return str(row[0]) if row else None

    def get_step_output(self, run_id: str, step_name: str, input_hash: str) -> str | None:
        with self.engine.begin() as conn:
            row = conn.execute(
                text(
                    "SELECT output FROM steps "
                    "WHERE run_id=:run AND step_name=:step AND input_hash=:ih "
                    "AND status='completed'"
                ),
                {"run": run_id, "step": step_name, "ih": input_hash},
            ).fetchone()
        return str(row[0]) if row and row[0] is not None else None

    def list_steps(self, run_id: str) -> list[StepRecord]:
        with self.engine.begin() as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT id, run_id, step_name, input_hash, status, attempt, lease_expiry,
                           output, error, model_id, tokens, cost, timing_ms, cache_hit,
                           verifier_passed, verifier_failures, served_model,
                           step_version, input_json, queue_ms, model_ms, tool_ms, receipt_hash
                    FROM steps WHERE run_id = :run ORDER BY id ASC
                    """
                ),
                {"run": run_id},
            ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def save_dossier(self, dossier: dict[str, Any], run_id: str) -> None:
        judge = dossier.get("judge") or dossier.get("sections", {}).get("judge") or {}
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO dossiers (
                        dossier_id, run_id, drug, event, as_of,
                        decision, confidence, payload, created_at
                    )
                    VALUES (:did, :rid, :drug, :ev, :asof, :dec, :conf, :pay, :now)
                    ON CONFLICT (dossier_id)
                    DO UPDATE SET payload = :pay, decision = :dec, confidence = :conf
                    """
                ),
                {
                    "did": dossier.get("dossier_id", ""),
                    "rid": run_id,
                    "drug": dossier.get("drug", ""),
                    "ev": dossier.get("event", ""),
                    "asof": dossier.get("as_of", ""),
                    "dec": dossier.get("decision") or judge.get("decision", "MONITOR"),
                    "conf": dossier.get("confidence") or judge.get("confidence", "low"),
                    "pay": json.dumps(dossier, default=str),
                    "now": time.time(),
                },
            )

    def append_human_decision(
        self,
        *,
        dossier_id: str,
        run_id: str,
        reviewer_id: str,
        agree_or_override: str,
        final_decision: str,
        rationale: str,
        created_at: str,
    ) -> dict[str, Any]:
        """Append-only human decision record; never mutates existing decisions or AI dossier."""
        clean_rat = rationale.strip()
        if not clean_rat:
            raise ValueError("rationale is required")
        with self.engine.begin() as conn:
            prev = conn.execute(
                text(
                    "SELECT id FROM human_decisions WHERE dossier_id = :did "
                    "ORDER BY id DESC LIMIT 1"
                ),
                {"did": dossier_id},
            ).fetchone()
            sup_id = int(prev[0]) if prev else None
            row = conn.execute(
                text(
                    """
                    INSERT INTO human_decisions (
                        dossier_id, run_id, reviewer_id, agree_or_override,
                        final_decision, rationale, created_at, supersedes_id
                    )
                    VALUES (:did, :rid, :rev, :ao, :fd, :rat, :ts, :sup)
                    RETURNING id
                    """
                ),
                {
                    "did": dossier_id,
                    "rid": run_id,
                    "rev": reviewer_id,
                    "ao": agree_or_override,
                    "fd": final_decision,
                    "rat": clean_rat,
                    "ts": created_at,
                    "sup": sup_id,
                },
            ).fetchone()
            new_id = int(row[0]) if row else 0
        return {
            "id": new_id,
            "dossier_id": dossier_id,
            "run_id": run_id,
            "reviewer_id": reviewer_id,
            "agree_or_override": agree_or_override,
            "final_decision": final_decision,
            "rationale": clean_rat,
            "created_at": created_at,
            "supersedes_id": sup_id,
        }

    def list_human_decisions(self, dossier_id: str) -> list[dict[str, Any]]:
        with self.engine.begin() as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT id, dossier_id, run_id, reviewer_id, agree_or_override,
                           final_decision, rationale, created_at, supersedes_id
                    FROM human_decisions
                    WHERE dossier_id = :did
                    ORDER BY id ASC
                    """
                ),
                {"did": dossier_id},
            ).fetchall()
        return [
            {
                "id": int(r[0]),
                "dossier_id": str(r[1]),
                "run_id": str(r[2]),
                "reviewer_id": str(r[3]),
                "agree_or_override": str(r[4]),
                "final_decision": str(r[5]),
                "rationale": str(r[6]),
                "created_at": str(r[7]),
                "supersedes_id": int(r[8]) if r[8] is not None else None,
            }
            for r in rows
        ]

    def get_dossier(self, dossier_id: str) -> dict[str, Any] | None:
        with self.engine.begin() as conn:
            row = conn.execute(
                text("SELECT payload FROM dossiers WHERE dossier_id = :did"),
                {"did": dossier_id},
            ).fetchone()
        if not row or not row[0]:
            return None
        loaded = json.loads(str(row[0]))
        return loaded if isinstance(loaded, dict) else None

    def list_dossiers(
        self,
        limit: int = 50,
        offset: int = 0,
        drug: str | None = None,
        decision: str | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        clauses: list[str] = []
        params: dict[str, Any] = {"lim": limit, "off": offset}
        if drug:
            clauses.append("UPPER(drug) = :drug")
            params["drug"] = drug.strip().upper()
        if decision:
            clauses.append("UPPER(decision) = :dec")
            params["dec"] = decision.strip().upper()
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.engine.begin() as conn:
            total_row = conn.execute(
                text(f"SELECT COUNT(*) FROM dossiers {where_sql}"), params
            ).fetchone()
            total = int(total_row[0]) if total_row else 0
            rows = conn.execute(
                text(
                    f"SELECT payload FROM dossiers {where_sql} "
                    "ORDER BY created_at DESC LIMIT :lim OFFSET :off"
                ),
                params,
            ).fetchall()
        items = [json.loads(str(r[0])) for r in rows if r and r[0]]
        return items, total

    def list_runs(
        self,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        with self.engine.begin() as conn:
            total_row = conn.execute(text("SELECT COUNT(*) FROM runs")).fetchone()
            total = int(total_row[0]) if total_row else 0
            rows = conn.execute(
                text(
                    "SELECT id, status, created_at, updated_at, budget_tokens, "
                    "budget_cost_usd, as_of, arm FROM runs "
                    "ORDER BY created_at DESC LIMIT :lim OFFSET :off"
                ),
                {"lim": limit, "off": offset},
            ).fetchall()
        runs = [
            {
                "run_id": str(r[0]),
                "status": str(r[1]),
                "created_at": r[2],
                "updated_at": r[3],
                "budget_tokens": r[4],
                "budget_cost_usd": r[5],
                "as_of": r[6],
                "arm": r[7],
            }
            for r in rows
        ]
        return runs, total

    @staticmethod
    def _row_to_record(row: Any) -> StepRecord:
        return StepRecord(
            id=int(row[0]),
            run_id=str(row[1]),
            step_name=str(row[2]),
            input_hash=str(row[3]),
            status=str(row[4]),
            attempt=int(row[5] or 0),
            lease_expiry=float(row[6]) if row[6] is not None else None,
            output=str(row[7]) if row[7] is not None else None,
            error=str(row[8]) if row[8] is not None else None,
            model_id=str(row[9] or ""),
            tokens=int(row[10] or 0),
            cost=float(row[11] or 0.0),
            timing_ms=int(row[12] or 0),
            cache_hit=bool(row[13]),
            verifier_passed=bool(row[14] if row[14] is not None else 1),
            verifier_failures=json.loads(str(row[15])) if row[15] else [],
            served_model=str(row[16] or "") if len(row) > 16 else "",
            step_version=str(row[17] or "1") if len(row) > 17 else "1",
            input_json=str(row[18] or "{}") if len(row) > 18 else "{}",
            queue_ms=int(row[19] or 0) if len(row) > 19 else 0,
            model_ms=int(row[20] or 0) if len(row) > 20 else 0,
            tool_ms=int(row[21] or 0) if len(row) > 21 else 0,
            receipt_hash=str(row[22] or "") if len(row) > 22 else "",
        )


__all__ = ["StepJournal", "StepRecord", "tracer"]
