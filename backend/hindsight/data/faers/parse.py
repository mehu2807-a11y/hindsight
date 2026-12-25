"""Defensive FAERS ASCII parsing and Parquet export.

FAERS ASCII files are ``$``-delimited with a header row. Encoding quirks
(UTF-8, Latin-1, CP1252) and stray delimiters are handled defensively; rejected
rows are always logged with counts and never dropped silently.
"""

from __future__ import annotations

import logging
import pathlib
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from hindsight.data.faers.normalize import (
    normalize_demo,
    normalize_drug,
    normalize_indi,
    normalize_outc,
    normalize_reac,
    normalize_rpsr,
    normalize_ther,
)

logger = logging.getLogger("hindsight.data.faers.parse")

# Fallback column lists when headerless test fixtures are parsed.
FIELDS: dict[str, list[str]] = {
    "DEMO": [
        "primaryid",
        "caseid",
        "caseversion",
        "i_f_code",
        "event_dt",
        "init_fda_dt",
        "fda_dt",
        "rept_cod",
        "occp_cod",
        "age",
        "sex",
        "occr_country",
    ],
    "DRUG": ["primaryid", "caseid", "drug_seq", "role_cod", "drugname", "prod_ai"],
    "REAC": ["primaryid", "caseid", "pt"],
    "OUTC": ["primaryid", "caseid", "outc_cod"],
    "RPSR": ["primaryid", "caseid", "rpsr_cod"],
    "INDI": ["primaryid", "caseid", "indi_drug_seq", "indi_pt"],
    "THER": ["primaryid", "caseid", "dsg_drug_seq", "start_dt", "end_dt", "dur", "dur_cod"],
}

_NORMALIZERS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "DEMO": normalize_demo,
    "DRUG": normalize_drug,
    "REAC": normalize_reac,
    "OUTC": normalize_outc,
    "RPSR": normalize_rpsr,
    "INDI": normalize_indi,
    "THER": normalize_ther,
}


@dataclass
class ParseResult:
    rows: list[dict[str, Any]]
    rejected: int
    accepted: int
    encoding: str
    header: list[str]


def _detect_encoding(path: pathlib.Path, sample_bytes: int = 65536) -> str:
    raw = (
        path.read_bytes()[:sample_bytes]
        if path.stat().st_size <= sample_bytes
        else _read_head(path, sample_bytes)
    )
    for enc in ("utf-8", "cp1252", "latin-1"):
        try:
            raw.decode(enc)
            return enc
        except UnicodeDecodeError:
            continue
    return "latin-1"


def _read_head(path: pathlib.Path, n: int) -> bytes:
    with path.open("rb") as f:
        return f.read(n)


def _strip_bom(s: str) -> str:
    return s.lstrip("\ufeff").removeprefix("\xef\xbb\xbf")


def _is_header_row(parts: list[str]) -> bool:
    if not parts:
        return False
    first = _strip_bom(parts[0]).strip().lower()
    return first in ("primaryid", "isr", "caseid")


def parse_lines(lines: list[str] | Any, table: str, encoding: str = "utf-8") -> ParseResult:
    """Parse an iterable of FAERS $-delimited lines into normalized row dicts."""
    table_u = table.upper()
    default_fields = FIELDS[table_u]
    normalizer = _NORMALIZERS[table_u]
    header: list[str] | None = None
    rows: list[dict[str, Any]] = []
    rejected = 0
    accepted = 0

    for lineno, raw_line in enumerate(lines, 1):
        line = (_strip_bom(raw_line) if lineno == 1 else raw_line).rstrip("\r\n")
        if not line:
            continue
        parts = line.split("$")
        if lineno == 1 and _is_header_row(parts):
            header = [
                p.strip().lower()
                for p in parts
                if p.strip() != "" or len(parts) <= len(default_fields)
            ]
            # Strip trailing empty header col only if file ended with trailing '$'
            if parts and parts[-1] == "":
                header = [p.strip().lower() for p in parts[:-1]]
            else:
                header = [p.strip().lower() for p in parts]
            continue

        active_fields = header if header is not None else default_fields
        # Allow single trailing '$' or fold stray '$' into last text column
        if len(parts) == len(active_fields) + 1 and parts[-1] == "":
            parts = parts[:-1]
        elif len(parts) > len(active_fields):
            overflow = len(parts) - len(active_fields)
            logger.warning(
                "stray delimiter in %s line %d: %d fields (expected %d); folding overflow",
                table_u,
                lineno,
                len(parts),
                len(active_fields),
            )
            tail = "$".join(
                parts[len(active_fields) - 1 : len(active_fields) + overflow]
            )
            parts = parts[: len(active_fields) - 1] + [tail]

        if len(parts) < len(active_fields):
            rejected += 1
            logger.warning(
                "rejected %s line %d: %d fields (expected %d)",
                table_u,
                lineno,
                len(parts),
                len(active_fields),
            )
            continue

        raw_row = dict(zip(active_fields, parts, strict=False))
        norm = normalizer(raw_row)
        if norm.get("primaryid") is None:
            rejected += 1
            logger.warning("rejected %s line %d: missing/invalid primaryid", table_u, lineno)
            continue
        rows.append(norm)
        accepted += 1

    logger.info(
        "parsed %s: accepted=%d rejected=%d encoding=%s",
        table_u,
        accepted,
        rejected,
        encoding,
    )
    return ParseResult(
        rows=rows,
        rejected=rejected,
        accepted=accepted,
        encoding=encoding,
        header=header or default_fields,
    )


def parse_file(path: pathlib.Path, table: str) -> ParseResult:
    enc = _detect_encoding(path)
    with path.open("r", encoding=enc, errors="replace") as f:
        return parse_lines(f, table=table, encoding=enc)


def parse_deleted_cases(lines: Any) -> set[int]:
    """Parse FDA FAERS deleted-case file (one caseid per line, optional header)."""
    deleted: set[int] = set()
    for line in lines:
        token = str(line).strip().strip("$")
        if not token or token.lower() in ("caseid", "deleted"):
            continue
        try:
            deleted.add(int(token))
        except ValueError:
            logger.warning("ignored invalid deleted caseid token: %r", token)
    return deleted


_EMPTY_SCHEMAS: dict[str, pa.Schema] = {
    "DEMO": pa.schema(
        [
            ("primaryid", pa.int64()),
            ("caseid", pa.int64()),
            ("caseversion", pa.int64()),
            ("i_f_code", pa.string()),
            ("event_dt", pa.string()),
            ("init_fda_dt", pa.string()),
            ("fda_dt", pa.string()),
            ("rept_cod", pa.string()),
            ("occp_cod", pa.string()),
            ("age", pa.string()),
            ("sex", pa.string()),
            ("occr_country", pa.string()),
        ]
    ),
    "DRUG": pa.schema(
        [
            ("primaryid", pa.int64()),
            ("caseid", pa.int64()),
            ("drug_seq", pa.int64()),
            ("role_cod", pa.string()),
            ("drugname", pa.string()),
            ("prod_ai", pa.string()),
            ("dechal", pa.string()),
            ("rechal", pa.string()),
        ]
    ),
    "REAC": pa.schema(
        [("primaryid", pa.int64()), ("caseid", pa.int64()), ("pt", pa.string())]
    ),
    "OUTC": pa.schema(
        [("primaryid", pa.int64()), ("caseid", pa.int64()), ("outc_cod", pa.string())]
    ),
    "RPSR": pa.schema(
        [("primaryid", pa.int64()), ("caseid", pa.int64()), ("rpsr_cod", pa.string())]
    ),
    "INDI": pa.schema(
        [
            ("primaryid", pa.int64()),
            ("caseid", pa.int64()),
            ("indi_drug_seq", pa.int64()),
            ("indi_pt", pa.string()),
        ]
    ),
    "THER": pa.schema(
        [
            ("primaryid", pa.int64()),
            ("caseid", pa.int64()),
            ("dsg_drug_seq", pa.int64()),
            ("start_dt", pa.string()),
            ("end_dt", pa.string()),
            ("dur", pa.string()),
            ("dur_cod", pa.string()),
        ]
    ),
    "DELETED": pa.schema([("caseid", pa.int64()), ("quarter", pa.string())]),
}


def write_parquet_table(
    rows: list[dict[str, Any]], out_path: pathlib.Path, table_name: str | None = None
) -> pathlib.Path:
    """Write normalized rows to Parquet with schema preservation when empty."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        schema = _EMPTY_SCHEMAS.get(
            (table_name or "").upper(), pa.schema([("primaryid", pa.int64())])
        )
        table = pa.Table.from_pylist([], schema=schema)
    else:
        table = pa.Table.from_pylist(rows)
    tmp_path = out_path.with_suffix(".parquet.part")
    pq.write_table(table, tmp_path, compression="zstd")
    tmp_path.replace(out_path)
    return out_path


def ingest_faers_zip(
    zip_path: pathlib.Path,
    quarter: str,
    parquet_root: pathlib.Path,
    tables: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Extract, defensively parse, and write quarter-partitioned Parquet tables from a FAERS zip."""
    allowed_tables = (
        tuple(t.upper() for t in tables)
        if tables is not None
        else ("DEMO", "DRUG", "REAC", "OUTC", "RPSR", "INDI", "THER")
    )
    include_deleted = tables is None or "DELETED" in allowed_tables
    counts: dict[str, Any] = {"quarter": quarter, "tables": {}, "deleted_cases": 0}
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.namelist():
            low = member.lower()
            if low.endswith("/") or not low.endswith(".txt"):
                continue
            name = pathlib.Path(member).name.lower()
            if "delete" in low:
                if not include_deleted:
                    continue
                with zf.open(member) as raw:
                    text_lines = (b.decode("utf-8", errors="replace") for b in raw)
                    deleted = parse_deleted_cases(text_lines)
                del_rows = [{"caseid": cid, "quarter": quarter} for cid in sorted(deleted)]
                out_file = parquet_root / "deleted" / f"quarter={quarter}" / "part.parquet"
                write_parquet_table(del_rows, out_file, table_name="DELETED")
                counts["deleted_cases"] += len(deleted)
                continue

            table_match = None
            for t in allowed_tables:
                if t != "DELETED" and name.startswith(t.lower()):
                    table_match = t
                    break
            if table_match is None:
                continue

            with zf.open(member) as raw:
                text_lines = (
                    (b.removeprefix(b"\xef\xbb\xbf") if idx == 0 else b).decode(
                        "latin-1", errors="replace"
                    )
                    for idx, b in enumerate(raw)
                )
                parsed = parse_lines(text_lines, table=table_match, encoding="latin-1")
            out_file = parquet_root / table_match.lower() / f"quarter={quarter}" / "part.parquet"
            write_parquet_table(parsed.rows, out_file, table_name=table_match)
            counts["tables"][table_match] = {
                "accepted": parsed.accepted,
                "rejected": parsed.rejected,
            }
    return counts


__all__ = [
    "FIELDS",
    "ParseResult",
    "ingest_faers_zip",
    "parse_deleted_cases",
    "parse_file",
    "parse_lines",
    "write_parquet_table",
]
