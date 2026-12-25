"""DuckDB-backed as-of views over quarter-partitioned FAERS Parquet files."""

from __future__ import annotations

import pathlib
import re
from typing import Any

import duckdb


class AsOfViews:
    def __init__(self, duckdb_path: str = "data/warehouse.duckdb"):
        if duckdb_path != ":memory:":
            pathlib.Path(duckdb_path).parent.mkdir(parents=True, exist_ok=True)
        self.con = duckdb.connect(duckdb_path)

    @staticmethod
    def _is_valid_parquet(path: pathlib.Path) -> bool:
        try:
            if not path.is_file() or path.stat().st_size < 12:
                return False
            with path.open("rb") as f:
                head = f.read(4)
                f.seek(-4, 2)
                tail = f.read(4)
            return head == b"PAR1" and tail == b"PAR1"
        except OSError:
            return False

    def register_parquet(self, name: str, path: str | list[str]) -> None:
        safe_name = "".join(ch for ch in name if ch.isalnum() or ch == "_")
        if isinstance(path, list):
            quoted = ", ".join(
                "'" + p.replace("\\", "/").replace("'", "''") + "'" for p in path
            )
            src_sql = f"[{quoted}]"
        else:
            safe_path = path.replace("\\", "/").replace("'", "''")
            src_sql = f"'{safe_path}'"
        self.con.execute(
            f"CREATE OR REPLACE VIEW {safe_name} AS "
            f"SELECT * FROM read_parquet({src_sql}, hive_partitioning=true, union_by_name=true)"
        )

    def register_faers_tree(self, parquet_root: pathlib.Path) -> list[str]:
        """Register complete, valid FAERS Parquet views (ignoring in-flight partial writes)."""
        registered: list[str] = []
        for table in ("demo", "drug", "reac", "outc", "rpsr", "indi", "ther", "deleted"):
            tdir = parquet_root / table
            if not tdir.exists():
                continue
            valid = sorted(
                str(p) for p in tdir.rglob("*.parquet") if self._is_valid_parquet(p)
            )
            if valid:
                self.register_parquet(table, valid)
                registered.append(table)
        return registered

    def has_table(self, name: str) -> bool:
        rows = self.con.execute(
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_name = ?",
            [name],
        ).fetchone()
        return bool(rows and rows[0] > 0)

    def as_of_cases_sql(self, T: str, lag_days: int = 0) -> str:
        """SQL selecting deduplicated as-of cases: highest caseversion with fda_dt <= T - lag_days,
        tie-broken by highest primaryid, excluding deleted caseids."""
        deleted_filter = (
            "AND NOT EXISTS (SELECT 1 FROM deleted del WHERE del.caseid = d.caseid)"
            if self.has_table("deleted")
            else ""
        )
        return f"""
        WITH parsed AS (
            SELECT
                d.*,
                COALESCE(
                    TRY_STRPTIME(CAST(d.fda_dt AS VARCHAR), '%Y%m%d')::DATE,
                    TRY_STRPTIME(CAST(d.fda_dt AS VARCHAR), '%Y-%m-%d')::DATE,
                    TRY_STRPTIME(CAST(d.fda_dt AS VARCHAR), '%m/%d/%Y')::DATE
                ) AS parsed_fda_dt
            FROM demo d
            WHERE d.fda_dt IS NOT NULL
              {deleted_filter}
        ),
        eligible AS (
            SELECT *
            FROM parsed
            WHERE parsed_fda_dt IS NOT NULL
              AND parsed_fda_dt <= (DATE '{T}' - INTERVAL {int(lag_days)} DAY)
        ),
        ranked AS (
            SELECT
                *,
                ROW_NUMBER() OVER (
                    PARTITION BY caseid
                    ORDER BY COALESCE(caseversion, 0) DESC, COALESCE(primaryid, 0) DESC
                ) AS rn
            FROM eligible
        )
        SELECT * EXCLUDE (parsed_fda_dt, rn)
        FROM ranked
        WHERE rn = 1
        """

    def query_as_of_cases(self, T: str, lag_days: int = 0) -> list[dict[str, Any]]:
        cur = self.con.execute(self.as_of_cases_sql(T, lag_days=lag_days))
        cols = [desc[0] for desc in cur.description]
        return [dict(zip(cols, row, strict=False)) for row in cur.fetchall()]

    def query_as_of_ther(self, T: str, lag_days: int = 0) -> list[dict[str, Any]]:
        """Return deduplicated THER rows belonging strictly to winning as-of cases at T."""
        if not self.has_table("demo") or not self.has_table("ther"):
            return []
        asof_sql = self.as_of_cases_sql(T, lag_days=lag_days)
        sql = (
            f"WITH valid_cases AS ({asof_sql}) "
            "SELECT t.* FROM ther t JOIN valid_cases d ON t.primaryid = d.primaryid"
        )
        return self._fetchall_dicts(sql)

    def _fetchall_dicts(self, sql: str) -> list[dict[str, Any]]:
        cur = self.con.execute(sql)
        cols = [desc[0] for desc in cur.description]
        return [dict(zip(cols, row, strict=False)) for row in cur.fetchall()]

    def build_as_of_faers_bundle(
        self,
        T: str,
        cohort_aliases: dict[str, set[str]],
        lag_days: int = 0,
    ) -> dict[str, Any]:
        """Slice as-of FAERS cases & compute full-FAERS population marginals in DuckDB."""
        if not self.has_table("demo") or not self.has_table("drug") or not self.has_table("reac"):
            return {
                "demo": [],
                "drug": [],
                "reac": [],
                "outc": [],
                "rpsr": [],
                "indi": [],
                "ther": [],
            }

        asof_sql = self.as_of_cases_sql(T, lag_days=lag_days)
        self.con.execute(f"CREATE OR REPLACE TEMP TABLE _asof_demo AS {asof_sql}")
        n_row = self.con.execute("SELECT COUNT(*) FROM _asof_demo").fetchone()
        n_total = int(n_row[0]) if n_row else 0
        if n_total == 0:
            return {
                "demo": [],
                "drug": [],
                "reac": [],
                "outc": [],
                "rpsr": [],
                "indi": [],
                "precomputed_marginals": {
                    "n_total": 0,
                    "drug_marginals": {},
                    "event_marginals": {},
                },
            }

        # Population event marginals (a + c) across all as-of cases
        ev_rows = self.con.execute(
            "SELECT LOWER(TRIM(r.pt)) AS pt_norm, COUNT(DISTINCT r.primaryid) AS cnt "
            "FROM reac r JOIN _asof_demo d ON r.primaryid = d.primaryid "
            "WHERE r.pt IS NOT NULL AND TRIM(r.pt) <> '' GROUP BY 1"
        ).fetchall()
        event_marginals: dict[str, int] = {str(r[0]): int(r[1]) for r in ev_rows if r[0]}

        drug_cols = {str(r[0]).lower() for r in self.con.execute("DESCRIBE drug").fetchall()}
        has_prod_ai = "prod_ai" in drug_cols
        nm_sql = (
            "UPPER(TRIM(COALESCE(NULLIF(TRIM(dr.prod_ai), ''), dr.drugname)))"
            if has_prod_ai
            else "UPPER(TRIM(dr.drugname))"
        )
        pai_expr = "UPPER(TRIM(COALESCE(dr.prod_ai, '')))" if has_prod_ai else "''"
        pai_match_sql = (
            "REGEXP_MATCHES(UPPER(COALESCE(dr.prod_ai, '')), '{pat}') OR "
            if has_prod_ai
            else ""
        )

        # Raw drug marginals across PS/SS for co-suspect PRRs and cohort alias mapping
        raw_dm_rows = self.con.execute(
            f"SELECT {nm_sql} AS nm, COUNT(DISTINCT dr.primaryid) AS cnt "
            "FROM drug dr JOIN _asof_demo d ON dr.primaryid = d.primaryid "
            "WHERE UPPER(TRIM(dr.role_cod)) IN ('PS', 'SS') "
            f"AND {nm_sql} IS NOT NULL AND {nm_sql} <> '' GROUP BY 1"
        ).fetchall()
        drug_marginals: dict[str, int] = {str(r[0]): int(r[1]) for r in raw_dm_rows if r[0]}

        # Build regex matcher for cohort aliases across prod_ai / drugname
        alias_patterns: list[tuple[str, str]] = []
        for canon, syns in cohort_aliases.items():
            for syn in {canon, *syns}:
                s_up = syn.strip().upper()
                if s_up:
                    alias_patterns.append((s_up, canon.upper()))
        all_terms = sorted({t for t, _ in alias_patterns}, key=len, reverse=True)
        if not all_terms:
            return {
                "demo": [],
                "drug": [],
                "reac": [],
                "outc": [],
                "rpsr": [],
                "indi": [],
                "precomputed_marginals": {
                    "n_total": n_total,
                    "drug_marginals": drug_marginals,
                    "event_marginals": event_marginals,
                },
            }

        pat_str = r"\b(?:" + "|".join(re.escape(t) for t in all_terms) + r")\b"
        pat_sql = pat_str.replace("'", "''")
        self.con.execute(
            "CREATE OR REPLACE TEMP TABLE _cohort_pids AS "
            "SELECT DISTINCT d.primaryid, d.caseid "
            "FROM _asof_demo d JOIN drug dr ON d.primaryid = dr.primaryid "
            "WHERE UPPER(TRIM(dr.role_cod)) IN ('PS', 'SS') AND ("
            + pai_match_sql.format(pat=pat_sql)
            + f"REGEXP_MATCHES(UPPER(COALESCE(dr.drugname, '')), '{pat_sql}')"
            ")"
        )
        # Exact canonical cohort drug marginals from matched pids
        matched_dr = self.con.execute(
            f"SELECT dr.primaryid, {pai_expr} AS pai, "
            "UPPER(TRIM(COALESCE(dr.drugname, ''))) AS dn "
            "FROM drug dr JOIN _cohort_pids p ON dr.primaryid = p.primaryid "
            "WHERE UPPER(TRIM(dr.role_cod)) IN ('PS', 'SS')"
        ).fetchall()
        compiled = [
            (re.compile(rf"\b{re.escape(s)}\b"), c)
            for s, c in sorted(alias_patterns, key=lambda x: len(x[0]), reverse=True)
        ]
        canon_pids: dict[str, set[int]] = {c.upper(): set() for c in cohort_aliases}
        for pid, pai, dn in matched_dr:
            matched_canon: str | None = None
            for cand in (pai, dn):
                if not cand:
                    continue
                for rx, canon in compiled:
                    if rx.search(cand):
                        matched_canon = canon
                        break
                if matched_canon:
                    break
            if matched_canon:
                canon_pids.setdefault(matched_canon, set()).add(int(pid))
        for canon, pids in canon_pids.items():
            if pids:
                drug_marginals[canon] = len(pids)

        demo_rows = self._fetchall_dicts(
            "SELECT d.* FROM _asof_demo d JOIN _cohort_pids p ON d.primaryid = p.primaryid"
        )
        drug_rows = self._fetchall_dicts(
            "SELECT dr.* FROM drug dr JOIN _cohort_pids p ON dr.primaryid = p.primaryid"
        )
        reac_rows = self._fetchall_dicts(
            "SELECT r.* FROM reac r JOIN _cohort_pids p ON r.primaryid = p.primaryid"
        )
        outc_rows = (
            self._fetchall_dicts(
                "SELECT o.* FROM outc o JOIN _cohort_pids p ON o.primaryid = p.primaryid"
            )
            if self.has_table("outc")
            else []
        )
        rpsr_rows = (
            self._fetchall_dicts(
                "SELECT s.* FROM rpsr s JOIN _cohort_pids p ON s.primaryid = p.primaryid"
            )
            if self.has_table("rpsr")
            else []
        )
        indi_rows = (
            self._fetchall_dicts(
                "SELECT i.* FROM indi i JOIN _cohort_pids p ON i.primaryid = p.primaryid"
            )
            if self.has_table("indi")
            else []
        )
        ther_rows = (
            self._fetchall_dicts(
                "SELECT t.* FROM ther t JOIN _cohort_pids p ON t.primaryid = p.primaryid"
            )
            if self.has_table("ther")
            else []
        )
        return {
            "demo": demo_rows,
            "drug": drug_rows,
            "reac": reac_rows,
            "outc": outc_rows,
            "rpsr": rpsr_rows,
            "indi": indi_rows,
            "ther": ther_rows,
            "precomputed_marginals": {
                "n_total": n_total,
                "drug_marginals": drug_marginals,
                "event_marginals": event_marginals,
            },
        }

    def close(self) -> None:
        self.con.close()


__all__ = ["AsOfViews"]
