"""Optional UMLS Metathesaurus / MedDRA / RxNorm / MED-RT / PVLens loader.

Activated when UMLS_DATA_DIR points to an extracted UMLS Metathesaurus release
(e.g. 2026AB/META containing MRCONSO.RRF, MRREL.RRF, MRSTY.RRF, MRSAB.RRF) or PVLens
CSV exports. Large UMLS releases (>20 MB MRCONSO.RRF) are compiled once into a compact
indexed SQLite database (umls_pv.sqlite) so API health checks and lookups run in <1 ms.
Main execution path also works without UMLS via FAERS PT strings + RxNorm REST API.
"""

from __future__ import annotations

import csv
import functools
import pathlib
import sqlite3
import threading
from dataclasses import dataclass, field
from typing import Any

TARGET_SABS = frozenset({"RXNORM", "MTHSPL", "MDR", "ATC", "MED-RT"})

TARGET_RELAS = frozenset(
    {
        "tradename_of",
        "has_tradename",
        "form_of",
        "has_form",
        "has_ingredient",
        "ingredient_of",
        "mechanism_of_action_of",
        "has_mechanism_of_action",
        "physiologic_effect_of",
        "has_physiologic_effect",
        "therapeutic_class_of",
        "has_therapeutic_class",
        "structural_class_of",
        "has_structural_class",
        "member_of",
        "has_member",
    }
)

_LARGE_MRCONSO_BYTES = 20 * 1024 * 1024


def _resolve_meta_root(
    path: str | pathlib.Path | None,
) -> tuple[pathlib.Path | None, pathlib.Path | None]:
    if not path:
        return None, None
    root = pathlib.Path(path)
    if not root.exists():
        return root, None
    for candidate in (root, root / "META"):
        if (candidate / "umls_pv.sqlite").exists() or (candidate / "MRCONSO.RRF").exists():
            return candidate, candidate / "MRCONSO.RRF"
    return root, None


def build_sqlite_index(
    meta_dir: str | pathlib.Path,
    db_path: str | pathlib.Path | None = None,
    overwrite: bool = False,
) -> pathlib.Path:
    """Compile full UMLS RRF tables into a fast, indexed pharmacovigilance SQLite DB."""
    resolved, mrconso = _resolve_meta_root(meta_dir)
    if resolved is None or mrconso is None or not mrconso.exists():
        raise FileNotFoundError(f"MRCONSO.RRF not found under {meta_dir}")

    out_db = pathlib.Path(db_path) if db_path else (resolved / "umls_pv.sqlite")
    if out_db.exists() and not overwrite and out_db.stat().st_size > 0:
        return out_db

    out_db.parent.mkdir(parents=True, exist_ok=True)
    tmp_db = out_db.with_suffix(".sqlite.part")
    if tmp_db.exists():
        tmp_db.unlink()

    con = sqlite3.connect(str(tmp_db))
    try:
        con.execute("PRAGMA journal_mode=OFF")
        con.execute("PRAGMA synchronous=OFF")
        con.execute("PRAGMA temp_store=MEMORY")
        con.execute(
            "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)"
        )
        con.execute(
            "CREATE TABLE concepts ("
            "cui TEXT, sab TEXT, tty TEXT, code TEXT, term TEXT, norm_term TEXT, is_pref INTEGER)"
        )
        con.execute(
            "CREATE TABLE cui_pref (cui TEXT PRIMARY KEY, pref_name TEXT)"
        )
        con.execute(
            "CREATE TABLE relations (cui1 TEXT, rel TEXT, rela TEXT, cui2 TEXT, sab TEXT)"
        )
        con.execute(
            "CREATE TABLE semantic_types (cui TEXT, tui TEXT, sty TEXT)"
        )

        # Read MRSAB versions for provenance metadata
        sab_versions: dict[str, str] = {}
        mrsab = resolved / "MRSAB.RRF"
        if mrsab.exists():
            with mrsab.open("r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    parts = line.split("|")
                    if len(parts) > 6 and parts[3] in TARGET_SABS:
                        sab_versions[parts[3]] = parts[6] or parts[4]

        target_cuis: set[str] = set()
        pref_by_cui: dict[str, tuple[int, str]] = {}
        batch: list[tuple[str, str, str, str, str, str, int]] = []

        # Pass 1: MRCONSO.RRF for pharmacovigilance vocabularies
        with mrconso.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                parts = line.split("|")
                if len(parts) < 17 or parts[1] != "ENG":
                    continue
                sab = parts[11]
                if sab not in TARGET_SABS:
                    continue
                cui = parts[0]
                ts = parts[2]
                stt = parts[4]
                ispref = parts[6]
                tty = parts[12]
                code = parts[13]
                term = parts[14].strip()
                suppress = parts[16]
                if not term:
                    continue
                norm = term.lower()
                pref_flag = 1 if (ts == "P" and stt == "PF" and ispref == "Y") else 0
                score = (
                    (4 if pref_flag else 0)
                    + (2 if suppress == "N" else 0)
                    + (2 if (sab == "RXNORM" and tty in ("IN", "PIN")) else 0)
                    + (2 if (sab == "MDR" and tty == "PT") else 0)
                )
                target_cuis.add(cui)
                prev = pref_by_cui.get(cui)
                if prev is None or score > prev[0]:
                    pref_by_cui[cui] = (score, term)
                batch.append((cui, sab, tty, code, term, norm, pref_flag))
                if len(batch) >= 50_000:
                    con.executemany(
                        "INSERT INTO concepts VALUES (?,?,?,?,?,?,?)", batch
                    )
                    batch.clear()
        if batch:
            con.executemany("INSERT INTO concepts VALUES (?,?,?,?,?,?,?)", batch)
            batch.clear()

        # Pass 2: MRREL.RRF for target drug & MedDRA relationships
        extra_cuis: set[str] = set()
        rel_batch: list[tuple[str, str, str, str, str]] = []
        mrrel = resolved / "MRREL.RRF"
        if mrrel.exists():
            with mrrel.open("r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    parts = line.split("|")
                    if len(parts) < 12:
                        continue
                    sab = parts[10]
                    rela = parts[7]
                    if sab not in TARGET_SABS or rela not in TARGET_RELAS:
                        continue
                    c1, c2 = parts[0], parts[4]
                    if c1 not in target_cuis and c2 not in target_cuis:
                        continue
                    if c1 not in target_cuis:
                        extra_cuis.add(c1)
                    if c2 not in target_cuis:
                        extra_cuis.add(c2)
                    rel_batch.append((c1, parts[3], rela, c2, sab))
                    if len(rel_batch) >= 50_000:
                        con.executemany(
                            "INSERT INTO relations VALUES (?,?,?,?,?)", rel_batch
                        )
                        rel_batch.clear()
        if rel_batch:
            con.executemany("INSERT INTO relations VALUES (?,?,?,?,?)", rel_batch)
            rel_batch.clear()

        # Pass 3: Resolve English preferred names for MRREL endpoint CUIs outside TARGET_SABS
        if extra_cuis:
            with mrconso.open("r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    parts = line.split("|")
                    if len(parts) < 17 or parts[1] != "ENG":
                        continue
                    cui = parts[0]
                    if cui not in extra_cuis:
                        continue
                    term = parts[14].strip()
                    if not term:
                        continue
                    score = (4 if (parts[2] == "P" and parts[6] == "Y") else 0) + (
                        2 if parts[16] == "N" else 0
                    )
                    prev = pref_by_cui.get(cui)
                    if prev is None or score > prev[0]:
                        pref_by_cui[cui] = (score, term)

        con.executemany(
            "INSERT INTO cui_pref VALUES (?,?)",
            [(cui, val[1]) for cui, val in pref_by_cui.items()],
        )

        # Pass 4: MRSTY.RRF semantic types
        all_cuis = set(pref_by_cui.keys())
        sty_batch: list[tuple[str, str, str]] = []
        mrsty = resolved / "MRSTY.RRF"
        if mrsty.exists():
            with mrsty.open("r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    parts = line.split("|")
                    if len(parts) < 4 or parts[0] not in all_cuis:
                        continue
                    sty_batch.append((parts[0], parts[1], parts[3].strip()))
                    if len(sty_batch) >= 50_000:
                        con.executemany(
                            "INSERT INTO semantic_types VALUES (?,?,?)", sty_batch
                        )
                        sty_batch.clear()
        if sty_batch:
            con.executemany("INSERT INTO semantic_types VALUES (?,?,?)", sty_batch)
            sty_batch.clear()

        # Metadata & release provenance
        release_txt = ""
        rel_file = resolved / "release.dat"
        if rel_file.exists():
            release_txt = rel_file.read_text(encoding="utf-8", errors="replace")
        con.executemany(
            "INSERT INTO meta VALUES (?,?)",
            [
                ("source_path", str(resolved)),
                ("sab_versions", "|".join(f"{k}={v}" for k, v in sorted(sab_versions.items()))),
                ("release_info", release_txt[:500]),
                ("concept_cui_count", str(len(target_cuis))),
            ],
        )

        con.execute("CREATE INDEX idx_concepts_norm_sab ON concepts(norm_term, sab)")
        con.execute("CREATE INDEX idx_concepts_cui_sab ON concepts(cui, sab)")
        con.execute("CREATE INDEX idx_concepts_code ON concepts(code)")
        con.execute("CREATE INDEX idx_rel_cui1 ON relations(cui1, sab)")
        con.execute("CREATE INDEX idx_rel_cui2 ON relations(cui2, sab)")
        con.execute("CREATE INDEX idx_sty_cui ON semantic_types(cui)")
        con.commit()
    finally:
        con.close()

    if out_db.exists():
        out_db.unlink()
    tmp_db.replace(out_db)
    return out_db


@dataclass
class UmlsIndex:
    """Subset index over UMLS RRF / compiled SQLite tables for drugs and MedDRA events."""

    available: bool = False
    rxnorm_cui_by_name: dict[str, str] = field(default_factory=dict)
    pt_synonyms_by_cui: dict[str, set[str]] = field(default_factory=dict)
    atc_by_cui: dict[str, set[str]] = field(default_factory=dict)
    source_path: str = ""
    _db_path: pathlib.Path | None = None
    _cuis_by_mdr_term: dict[str, set[str]] = field(default_factory=dict)
    _mdr_pt_by_cui: dict[str, str] = field(default_factory=dict)
    _cuis_by_rx_term: dict[str, set[str]] = field(default_factory=dict)
    _rx_terms_by_cui: dict[str, set[str]] = field(default_factory=dict)
    _con: sqlite3.Connection | None = None
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False, compare=False)

    @classmethod
    def from_dir(cls, path: str | pathlib.Path | None, auto_build: bool = True) -> UmlsIndex:
        resolved, mrconso = _resolve_meta_root(path)
        if resolved is None:
            return cls(available=False)
        if mrconso is None and not (resolved / "umls_pv.sqlite").exists():
            return cls(available=False, source_path=str(resolved))

        sqlite_db = resolved / "umls_pv.sqlite"
        if sqlite_db.exists() and sqlite_db.stat().st_size > 0:
            return cls(available=True, source_path=str(resolved), _db_path=sqlite_db)

        if (
            mrconso is not None
            and mrconso.exists()
            and mrconso.stat().st_size > _LARGE_MRCONSO_BYTES
        ):
            if auto_build:
                built = build_sqlite_index(resolved, sqlite_db)
                return cls(available=True, source_path=str(resolved), _db_path=built)
            return cls(available=True, source_path=str(resolved))

        idx = cls(available=bool(mrconso and mrconso.exists()), source_path=str(resolved))
        if not idx.available or mrconso is None:
            return idx

        target_sabs = {"RXNORM", "MTHSPL", "MDR", "ATC", "SNOMEDCT_US", "MED-RT"}
        with mrconso.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                parts = line.rstrip("\n").split("|")
                if len(parts) < 15:
                    continue
                cui, lat, sab, tty, code, string = (
                    parts[0],
                    parts[1],
                    parts[11],
                    parts[12],
                    parts[13],
                    parts[14],
                )
                if lat != "ENG" or sab not in target_sabs:
                    continue
                norm = string.strip().lower()
                if not norm:
                    continue
                if sab == "RXNORM" and tty in ("IN", "PIN", "BN", "MIN", "SY", "TMSY"):
                    if tty in ("IN", "PIN", "BN"):
                        idx.rxnorm_cui_by_name.setdefault(norm, code)
                    idx._cuis_by_rx_term.setdefault(norm, set()).add(cui)
                    idx._rx_terms_by_cui.setdefault(cui, set()).add(norm)
                elif sab == "MDR" and tty in ("PT", "LLT"):
                    idx.pt_synonyms_by_cui.setdefault(cui, set()).add(norm)
                    idx._cuis_by_mdr_term.setdefault(norm, set()).add(cui)
                    if tty == "PT":
                        idx._mdr_pt_by_cui.setdefault(cui, norm)
                elif sab == "ATC":
                    idx.atc_by_cui.setdefault(cui, set()).add(code)
        return idx

    def _conn(self) -> sqlite3.Connection | None:
        if self._db_path is None:
            return None
        with self._lock:
            if self._con is None:
                self._con = sqlite3.connect(
                    str(self._db_path), check_same_thread=False, timeout=30.0
                )
                self._con.execute("PRAGMA busy_timeout=5000")
            return self._con

    def rxnorm_cui(self, drug_name: str) -> str | None:
        raw_norm = drug_name.strip().lower()
        if not raw_norm:
            return None
        candidates = [raw_norm]
        if ";" in raw_norm:
            candidates.extend(p.strip() for p in raw_norm.split(";") if p.strip())
        for norm in candidates:
            if norm in self.rxnorm_cui_by_name:
                return self.rxnorm_cui_by_name[norm]
        con = self._conn()
        if con is None:
            return None
        with self._lock:
            for norm in candidates:
                row = con.execute(
                    "SELECT code FROM concepts "
                    "WHERE norm_term = ? AND sab = 'RXNORM' "
                    "AND tty IN ('IN', 'PIN', 'MIN', 'BN') "
                    "ORDER BY CASE tty WHEN 'IN' THEN 1 WHEN 'PIN' THEN 2 "
                    "WHEN 'MIN' THEN 3 ELSE 4 END LIMIT 1",
                    (norm,),
                ).fetchone()
                if row:
                    return str(row[0])
                row2 = con.execute(
                    "SELECT code FROM concepts WHERE norm_term = ? AND sab = 'RXNORM' LIMIT 1",
                    (norm,),
                ).fetchone()
                if row2:
                    return str(row2[0])
        return None

    def drug_synonyms(self, drug_name: str, limit: int = 20) -> list[str]:
        norm = drug_name.strip().lower()
        if not norm:
            return []
        con = self._conn()
        if con is None:
            out: set[str] = set()
            for cui in self._cuis_by_rx_term.get(norm, set()):
                out.update(self._rx_terms_by_cui.get(cui, set()))
            out.discard(norm)
            return sorted(out)[:limit]

        with self._lock:
            cuis = [
                r[0]
                for r in con.execute(
                    "SELECT DISTINCT cui FROM concepts WHERE norm_term = ? AND sab = 'RXNORM'",
                    (norm,),
                ).fetchall()
            ]
            if not cuis:
                return []
            placeholders = ",".join("?" * len(cuis))
            # Include direct CUI RxNorm aliases + tradename_of / form_of / has_ingredient CUIs
            related_cuis: set[str] = set(cuis)
            rel_rows = con.execute(
                f"SELECT cui1, cui2 FROM relations "
                f"WHERE (cui1 IN ({placeholders}) OR cui2 IN ({placeholders})) "
                f"AND sab = 'RXNORM' AND rela IN "
                f"('tradename_of','has_tradename','form_of','has_form','has_ingredient','ingredient_of')",
                (*cuis, *cuis),
            ).fetchall()
            for c1, c2 in rel_rows:
                related_cuis.add(str(c1))
                related_cuis.add(str(c2))
            rc_list = sorted(related_cuis)[:40]
            ph2 = ",".join("?" * len(rc_list))
            rows = con.execute(
                f"SELECT DISTINCT norm_term FROM concepts "
                f"WHERE cui IN ({ph2}) AND sab = 'RXNORM' "
                f"AND tty IN ('IN', 'PIN', 'MIN', 'BN', 'SY', 'TMSY')",
                rc_list,
            ).fetchall()
            found = {str(r[0]) for r in rows if r[0] and str(r[0]) != norm}
            return sorted(found, key=len)[:limit]

    def pt_synonyms(self, term: str, limit: int = 25) -> list[str]:
        norm = term.strip().lower()
        if not norm:
            return []
        con = self._conn()
        if con is None:
            out: set[str] = set()
            for cui in self._cuis_by_mdr_term.get(norm, set()):
                out.update(self.pt_synonyms_by_cui.get(cui, set()))
            out.discard(norm)
            return sorted(out)[:limit]

        with self._lock:
            cuis = [
                r[0]
                for r in con.execute(
                    "SELECT DISTINCT cui FROM concepts "
                    "WHERE norm_term = ? AND sab = 'MDR' "
                    "AND tty IN ('PT', 'LLT', 'MTH_PT', 'MTH_LLT')",
                    (norm,),
                ).fetchall()
            ]
            if not cuis:
                return []
            ph = ",".join("?" * len(cuis))
            rows = con.execute(
                f"SELECT DISTINCT norm_term FROM concepts "
                f"WHERE cui IN ({ph}) AND sab = 'MDR' "
                f"AND tty IN ('PT', 'LLT', 'MTH_PT', 'MTH_LLT')",
                cuis,
            ).fetchall()
            syns = {str(r[0]) for r in rows if r[0] and str(r[0]) != norm}
            return sorted(syns, key=len)[:limit]

    def smq_groups(self, term: str, limit: int = 10) -> list[str]:
        """Return MedDRA Standardised MedDRA Queries (SMQs) containing this term."""
        norm = term.strip().lower()
        con = self._conn()
        if not norm or con is None:
            return []
        with self._lock:
            cuis = [
                r[0]
                for r in con.execute(
                    "SELECT DISTINCT cui FROM concepts WHERE norm_term = ? AND sab = 'MDR'",
                    (norm,),
                ).fetchall()
            ]
            if not cuis:
                return []
            ph = ",".join("?" * len(cuis))
            rows = con.execute(
                f"SELECT DISTINCT COALESCE(cp.pref_name, r.cui2) FROM relations r "
                f"LEFT JOIN cui_pref cp ON r.cui2 = cp.cui "
                f"WHERE r.cui1 IN ({ph}) AND r.sab = 'MDR' "
                f"AND r.rela IN ('has_member', 'member_of') "
                f"AND COALESCE(cp.pref_name, '') LIKE '%(SMQ)%'",
                cuis,
            ).fetchall()
            return [str(r[0]) for r in rows if r and r[0]][:limit]

    def canonical_pt(self, term: str) -> str:
        norm = term.strip().lower()
        if not norm:
            return ""
        con = self._conn()
        if con is None:
            for cui in self._cuis_by_mdr_term.get(norm, set()):
                if cui in self._mdr_pt_by_cui:
                    return self._mdr_pt_by_cui[cui]
            return norm
        with self._lock:
            row = con.execute(
                "SELECT DISTINCT c2.norm_term FROM concepts c1 "
                "JOIN concepts c2 ON c1.cui = c2.cui "
                "WHERE c1.norm_term = ? AND c1.sab = 'MDR' "
                "AND c2.sab = 'MDR' AND c2.tty = 'PT' LIMIT 1",
                (norm,),
            ).fetchone()
            return str(row[0]) if row else norm

    def drug_mechanisms(self, drug_name: str, limit: int = 10) -> list[str]:
        norm = drug_name.strip().lower()
        con = self._conn()
        if not norm or con is None:
            return []
        with self._lock:
            cuis = [
                r[0]
                for r in con.execute(
                    "SELECT DISTINCT cui FROM concepts WHERE norm_term = ? "
                    "AND sab IN ('RXNORM', 'MED-RT', 'MTHSPL')",
                    (norm,),
                ).fetchall()
            ]
            if not cuis:
                return []
            ph = ",".join("?" * len(cuis))
            rows = con.execute(
                f"SELECT DISTINCT COALESCE(cp.pref_name, r.cui2), r.rela "
                f"FROM relations r "
                f"LEFT JOIN cui_pref cp ON r.cui2 = cp.cui "
                f"WHERE r.cui1 IN ({ph}) AND r.sab = 'MED-RT' "
                f"AND r.rela IN ('mechanism_of_action_of','has_mechanism_of_action',"
                f"'physiologic_effect_of','has_physiologic_effect',"
                f"'therapeutic_class_of','has_therapeutic_class')",
                cuis,
            ).fetchall()
            return [f"{r[0]} ({r[1]})" for r in rows if r and r[0]][:limit]

    def atc_classes(self, drug_name: str, limit: int = 10) -> list[str]:
        norm = drug_name.strip().lower()
        if not norm:
            return []
        con = self._conn()
        if con is None:
            cuis = self._cuis_by_rx_term.get(norm, set())
            out: set[str] = set()
            for c in cuis:
                out.update(self.atc_by_cui.get(c, set()))
            return sorted(out)[:limit]
        with self._lock:
            rows = con.execute(
                "SELECT DISTINCT c2.code || ': ' || c2.term "
                "FROM concepts c1 JOIN concepts c2 ON c1.cui = c2.cui "
                "WHERE c1.norm_term = ? AND c2.sab = 'ATC' LIMIT ?",
                (norm, limit),
            ).fetchall()
            return [str(r[0]) for r in rows if r and r[0]]

    def semantic_types(self, term: str) -> list[str]:
        norm = term.strip().lower()
        con = self._conn()
        if not norm or con is None:
            return []
        with self._lock:
            rows = con.execute(
                "SELECT DISTINCT s.sty FROM concepts c "
                "JOIN semantic_types s ON c.cui = s.cui "
                "WHERE c.norm_term = ?",
                (norm,),
            ).fetchall()
            return [str(r[0]) for r in rows if r and r[0]]

    def build_drug_aliases(self, cohort_drugs: list[dict[str, Any]]) -> dict[str, set[str]]:
        """Build {CANONICAL_INGREDIENT: {aliases}} combining cohort + UMLS RxNorm synonyms."""
        aliases: dict[str, set[str]] = {}
        for item in cohort_drugs:
            ing = str(item.get("ingredient") or item.get("drug") or "").strip().upper()
            if not ing:
                continue
            syn_set: set[str] = {ing}
            brand = str(item.get("brand") or "").strip().upper()
            if brand:
                syn_set.add(brand)
            for part in ing.split(";"):
                p = part.strip()
                if p:
                    syn_set.add(p)
            if self.available:
                for q in list(syn_set):
                    for syn in self.drug_synonyms(q, limit=15):
                        syn_set.add(syn.upper())
            aliases[ing] = syn_set
        return aliases

    def load_pvlens_csv(self, csv_path: str | pathlib.Path) -> list[dict[str, str]]:
        p = pathlib.Path(csv_path)
        if not p.exists():
            return []
        with p.open("r", newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))

    def close(self) -> None:
        with self._lock:
            if self._con is not None:
                self._con.close()
                self._con = None


@functools.lru_cache(maxsize=4)
def get_umls_index(path: str | None) -> UmlsIndex:
    """Process-cached UmlsIndex loader so /health and API endpoints avoid re-reading files."""
    return UmlsIndex.from_dir(path, auto_build=False)


__all__ = ["UmlsIndex", "build_sqlite_index", "get_umls_index"]
