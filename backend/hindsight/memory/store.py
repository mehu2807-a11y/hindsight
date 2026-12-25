"""SQLite-backed lesson store strictly enforcing source_date <= as_of on retrieval."""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import re
import sqlite3
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from hindsight.core.hashing import sha256_text

_WORD_RE = re.compile(r"[a-z0-9]+")


def _norm_date(value: str | dt.date) -> str:
    if isinstance(value, dt.datetime):
        return value.date().isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    return dt.date.fromisoformat(str(value).strip()[:10]).isoformat()


def _tokens(text: str) -> set[str]:
    return {t for t in _WORD_RE.findall(text.lower()) if len(t) >= 3}


@dataclass(frozen=True)
class Lesson:
    lesson_id: str
    text: str
    source_date: str
    drug_class: str = ""
    tags: list[str] = field(default_factory=list)
    evidence_ids: list[str] = field(default_factory=list)


class LessonStore:
    """Stores short retrospective lessons tagged with source_date = T; never serves future ones."""

    def __init__(self, db_path: str = ":memory:") -> None:
        self.db_path = db_path
        if db_path != ":memory:":
            pathlib.Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(db_path, check_same_thread=False, timeout=30.0)
        self._lock = threading.RLock()
        self._init_tables()

    def _init_tables(self) -> None:
        with self._lock:
            if self.db_path != ":memory:":
                self.con.execute("PRAGMA journal_mode=WAL")
            self.con.execute(
                """
                CREATE TABLE IF NOT EXISTS lessons (
                    lesson_id TEXT PRIMARY KEY,
                    text TEXT NOT NULL,
                    source_date TEXT NOT NULL,
                    drug_class TEXT NOT NULL DEFAULT '',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    evidence_ids_json TEXT NOT NULL DEFAULT '[]'
                )
                """
            )
            self.con.execute(
                "CREATE INDEX IF NOT EXISTS idx_lessons_source_date ON lessons(source_date)"
            )
            self.con.commit()

    def add_lessons(
        self,
        lessons: Sequence[dict[str, Any] | Lesson],
        source_date: str | dt.date,
        max_per_batch: int = 5,
    ) -> list[Lesson]:
        """Persist up to max_per_batch lessons stamped strictly with source_date = T."""
        sd = _norm_date(source_date)
        stored: list[Lesson] = []
        with self._lock:
            for item in lessons[:max_per_batch]:
                if isinstance(item, Lesson):
                    text = item.text.strip()
                    d_cls = item.drug_class.strip()
                    tags = [str(t).strip() for t in item.tags if str(t).strip()]
                    eids = [str(e).strip() for e in item.evidence_ids if str(e).strip()]
                else:
                    text = str(item.get("text") or "").strip()
                    d_cls = str(item.get("drug_class") or "").strip()
                    tags = [str(t).strip() for t in (item.get("tags") or []) if str(t).strip()]
                    eids = [
                        str(e).strip()
                        for e in (item.get("evidence_ids") or [])
                        if str(e).strip()
                    ]
                if not text:
                    continue
                lid = sha256_text(f"{sd}|{d_cls.lower()}|{text}")[:24]
                self.con.execute(
                    "INSERT OR IGNORE INTO lessons "
                    "(lesson_id, text, source_date, drug_class, tags_json, evidence_ids_json) "
                    "VALUES (?,?,?,?,?,?)",
                    (lid, text[:280], sd, d_cls, json.dumps(tags), json.dumps(eids)),
                )
                stored.append(
                    Lesson(
                        lesson_id=lid,
                        text=text[:280],
                        source_date=sd,
                        drug_class=d_cls,
                        tags=tags,
                        evidence_ids=eids,
                    )
                )
            self.con.commit()
        return stored

    def retrieve(
        self,
        as_of: str | dt.date,
        query: str = "",
        drug_class: str = "",
        top_k: int = 3,
    ) -> list[Lesson]:
        """Return up to top_k lessons with source_date <= as_of ranked by lexical relevance."""
        t_str = _norm_date(as_of)
        t_date = dt.date.fromisoformat(t_str)
        q_toks = _tokens(f"{query} {drug_class}")
        cls_low = drug_class.strip().lower()
        with self._lock:
            rows = self.con.execute(
                "SELECT lesson_id, text, source_date, drug_class, tags_json, evidence_ids_json "
                "FROM lessons WHERE source_date <= ? ORDER BY source_date DESC",
                (t_str,),
            ).fetchall()

        scored: list[tuple[tuple[int, str], Lesson]] = []
        for lid, txt, sd, d_cls, tags_j, eids_j in rows:
            try:
                if dt.date.fromisoformat(str(sd)[:10]) > t_date:
                    continue
            except ValueError:
                continue
            tags = list(json.loads(tags_j or "[]"))
            eids = list(json.loads(eids_j or "[]"))
            l_toks = _tokens(f"{txt} {d_cls} {' '.join(tags)}")
            overlap = len(q_toks & l_toks)
            cls_bonus = 2 if (cls_low and d_cls and cls_low in d_cls.lower()) else 0
            scored.append(
                (
                    (overlap + cls_bonus, str(sd)),
                    Lesson(
                        lesson_id=str(lid),
                        text=str(txt),
                        source_date=str(sd),
                        drug_class=str(d_cls),
                        tags=tags,
                        evidence_ids=eids,
                    ),
                )
            )
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [lesson for _, lesson in scored[: max(0, top_k)]]

    def close(self) -> None:
        with self._lock:
            self.con.close()


__all__ = ["Lesson", "LessonStore"]
