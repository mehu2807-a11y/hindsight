"""SQL-enforced AsOfView over DuckDB: future rows never enter Python memory."""

from __future__ import annotations

import datetime as dt
import json
import pathlib
from collections.abc import Iterable
from typing import Any

import duckdb
import pyarrow as pa


def _norm_iso(as_of: str | dt.date) -> str:
    if isinstance(as_of, dt.datetime):
        return as_of.date().isoformat()
    if isinstance(as_of, dt.date):
        return as_of.isoformat()
    return dt.date.fromisoformat(str(as_of).strip()[:10]).isoformat()


def _parse_date_sql(expr: str) -> str:
    return (
        f"COALESCE("
        f"TRY_STRPTIME(SUBSTR(CAST({expr} AS VARCHAR), 1, 10), '%Y-%m-%d')::DATE, "
        f"TRY_STRPTIME(SUBSTR(CAST({expr} AS VARCHAR), 1, 8), '%Y%m%d')::DATE, "
        f"TRY_STRPTIME(SUBSTR(CAST({expr} AS VARCHAR), 1, 10), '%m/%d/%Y')::DATE"
        f")"
    )


class AsOfView:
    """Read-only DuckDB view locked to a fixed as_of date T and lag_days at creation."""

    def __init__(
        self,
        con: duckdb.DuckDBPyConnection,
        as_of: str | dt.date,
        lag_days: int = 90,
    ) -> None:
        self._con = con
        self._as_of = _norm_iso(as_of)
        self._lag_days = int(lag_days)
        self._cutoff_date = dt.date.fromisoformat(self._as_of) - dt.timedelta(days=self._lag_days)
        self.dropped_future_second_line: int = 0
        self._materialize_as_of_cases()

    @property
    def as_of(self) -> str:
        return self._as_of

    @property
    def lag_days(self) -> int:
        return self._lag_days

    @property
    def cutoff_date(self) -> str:
        return self._cutoff_date.isoformat()

    @classmethod
    def open(
        cls,
        store: str | pathlib.Path | duckdb.DuckDBPyConnection,
        *,
        as_of: str | dt.date,
        lag_days: int = 90,
    ) -> AsOfView:
        """Open an AsOfView against a DuckDB file, Parquet directory, or existing connection."""
        if isinstance(store, duckdb.DuckDBPyConnection):
            return cls(store, as_of=as_of, lag_days=lag_days)
        path = pathlib.Path(store)
        if path.is_dir():
            con = duckdb.connect(":memory:")
            for table in (
                "demo",
                "drug",
                "reac",
                "outc",
                "rpsr",
                "indi",
                "ther",
                "deleted",
                "labels",
                "pubmed",
            ):
                tdir = path / table
                if not tdir.exists():
                    continue
                files = sorted(str(p).replace("\\", "/") for p in tdir.rglob("*.parquet"))
                if files:
                    quoted = ", ".join("'" + f.replace("'", "''") + "'" for f in files)
                    con.execute(
                        f"CREATE OR REPLACE VIEW {table} AS "
                        f"SELECT * FROM read_parquet([{quoted}], "
                        "hive_partitioning=true, union_by_name=true)"
                    )
            return cls(con, as_of=as_of, lag_days=lag_days)
        con = duckdb.connect(str(path), read_only=True)
        return cls(con, as_of=as_of, lag_days=lag_days)

    @classmethod
    def from_records(
        cls,
        *,
        as_of: str | dt.date,
        lag_days: int = 90,
        demo: list[dict[str, Any]] | None = None,
        drug: list[dict[str, Any]] | None = None,
        reac: list[dict[str, Any]] | None = None,
        outc: list[dict[str, Any]] | None = None,
        indi: list[dict[str, Any]] | None = None,
        rpsr: list[dict[str, Any]] | None = None,
        ther: list[dict[str, Any]] | None = None,
        deleted: list[dict[str, Any]] | None = None,
        labels: list[dict[str, Any]] | None = None,
        pubmed: list[dict[str, Any]] | None = None,
        duckdb_path: str = ":memory:",
    ) -> AsOfView:
        """Load records into DuckDB and immediately lock an AsOfView to T - lag_days."""
        con = duckdb.connect(duckdb_path)
        table_map = {
            "demo": demo,
            "drug": drug,
            "reac": reac,
            "outc": outc,
            "indi": indi,
            "rpsr": rpsr,
            "ther": ther,
            "deleted": deleted,
            "labels": labels,
            "pubmed": pubmed,
        }
        for name, rows in table_map.items():
            if not rows:
                continue
            arrow_tbl = pa.Table.from_pylist(rows)
            con.register(f"_tmp_{name}", arrow_tbl)
            con.execute(f"CREATE OR REPLACE TABLE {name} AS SELECT * FROM _tmp_{name}")
            con.unregister(f"_tmp_{name}")
        return cls(con, as_of=as_of, lag_days=lag_days)

    def _has_table(self, name: str) -> bool:
        row = self._con.execute(
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_name = ?",
            [name],
        ).fetchone()
        return bool(row and int(row[0]) > 0)

    def _materialize_as_of_cases(self) -> None:
        if not self._has_table("demo"):
            self._con.execute("CREATE OR REPLACE TEMP TABLE _asof_cases (primaryid BIGINT)")
            return
        cols = {str(r[0]).lower() for r in self._con.execute("DESCRIBE demo").fetchall()}
        ver_expr = "COALESCE(d.caseversion, 0)" if "caseversion" in cols else "0"
        del_clause = (
            "AND NOT EXISTS (SELECT 1 FROM deleted del WHERE del.caseid = d.caseid)"
            if self._has_table("deleted") and "caseid" in cols
            else ""
        )
        fda_expr = _parse_date_sql("d.fda_dt")
        if "caseid" in cols:
            sql = f"""
            CREATE OR REPLACE TEMP TABLE _asof_cases AS
            WITH parsed AS (
                SELECT d.*, {fda_expr} AS _parsed_fda_dt
                FROM demo d
                WHERE d.fda_dt IS NOT NULL {del_clause}
            ),
            eligible AS (
                SELECT * FROM parsed
                WHERE _parsed_fda_dt IS NOT NULL
                  AND _parsed_fda_dt <= DATE '{self._cutoff_date.isoformat()}'
            ),
            ranked AS (
                SELECT *, ROW_NUMBER() OVER (
                    PARTITION BY caseid
                    ORDER BY {ver_expr.replace('d.', '')} DESC, COALESCE(primaryid, 0) DESC
                ) AS _rn
                FROM eligible
            )
            SELECT * EXCLUDE (_parsed_fda_dt, _rn) FROM ranked WHERE _rn = 1
            """
        else:
            sql = f"""
            CREATE OR REPLACE TEMP TABLE _asof_cases AS
            SELECT * FROM (
                SELECT d.*, {fda_expr} AS _parsed_fda_dt
                FROM demo d WHERE d.fda_dt IS NOT NULL
            ) sub
            WHERE _parsed_fda_dt IS NOT NULL
              AND _parsed_fda_dt <= DATE '{self._cutoff_date.isoformat()}'
            """
        self._con.execute(sql)

    def _verify_second_line(
        self,
        rows: list[dict[str, Any]],
        date_fields: tuple[str, ...],
        cutoff: dt.date,
    ) -> list[dict[str, Any]]:
        """Second-line defense: if SQL ever let a future date through, drop and count it."""
        kept: list[dict[str, Any]] = []
        for row in rows:
            leaked = False
            for fld in date_fields:
                val = row.get(fld)
                if not val:
                    continue
                try:
                    raw = str(val).strip()
                    d = (
                        dt.date.fromisoformat(raw[:10])
                        if len(raw) >= 10 and raw[4] == "-"
                        else dt.datetime.strptime(raw[:8], "%Y%m%d").date()
                    )
                except ValueError:
                    leaked = True
                    break
                if d > cutoff:
                    leaked = True
                    break
            if leaked:
                self.dropped_future_second_line += 1
            else:
                kept.append(row)
        return kept

    def _query_dicts(self, sql: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
        cur = self._con.execute(sql, params or [])
        cols = [str(d[0]) for d in cur.description]
        return [dict(zip(cols, row, strict=False)) for row in cur.fetchall()]

    def cases(self) -> list[dict[str, Any]]:
        if not self._has_table("demo"):
            return []
        rows = self._query_dicts("SELECT * FROM _asof_cases ORDER BY primaryid ASC")
        return self._verify_second_line(rows, ("fda_dt",), self._cutoff_date)

    def _joined_table(
        self, table: str, primaryids: Iterable[int] | None = None
    ) -> list[dict[str, Any]]:
        if not self._has_table(table) or not self._has_table("demo"):
            return []
        if primaryids is None:
            sql = (
                f"SELECT t.* FROM {table} t "
                "JOIN _asof_cases c ON t.primaryid = c.primaryid "
                "ORDER BY ALL"
            )
            return self._query_dicts(sql)
        pids = sorted({int(p) for p in primaryids})
        if not pids:
            return []
        placeholders = ", ".join("?" for _ in pids)
        sql = (
            f"SELECT t.* FROM {table} t "
            "JOIN _asof_cases c ON t.primaryid = c.primaryid "
            f"WHERE t.primaryid IN ({placeholders}) "
            "ORDER BY ALL"
        )
        return self._query_dicts(sql, pids)

    def drug(self, primaryids: Iterable[int] | None = None) -> list[dict[str, Any]]:
        return self._joined_table("drug", primaryids)

    def reactions(self, primaryids: Iterable[int] | None = None) -> list[dict[str, Any]]:
        return self._joined_table("reac", primaryids)

    def outcomes(self, primaryids: Iterable[int] | None = None) -> list[dict[str, Any]]:
        return self._joined_table("outc", primaryids)

    def indications(self, primaryids: Iterable[int] | None = None) -> list[dict[str, Any]]:
        return self._joined_table("indi", primaryids)

    def sources(self, primaryids: Iterable[int] | None = None) -> list[dict[str, Any]]:
        return self._joined_table("rpsr", primaryids)

    def ther(self, primaryids: Iterable[int] | None = None) -> list[dict[str, Any]]:
        return self._joined_table("ther", primaryids)

    def label(self, drug: str) -> dict[str, Any] | None:
        if not self._has_table("labels"):
            return None
        cols = {str(r[0]).lower() for r in self._con.execute("DESCRIBE labels").fetchall()}
        date_col = "effective_date" if "effective_date" in cols else "source_date"
        parsed = _parse_date_sql(f"l.{date_col}")
        rows = self._query_dicts(
            f"""
            SELECT l.* FROM labels l
            WHERE UPPER(TRIM(l.drug)) = UPPER(TRIM(?))
              AND {parsed} IS NOT NULL
              AND {parsed} <= DATE '{self._as_of}'
            ORDER BY {parsed} DESC
            LIMIT 1
            """,
            [drug],
        )
        verified = self._verify_second_line(
            rows, (date_col,), dt.date.fromisoformat(self._as_of)
        )
        if not verified:
            return None
        rec = dict(verified[0])
        if isinstance(rec.get("sections"), str):
            try:
                rec["sections"] = json.loads(rec["sections"])
            except json.JSONDecodeError:
                pass
        rec.setdefault("source_date", str(rec.get(date_col) or "")[:10])
        return rec

    def pubmed(self, drug: str, event: str | None = None) -> list[dict[str, Any]]:
        if not self._has_table("pubmed"):
            return []
        cols = {str(r[0]).lower() for r in self._con.execute("DESCRIBE pubmed").fetchall()}
        date_col = "edat" if "edat" in cols else "source_date"
        parsed = _parse_date_sql(f"p.{date_col}")
        where = [
            f"{parsed} IS NOT NULL",
            f"{parsed} <= DATE '{self._as_of}'",
        ]
        params: list[Any] = []
        if "drug" in cols:
            where.append("UPPER(TRIM(p.drug)) = UPPER(TRIM(?))")
            params.append(drug)
        if event and "event" in cols:
            where.append("LOWER(TRIM(p.event)) = LOWER(TRIM(?))")
            params.append(event)
        rows = self._query_dicts(
            f"SELECT p.* FROM pubmed p WHERE {' AND '.join(where)} ORDER BY {parsed} DESC",
            params,
        )
        return self._verify_second_line(
            rows,
            ("edat", "source_date", "label_date"),
            dt.date.fromisoformat(self._as_of),
        )

    def close(self) -> None:
        self._con.close()


__all__ = ["AsOfView"]
