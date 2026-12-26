"""Content-addressed LLM response cache.

Keyed by SHA-256 of (model_id, parameters, fully rendered prompt).
Supports both SQLAlchemy database storage (Postgres/SQLite ``llm_cache`` table)
and JSONL / directory storage for zero-key replay mode.
"""

from __future__ import annotations

import json
import os
import pathlib
import threading
import time
from typing import Any

import sqlalchemy as sa
from sqlalchemy import text


class ResponseCache:
    def __init__(
        self,
        dir: str | pathlib.Path = "data/llm_cache",
        engine: sa.Engine | None = None,
    ):
        self.dir = pathlib.Path(dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.engine = engine
        self._lock = threading.Lock()
        if self.engine is not None:
            self._init_db()

    def _init_db(self) -> None:
        assert self.engine is not None
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    CREATE TABLE IF NOT EXISTS llm_cache (
                        cache_key TEXT PRIMARY KEY,
                        model_id TEXT,
                        payload TEXT,
                        created_at REAL
                    )
                    """
                )
            )

    def _path(self, key: str) -> pathlib.Path:
        return self.dir / f"{key}.json"

    def get(self, key: str) -> dict[str, Any] | None:
        if self.engine is not None:
            with self.engine.begin() as conn:
                row = conn.execute(
                    text("SELECT payload FROM llm_cache WHERE cache_key = :k"),
                    {"k": key},
                ).fetchone()
            if row and row[0]:
                data = json.loads(str(row[0]))
                if isinstance(data, dict):
                    return data
        p = self._path(key)
        if not p.exists():
            return None
        loaded = json.loads(p.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else None

    def set(self, key: str, value: dict[str, Any], model_id: str = "") -> None:
        serialized = json.dumps(value, sort_keys=True)
        target = self._path(key)
        tmp = target.with_name(f".{key}.{os.getpid()}.{threading.get_ident()}.tmp")
        with self._lock:
            tmp.write_text(serialized, encoding="utf-8")
            os.replace(tmp, target)
            if self.engine is not None:
                with self.engine.begin() as conn:
                    conn.execute(
                        text(
                            """
                            INSERT INTO llm_cache (cache_key, model_id, payload, created_at)
                            VALUES (:k, :m, :p, :ts)
                            ON CONFLICT (cache_key) DO UPDATE SET payload = :p
                            """
                        ),
                        {"k": key, "m": model_id, "p": serialized, "ts": time.time()},
                    )

    def export_jsonl(self, path: str | pathlib.Path) -> int:
        out = pathlib.Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        count = 0
        with out.open("w", encoding="utf-8") as f:
            for p in sorted(self.dir.glob("*.json")):
                payload = json.loads(p.read_text(encoding="utf-8"))
                record = {"cache_key": p.stem, "value": payload}
                f.write(json.dumps(record, sort_keys=True) + "\n")
                count += 1
        return count

    def import_jsonl(self, path: str | pathlib.Path) -> int:
        inp = pathlib.Path(path)
        if not inp.exists():
            return 0
        count = 0
        with inp.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                if "cache_key" in rec and "value" in rec:
                    self.set(str(rec["cache_key"]), rec["value"])
                    count += 1
        return count


__all__ = ["ResponseCache"]
