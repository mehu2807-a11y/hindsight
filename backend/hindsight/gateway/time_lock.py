"""Time-Lock Gateway.

Every method signature includes ``as_of``. Every response carries ``source_id``,
``source_date``, and ``as_of``, and is stored in an evidence table with
``evidence_id = SHA-256(content)`` and full text. Future-dated items are dropped
and logged to the audit log.

SrLC drug-level ground truth and ``reference_set`` access are blocked for agents
and replay; only the ``eval`` package may read them via ``EvalGateway``
(capability separation enforced by class + import-linter contract).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import pathlib
import sqlite3
import threading
from dataclasses import dataclass, field
from typing import Any

from hindsight.gateway.falsification import (
    run_dechallenge_rechallenge,
    run_duplicate_robust,
    run_exclude_cosuspect,
    run_indication_matched_prr,
    run_reporter_stratified,
    run_stimulated_reporting,
    run_time_to_onset,
)


@dataclass
class GatewayResponse:
    source_id: str
    source_date: str | None
    as_of: str
    items: list[dict[str, Any]]
    dropped_future: int = 0
    drop_reasons: list[str] = field(default_factory=list)
    evidence_ids: list[str] = field(default_factory=list)


def _norm_as_of(as_of: str | dt.date) -> str:
    if isinstance(as_of, dt.datetime):
        return as_of.date().isoformat()
    if isinstance(as_of, dt.date):
        return as_of.isoformat()
    return dt.date.fromisoformat(str(as_of).strip()[:10]).isoformat()


def _serialize_item(item: dict[str, Any]) -> str:
    content = item.get("_content")
    if isinstance(content, str) and content:
        return content
    clean = {k: v for k, v in item.items() if k != "evidence_id"}
    return json.dumps(clean, sort_keys=True, separators=(",", ":"), default=str)


class TimeLockGateway:
    def __init__(self, db_path: str = ":memory:"):
        self.db_path = db_path
        if db_path != ":memory:":
            pathlib.Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(db_path, check_same_thread=False, timeout=30.0)
        self._lock = threading.RLock()
        self._init_tables()
        self.audit: list[dict[str, Any]] = []

    def _init_tables(self) -> None:
        with self._lock:
            if self.db_path != ":memory:":
                self.con.execute("PRAGMA journal_mode=WAL")
                self.con.execute("PRAGMA synchronous=NORMAL")
                self.con.execute("PRAGMA busy_timeout=5000")
            self.con.execute(
                """
                CREATE TABLE IF NOT EXISTS evidence (
                    evidence_id TEXT PRIMARY KEY,
                    source_id TEXT,
                    source_date TEXT,
                    as_of TEXT,
                    content_hash TEXT,
                    content TEXT
                )
                """
            )
            self.con.execute(
                """
                CREATE TABLE IF NOT EXISTS evidence_seen (
                    evidence_id TEXT,
                    as_of TEXT,
                    PRIMARY KEY (evidence_id, as_of)
                )
                """
            )
            self.con.execute(
                "INSERT OR IGNORE INTO evidence_seen (evidence_id, as_of) "
                "SELECT evidence_id, as_of FROM evidence "
                "WHERE evidence_id IS NOT NULL AND as_of IS NOT NULL"
            )
            self.con.execute(
                """
                CREATE TABLE IF NOT EXISTS audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT,
                    step TEXT,
                    tool TEXT,
                    parameters TEXT,
                    as_of TEXT,
                    items_returned INTEGER,
                    items_dropped INTEGER,
                    reason TEXT
                )
                """
            )
            self.con.commit()

    @staticmethod
    def _sha256(content: str) -> str:
        return hashlib.sha256(content.encode("utf-8")).hexdigest()

    def _store(
        self,
        default_source_id: str,
        default_source_date: str | None,
        as_of: str,
        items: list[dict[str, Any]],
    ) -> list[str]:
        eids: list[str] = []
        with self._lock:
            for it in items:
                content = _serialize_item(it)
                digest = self._sha256(content)
                eid = str(it.get("evidence_id") or digest)
                src_id = str(it.get("source_id") or default_source_id)
                src_dt = it.get("source_date", default_source_date)
                it["evidence_id"] = eid
                it.setdefault("_content", content)
                self.con.execute(
                    "INSERT OR IGNORE INTO evidence "
                    "(evidence_id, source_id, source_date, as_of, content_hash, content) "
                    "VALUES (?,?,?,?,?,?)",
                    (eid, src_id, src_dt, as_of, digest, content),
                )
                self.con.execute(
                    "INSERT OR IGNORE INTO evidence_seen (evidence_id, as_of) VALUES (?,?)",
                    (eid, as_of),
                )
                eids.append(eid)
            self.con.commit()
        return eids

    def store_computed_evidence(
        self,
        run_id: str,
        step: str,
        source_id: str,
        as_of: str | dt.date,
        payload: dict[str, Any],
    ) -> str:
        """Store deterministic code-computed evidence (stats, profiler) with SHA-256 evidence_id."""
        as_of_s = _norm_as_of(as_of)
        content = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
        eid = self._sha256(content)
        with self._lock:
            self.con.execute(
                "INSERT OR IGNORE INTO evidence "
                "(evidence_id, source_id, source_date, as_of, content_hash, content) "
                "VALUES (?,?,?,?,?,?)",
                (eid, source_id, as_of_s, as_of_s, eid, content),
            )
            self.con.execute(
                "INSERT OR IGNORE INTO evidence_seen (evidence_id, as_of) VALUES (?,?)",
                (eid, as_of_s),
            )
            self.con.commit()
        self._audit(run_id, step, source_id, f"evidence_id={eid}", as_of_s, 1, 0, "")
        return eid

    def _audit(
        self,
        run_id: str,
        step: str,
        tool: str,
        parameters: str,
        as_of: str,
        returned: int,
        dropped: int,
        reason: str,
    ) -> None:
        with self._lock:
            self.con.execute(
                "INSERT INTO audit "
                "(run_id, step, tool, parameters, as_of, items_returned, items_dropped, reason) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (run_id, step, tool, parameters, as_of, returned, dropped, reason),
            )
            self.con.commit()
            self.audit.append(
                {
                    "run_id": run_id,
                    "step": step,
                    "tool": tool,
                    "parameters": parameters,
                    "as_of": as_of,
                    "items_returned": returned,
                    "items_dropped": dropped,
                    "reason": reason,
                }
            )

    def _drop_future(
        self,
        items: list[dict[str, Any]],
        as_of: str,
        require_source_date: bool = False,
    ) -> tuple[list[dict[str, Any]], int, list[str]]:
        kept: list[dict[str, Any]] = []
        dropped = 0
        reasons: list[str] = []
        as_of_date = dt.date.fromisoformat(as_of)
        for it in items:
            present_dates = [
                it[k] for k in ("source_date", "edat", "label_date") if it.get(k)
            ]
            if not present_dates:
                if require_source_date:
                    dropped += 1
                    lbl = it.get("source_id") or it.get("pmid") or "item"
                    reasons.append(f"missing source_date/edat for {lbl}")
                    continue
                kept.append(it)
                continue
            bad_item = False
            for sd in present_dates:
                try:
                    sd_date = dt.date.fromisoformat(str(sd)[:10])
                except ValueError:
                    if require_source_date:
                        dropped += 1
                        reasons.append(f"unparseable source_date {sd!r}")
                        bad_item = True
                        break
                    continue
                if sd_date > as_of_date:
                    dropped += 1
                    reasons.append(f"future-dated source_date {sd} > as_of {as_of}")
                    bad_item = True
                    break
            if not bad_item:
                kept.append(it)
        return kept, dropped, reasons

    def faers_cases(
        self,
        run_id: str,
        step: str,
        as_of: str | dt.date,
        cases: list[dict[str, Any]],
        lag_days: int = 0,
        deleted_caseids: set[int] | None = None,
    ) -> GatewayResponse:
        from hindsight.data.faers.dedupe import as_of_cases, parse_fda_dt

        as_of_s = _norm_as_of(as_of)
        cutoff = dt.date.fromisoformat(as_of_s) - dt.timedelta(days=lag_days)
        kept: list[dict[str, Any]] = []
        dropped = 0
        reasons: list[str] = []
        deleted = deleted_caseids or set()
        for row in cases:
            cid = row.get("caseid")
            if cid in deleted:
                dropped += 1
                reasons.append(f"case {cid} excluded (deleted)")
                continue
            fda_dt = parse_fda_dt(row.get("fda_dt"))
            if fda_dt is None or fda_dt > cutoff:
                dropped += 1
                reasons.append(f"case {cid} fda_dt {fda_dt} after cutoff {cutoff}")
                continue
            kept.append(row)
        selected = as_of_cases(
            kept, dt.date.fromisoformat(as_of_s), lag_days=lag_days, deleted_caseids=deleted
        )
        items = [c.model_dump() for c in selected]
        for it in items:
            it["source_date"] = (
                parse_fda_dt(it.get("fda_dt")).isoformat()  # type: ignore[union-attr]
                if parse_fda_dt(it.get("fda_dt"))
                else None
            )
            it["source_id"] = f"faers:case:{it.get('caseid')}:v{it.get('caseversion')}"
        eids = self._store("faers", None, as_of_s, items)
        self._audit(
            run_id,
            step,
            "faers_cases",
            f"lag_days={lag_days}",
            as_of_s,
            len(items),
            dropped,
            "; ".join(reasons[:5]),
        )
        return GatewayResponse(
            source_id="faers",
            source_date=None,
            as_of=as_of_s,
            items=items,
            dropped_future=dropped,
            drop_reasons=reasons,
            evidence_ids=eids,
        )

    def pubmed_records(
        self,
        run_id: str,
        step: str,
        as_of: str | dt.date,
        records: list[dict[str, Any]],
    ) -> GatewayResponse:
        as_of_s = _norm_as_of(as_of)
        kept, dropped, reasons = self._drop_future(records, as_of_s, require_source_date=True)
        eids = self._store("pubmed", None, as_of_s, kept)
        self._audit(
            run_id,
            step,
            "pubmed_records",
            f"input={len(records)}",
            as_of_s,
            len(kept),
            dropped,
            "; ".join(reasons[:5]),
        )
        return GatewayResponse(
            source_id="pubmed",
            source_date=None,
            as_of=as_of_s,
            items=kept,
            dropped_future=dropped,
            drop_reasons=reasons,
            evidence_ids=eids,
        )

    def label_version(
        self,
        run_id: str,
        step: str,
        as_of: str | dt.date,
        record: dict[str, Any] | None,
    ) -> GatewayResponse:
        as_of_s = _norm_as_of(as_of)
        if record is None:
            self._audit(run_id, step, "label_version", "", as_of_s, 0, 0, "no label in force at T")
            return GatewayResponse(
                source_id="dailymed",
                source_date=None,
                as_of=as_of_s,
                items=[],
                dropped_future=0,
                drop_reasons=["UNKNOWN: no label in force at T"],
            )
        sd = record.get("source_date")
        drop = False
        reason = ""
        if sd:
            try:
                if dt.date.fromisoformat(str(sd)[:10]) > dt.date.fromisoformat(as_of_s):
                    drop = True
                    reason = f"label version {sd} after as_of {as_of_s}"
            except ValueError:
                drop = True
                reason = f"unparseable label source_date {sd!r}"
        else:
            drop = True
            reason = "missing label source_date"
        if drop:
            self._audit(run_id, step, "label_version", "", as_of_s, 0, 1, reason)
            return GatewayResponse(
                source_id="dailymed",
                source_date=None,
                as_of=as_of_s,
                items=[],
                dropped_future=1,
                drop_reasons=[reason],
            )
        item = dict(record)
        eids = self._store("dailymed", str(sd), as_of_s, [item])
        self._audit(run_id, step, "label_version", "", as_of_s, 1, 0, "")
        return GatewayResponse(
            source_id=str(item.get("source_id") or "dailymed"),
            source_date=str(sd),
            as_of=as_of_s,
            items=[item],
            dropped_future=0,
            drop_reasons=[],
            evidence_ids=eids,
        )

    def class_srlc(
        self,
        run_id: str,
        step: str,
        as_of: str | dt.date,
        target_drug: str,
        drug_class: str,
        entries: list[dict[str, Any]],
    ) -> GatewayResponse:
        """Public class-level SrLC records for *other* drugs in the same class dated <= as_of."""
        as_of_s = _norm_as_of(as_of)
        class_entries = [
            e
            for e in entries
            if (e.get("drug") or "").strip().lower() != target_drug.strip().lower()
            and (
                not drug_class
                or (e.get("drug_class") or "").strip().lower() == drug_class.strip().lower()
            )
        ]
        kept, dropped, reasons = self._drop_future(class_entries, as_of_s, require_source_date=True)
        eids = self._store("class_srlc", None, as_of_s, kept)
        self._audit(
            run_id,
            step,
            "class_srlc",
            f"target={target_drug},class={drug_class}",
            as_of_s,
            len(kept),
            dropped,
            "; ".join(reasons[:5]),
        )
        return GatewayResponse(
            source_id="class_srlc",
            source_date=None,
            as_of=as_of_s,
            items=kept,
            dropped_future=dropped,
            drop_reasons=reasons,
            evidence_ids=eids,
        )

    def drug_metadata(
        self,
        run_id: str,
        step: str,
        as_of: str | dt.date,
        metadata: dict[str, Any],
    ) -> GatewayResponse:
        as_of_s = _norm_as_of(as_of)
        item = dict(metadata)
        item.setdefault("source_date", as_of_s)
        item.setdefault("metadata_vintage", "umls_2026ab_current")
        item.setdefault(
            "vintage_note",
            "Current RxNorm/MED-RT/EPC metadata; not historically frozen to as_of.",
        )
        eids = self._store("rxnorm", as_of_s, as_of_s, [item])
        self._audit(run_id, step, "drug_metadata", str(metadata.get("drug", "")), as_of_s, 1, 0, "")
        return GatewayResponse(
            source_id="rxnorm",
            source_date=as_of_s,
            as_of=as_of_s,
            items=[item],
            dropped_future=0,
            drop_reasons=[],
            evidence_ids=eids,
        )

    def audit_for_run(self, run_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.con.execute(
                "SELECT run_id, step, tool, parameters, as_of, "
                "items_returned, items_dropped, reason "
                "FROM audit WHERE run_id = ? ORDER BY id ASC",
                (run_id,),
            ).fetchall()
        return [
            {
                "run_id": r[0],
                "step": r[1],
                "tool": r[2],
                "parameters": r[3],
                "as_of": r[4],
                "items_returned": r[5],
                "items_dropped": r[6],
                "reason": r[7],
            }
            for r in rows
        ]

    def get_evidence(
        self, evidence_id: str, as_of: str | None = None
    ) -> dict[str, Any] | None:
        with self._lock:
            row = self.con.execute(
                "SELECT evidence_id, source_id, source_date, as_of, content_hash, content "
                "FROM evidence WHERE evidence_id = ?",
                (evidence_id,),
            ).fetchone()
            if not row:
                return None
            eff_as_of = row[3]
            if as_of is not None:
                norm_t = _norm_as_of(as_of)
                seen = self.con.execute(
                    "SELECT 1 FROM evidence_seen WHERE evidence_id = ? AND as_of = ?",
                    (evidence_id, norm_t),
                ).fetchone()
                if seen:
                    eff_as_of = norm_t
                else:
                    t_dt = dt.date.fromisoformat(norm_t)
                    src_s = str(row[2] or "")[:10]
                    row_s = str(row[3] or "")[:10]
                    for check_s in (src_s, row_s):
                        if check_s:
                            try:
                                if dt.date.fromisoformat(check_s) > t_dt:
                                    return None
                            except ValueError:
                                return None
        return {
            "evidence_id": row[0],
            "source_id": row[1],
            "source_date": row[2],
            "as_of": eff_as_of,
            "content_hash": row[4],
            "content": row[5],
        }

    def _filter_cases_as_of(
        self, cases: list[dict[str, Any]], as_of_s: str, lag_days: int = 0
    ) -> tuple[list[dict[str, Any]], int]:
        from hindsight.data.faers.dedupe import parse_fda_dt

        cutoff = dt.date.fromisoformat(as_of_s) - dt.timedelta(days=lag_days)
        kept: list[dict[str, Any]] = []
        dropped = 0
        for row in cases:
            fd = parse_fda_dt(row.get("fda_dt"))
            if fd is None or fd > cutoff:
                dropped += 1
            else:
                kept.append(row)
        return kept, dropped

    def _store_falsification(
        self,
        run_id: str,
        step: str,
        as_of_s: str,
        test_name: str,
        drug: str,
        event: str,
        payload: dict[str, Any],
        dropped: int = 0,
        params: str = "",
    ) -> GatewayResponse:
        src_id = f"falsification:{test_name}:{drug.upper()}:{event.lower()}"
        eid = self.store_computed_evidence(run_id, step, src_id, as_of_s, payload)
        self._audit(run_id, step, src_id, params, as_of_s, 1, dropped, "")
        item = {**payload, "evidence_id": eid, "source_id": src_id, "source_date": as_of_s}
        return GatewayResponse(
            source_id=src_id,
            source_date=as_of_s,
            as_of=as_of_s,
            items=[item],
            dropped_future=dropped,
            evidence_ids=[eid],
        )

    def indication_matched_prr(
        self,
        run_id: str,
        step: str,
        as_of: str | dt.date,
        *,
        drug: str,
        event: str,
        indication: str,
        cases: list[dict[str, Any]],
        drug_rows: list[dict[str, Any]],
        reac_rows: list[dict[str, Any]],
        indi_rows: list[dict[str, Any]],
        target_aliases: set[str],
        lag_days: int = 0,
    ) -> GatewayResponse:
        as_of_s = _norm_as_of(as_of)
        kept, dropped = self._filter_cases_as_of(cases, as_of_s, lag_days)
        res = run_indication_matched_prr(
            drug=drug,
            event=event,
            as_of=as_of_s,
            indication=indication,
            cases=kept,
            drug_rows=drug_rows,
            reac_rows=reac_rows,
            indi_rows=indi_rows,
            target_aliases=target_aliases,
        )
        return self._store_falsification(
            run_id, step, as_of_s, "indication_matched_prr", drug, event, res, dropped, indication
        )

    def exclude_cosuspect(
        self,
        run_id: str,
        step: str,
        as_of: str | dt.date,
        *,
        drug: str,
        event: str,
        cosuspect_drug: str,
        cases: list[dict[str, Any]],
        drug_rows: list[dict[str, Any]],
        reac_rows: list[dict[str, Any]],
        target_aliases: set[str],
        lag_days: int = 0,
    ) -> GatewayResponse:
        as_of_s = _norm_as_of(as_of)
        kept, dropped = self._filter_cases_as_of(cases, as_of_s, lag_days)
        res = run_exclude_cosuspect(
            drug=drug,
            event=event,
            as_of=as_of_s,
            cosuspect_drug=cosuspect_drug,
            cases=kept,
            drug_rows=drug_rows,
            reac_rows=reac_rows,
            target_aliases=target_aliases,
        )
        return self._store_falsification(
            run_id, step, as_of_s, "exclude_cosuspect", drug, event, res, dropped, cosuspect_drug
        )

    def reporter_stratified(
        self,
        run_id: str,
        step: str,
        as_of: str | dt.date,
        *,
        drug: str,
        event: str,
        cases: list[dict[str, Any]],
        drug_rows: list[dict[str, Any]],
        reac_rows: list[dict[str, Any]],
        target_aliases: set[str],
        lag_days: int = 0,
    ) -> GatewayResponse:
        as_of_s = _norm_as_of(as_of)
        kept, dropped = self._filter_cases_as_of(cases, as_of_s, lag_days)
        res = run_reporter_stratified(
            drug=drug,
            event=event,
            as_of=as_of_s,
            cases=kept,
            drug_rows=drug_rows,
            reac_rows=reac_rows,
            target_aliases=target_aliases,
        )
        return self._store_falsification(
            run_id, step, as_of_s, "reporter_stratified", drug, event, res, dropped
        )

    def dechallenge_rechallenge(
        self,
        run_id: str,
        step: str,
        as_of: str | dt.date,
        *,
        drug: str,
        event: str,
        cases: list[dict[str, Any]],
        drug_rows: list[dict[str, Any]],
        reac_rows: list[dict[str, Any]],
        target_aliases: set[str],
        lag_days: int = 0,
    ) -> GatewayResponse:
        as_of_s = _norm_as_of(as_of)
        kept, dropped = self._filter_cases_as_of(cases, as_of_s, lag_days)
        res = run_dechallenge_rechallenge(
            drug=drug,
            event=event,
            as_of=as_of_s,
            cases=kept,
            drug_rows=drug_rows,
            reac_rows=reac_rows,
            target_aliases=target_aliases,
        )
        return self._store_falsification(
            run_id, step, as_of_s, "dechallenge_rechallenge", drug, event, res, dropped
        )

    def time_to_onset(
        self,
        run_id: str,
        step: str,
        as_of: str | dt.date,
        *,
        drug: str,
        event: str,
        cases: list[dict[str, Any]],
        drug_rows: list[dict[str, Any]],
        reac_rows: list[dict[str, Any]],
        ther_rows: list[dict[str, Any]],
        target_aliases: set[str],
        lag_days: int = 0,
    ) -> GatewayResponse:
        as_of_s = _norm_as_of(as_of)
        kept, dropped = self._filter_cases_as_of(cases, as_of_s, lag_days)
        res = run_time_to_onset(
            drug=drug,
            event=event,
            as_of=as_of_s,
            cases=kept,
            drug_rows=drug_rows,
            reac_rows=reac_rows,
            ther_rows=ther_rows,
            target_aliases=target_aliases,
        )
        return self._store_falsification(
            run_id, step, as_of_s, "time_to_onset", drug, event, res, dropped
        )

    def duplicate_robust(
        self,
        run_id: str,
        step: str,
        as_of: str | dt.date,
        *,
        drug: str,
        event: str,
        cases: list[dict[str, Any]],
        drug_rows: list[dict[str, Any]],
        reac_rows: list[dict[str, Any]],
        target_aliases: set[str],
        lag_days: int = 0,
    ) -> GatewayResponse:
        as_of_s = _norm_as_of(as_of)
        kept, dropped = self._filter_cases_as_of(cases, as_of_s, lag_days)
        res = run_duplicate_robust(
            drug=drug,
            event=event,
            as_of=as_of_s,
            cases=kept,
            drug_rows=drug_rows,
            reac_rows=reac_rows,
            target_aliases=target_aliases,
        )
        return self._store_falsification(
            run_id, step, as_of_s, "duplicate_robust", drug, event, res, dropped
        )

    def stimulated_reporting(
        self,
        run_id: str,
        step: str,
        as_of: str | dt.date,
        *,
        drug: str,
        event: str,
        quarterly_counts: list[dict[str, Any]],
        pubmed_records: list[dict[str, Any]],
    ) -> GatewayResponse:
        as_of_s = _norm_as_of(as_of)
        kept_pm, dropped, _ = self._drop_future(pubmed_records, as_of_s, require_source_date=True)
        res = run_stimulated_reporting(
            drug=drug,
            event=event,
            as_of=as_of_s,
            quarterly_counts=quarterly_counts,
            pubmed_records=kept_pm,
        )
        return self._store_falsification(
            run_id, step, as_of_s, "stimulated_reporting", drug, event, res, dropped
        )

    def public_srlc_entries(
        self,
        run_id: str,
        step: str,
        as_of: str | dt.date,
        entries: list[dict[str, Any]],
    ) -> GatewayResponse:
        """Public FDA SrLC notices dated <= as_of (strictly separate from reference_set)."""
        as_of_s = _norm_as_of(as_of)
        kept, dropped, reasons = self._drop_future(entries, as_of_s, require_source_date=True)
        eids = self._store("public_srlc", None, as_of_s, kept)
        self._audit(
            run_id,
            step,
            "public_srlc_entries",
            f"input={len(entries)}",
            as_of_s,
            len(kept),
            dropped,
            "; ".join(reasons[:5]),
        )
        return GatewayResponse(
            source_id="public_srlc",
            source_date=None,
            as_of=as_of_s,
            items=kept,
            dropped_future=dropped,
            drop_reasons=reasons,
            evidence_ids=eids,
        )

    def close(self) -> None:
        with self._lock:
            self.con.close()


class EvalGateway(TimeLockGateway):
    """Capability-separated subclass for the eval package only: reads SrLC and reference_set."""

    def slrc_entries(
        self, run_id: str, step: str, as_of: str | dt.date, entries: list[dict[str, Any]]
    ) -> GatewayResponse:
        as_of_s = _norm_as_of(as_of)
        kept, dropped, reasons = self._drop_future(entries, as_of_s, require_source_date=True)
        eids = self._store("srlc", None, as_of_s, kept)
        self._audit(
            run_id, step, "slrc_entries", "", as_of_s, len(kept), dropped, "; ".join(reasons[:5])
        )
        return GatewayResponse(
            source_id="srlc",
            source_date=None,
            as_of=as_of_s,
            items=kept,
            dropped_future=dropped,
            drop_reasons=reasons,
            evidence_ids=eids,
        )


__all__ = ["TimeLockGateway", "EvalGateway", "GatewayResponse"]
