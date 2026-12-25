"""Standalone time-lock audit log and receipt builder."""

from __future__ import annotations

import pathlib
import sqlite3
import threading
from typing import Any


class AuditLog:
    """Append-only SQLite audit log recording every gateway read and dropped future row."""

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
            self._con.commit()

    def record(
        self,
        run_id: str,
        step: str,
        tool: str,
        parameters: str,
        as_of: str,
        returned: int,
        dropped: int,
        reason: str = "",
    ) -> None:
        with self._lock:
            self._con.execute(
                "INSERT INTO audit "
                "(run_id, step, tool, parameters, as_of, items_returned, items_dropped, reason) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (run_id, step, tool, parameters, as_of, returned, dropped, reason),
            )
            self._con.commit()

    def entries_for_run(self, run_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._con.execute(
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

    def receipt(self, run_id: str, *, dropped_future_second_line: int = 0) -> dict[str, Any]:
        entries = self.entries_for_run(run_id)
        dropped = sum(int(e.get("items_dropped") or 0) for e in entries)
        returned = sum(int(e.get("items_returned") or 0) for e in entries)
        reasons = [
            str(e.get("reason")) for e in entries if e.get("items_dropped") and e.get("reason")
        ]
        return {
            "run_id": run_id,
            "gateway_calls": len(entries),
            "items_returned": returned,
            "dropped_future": dropped,
            "dropped_future_second_line": int(dropped_future_second_line),
            "reasons": reasons,
        }

    def close(self) -> None:
        with self._lock:
            self._con.close()


__all__ = ["AuditLog"]
