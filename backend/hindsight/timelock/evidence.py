"""Standalone content-addressed evidence store with multi-date evidence_seen tracking."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import pathlib
import sqlite3
import threading
from typing import Any


def _norm_iso(as_of: str | dt.date) -> str:
    if isinstance(as_of, dt.datetime):
        return as_of.date().isoformat()
    if isinstance(as_of, dt.date):
        return as_of.isoformat()
    return dt.date.fromisoformat(str(as_of).strip()[:10]).isoformat()


def serialize_evidence(item: dict[str, Any]) -> str:
    content = item.get("_content")
    if isinstance(content, str) and content:
        return content
    clean = {k: v for k, v in item.items() if k != "evidence_id"}
    return json.dumps(clean, sort_keys=True, separators=(",", ":"), default=str)


class EvidenceStore:
    """Content-hashed (SHA-256) evidence table with strict as_of visibility checks."""

    def __init__(self, db_path: str = ":memory:") -> None:
        self.db_path = db_path
        if db_path != ":memory:":
            pathlib.Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._con = sqlite3.connect(db_path, check_same_thread=False, timeout=30.0)
        self._lock = threading.RLock()
        self._init_tables()

    def _init_tables(self) -> None:
        with self._lock:
            if self.db_path != ":memory:":
                self._con.execute("PRAGMA journal_mode=WAL")
                self._con.execute("PRAGMA synchronous=NORMAL")
                self._con.execute("PRAGMA busy_timeout=5000")
            self._con.execute(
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
            self._con.execute(
                """
                CREATE TABLE IF NOT EXISTS evidence_seen (
                    evidence_id TEXT,
                    as_of TEXT,
                    PRIMARY KEY (evidence_id, as_of)
                )
                """
            )
            self._con.commit()

    @staticmethod
    def sha256(content: str) -> str:
        return hashlib.sha256(content.encode("utf-8")).hexdigest()

    def store_items(
        self,
        default_source_id: str,
        default_source_date: str | None,
        as_of: str | dt.date,
        items: list[dict[str, Any]],
    ) -> list[str]:
        as_of_s = _norm_iso(as_of)
        eids: list[str] = []
        with self._lock:
            for it in items:
                content = serialize_evidence(it)
                digest = self.sha256(content)
                eid = str(it.get("evidence_id") or digest)
                src_id = str(it.get("source_id") or default_source_id)
                src_dt = it.get("source_date", default_source_date)
                it["evidence_id"] = eid
                it.setdefault("_content", content)
                self._con.execute(
                    "INSERT OR IGNORE INTO evidence "
                    "(evidence_id, source_id, source_date, as_of, content_hash, content) "
                    "VALUES (?,?,?,?,?,?)",
                    (eid, src_id, src_dt, as_of_s, digest, content),
                )
                self._con.execute(
                    "INSERT OR IGNORE INTO evidence_seen (evidence_id, as_of) VALUES (?,?)",
                    (eid, as_of_s),
                )
                eids.append(eid)
            self._con.commit()
        return eids

    def store_computed(
        self,
        source_id: str,
        as_of: str | dt.date,
        payload: dict[str, Any],
    ) -> str:
        as_of_s = _norm_iso(as_of)
        content = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
        eid = self.sha256(content)
        with self._lock:
            self._con.execute(
                "INSERT OR IGNORE INTO evidence "
                "(evidence_id, source_id, source_date, as_of, content_hash, content) "
                "VALUES (?,?,?,?,?,?)",
                (eid, source_id, as_of_s, as_of_s, eid, content),
            )
            self._con.execute(
                "INSERT OR IGNORE INTO evidence_seen (evidence_id, as_of) VALUES (?,?)",
                (eid, as_of_s),
            )
            self._con.commit()
        return eid

    def get(self, evidence_id: str, as_of: str | None = None) -> dict[str, Any] | None:
        with self._lock:
            row = self._con.execute(
                "SELECT evidence_id, source_id, source_date, as_of, content_hash, content "
                "FROM evidence WHERE evidence_id = ?",
                (evidence_id,),
            ).fetchone()
            if not row:
                return None
            eff_as_of = row[3]
            if as_of is not None:
                norm_t = _norm_iso(as_of)
                seen = self._con.execute(
                    "SELECT 1 FROM evidence_seen WHERE evidence_id = ? AND as_of = ?",
                    (evidence_id, norm_t),
                ).fetchone()
                if seen:
                    eff_as_of = norm_t
                else:
                    t_dt = dt.date.fromisoformat(norm_t)
                    for check_s in (str(row[2] or "")[:10], str(row[3] or "")[:10]):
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

    def close(self) -> None:
        with self._lock:
            self._con.close()


__all__ = ["EvidenceStore", "serialize_evidence"]
