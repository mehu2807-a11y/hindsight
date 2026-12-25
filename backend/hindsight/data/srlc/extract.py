"""Extract candidate (drug, event term, section, date) items from FDA SrLC.

Only the eval package (and human-review preparation) may read ground-truth
SrLC reference sets; agents and replay are blocked via import-linter and
TimeLockGateway/EvalGateway capability separation.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import html as html_lib
import pathlib
import re
import time
from dataclasses import dataclass
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from hindsight.core.http import build_http_client, request_with_retry
from hindsight.data.faers.normalize import normalize_pt

SRLC_BASE = "https://www.accessdata.fda.gov/scripts/cder/safetylabelingchanges/"

# Single shared source-of-truth filename for the human review SrLC queue.
CANDIDATE_QUEUE_FILENAME = "srlc_candidate_queue_v3.csv"


def candidate_queue_path(data_dir: str | pathlib.Path = "data") -> pathlib.Path:
    """Return the canonical path to the active SrLC candidate queue CSV."""
    return pathlib.Path(data_dir) / CANDIDATE_QUEUE_FILENAME


# Safety sections included as ground-truth positives in PROTOCOL.md
GROUND_TRUTH_SECTIONS = {
    "Boxed Warning",
    "Contraindications",
    "Warnings and Precautions",
    "Adverse Reactions",
}


@dataclass
class SlrcEntry:
    drug: str
    event_term: str
    section: str
    label_date: str  # ISO date YYYY-MM-DD
    source_id: str = ""
    underlined_text: str = ""
    drug_class: str = ""
    status: str = "pending"  # pending | approved | rejected
    source_sentence: str = ""
    source_url: str = ""
    supplement: str = ""
    split: str = ""
    already_on_prior_label: str = "unknown"
    window: str = ""
    reviewer_1: str = ""
    reviewer_1_status: str = ""
    reviewer_2: str = ""
    reviewer_2_status: str = ""

    @property
    def term(self) -> str:
        return self.event_term

    @term.setter
    def term(self, value: str) -> None:
        self.event_term = value


def _strip_html(raw: str) -> str:
    txt = re.sub(r"<[^>]+>", " ", raw)
    return re.sub(r"\s+", " ", html_lib.unescape(txt)).strip()


def _parse_mmddyyyy(val: str) -> str:
    s = val.strip()
    for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%Y/%m/%d"):
        try:
            return dt.datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return s


def extract_underlined_spans(html_fragment: str) -> list[str]:
    """Extract underlined text spans (<u>...</u>) representing SrLC additions/revisions."""
    spans = re.findall(r"<u[^>]*>(.*?)</u>", html_fragment, flags=re.IGNORECASE | re.DOTALL)
    out: list[str] = []
    for sp in spans:
        cleaned = _strip_html(sp)
        if cleaned and cleaned.lower() not in ("underlines", "underlined", "underlining"):
            out.append(cleaned)
    return out


def parse_srlc_search_results(html_text: str) -> list[dict[str, str]]:
    """Parse DrugNameID rows from SrLC searchResult.page HTML."""
    rows: list[dict[str, str]] = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html_text, flags=re.IGNORECASE | re.DOTALL):
        m = re.search(
            r'DrugNameID=(\d+)["\'][^>]*>\s*(?:<strong[^>]*>)?([^<]+)', tr, flags=re.IGNORECASE
        )
        if not m:
            continue
        tds = [
            _strip_html(td)
            for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.IGNORECASE | re.DOTALL)
        ]
        rows.append(
            {
                "drug_name_id": m.group(1),
                "drug_name": _strip_html(m.group(2)),
                "active_ingredient": tds[1] if len(tds) > 1 else "",
                "appl_no": tds[2] if len(tds) > 2 else "",
                "appl_type": tds[3] if len(tds) > 3 else "",
                "supplement_date": _parse_mmddyyyy(tds[4]) if len(tds) > 4 else "",
            }
        )
    return rows


def parse_srlc_detail_page(html_text: str, drug: str, drug_name_id: str) -> list[dict[str, Any]]:
    """Parse historical supplement sections and underlined text from SrLC searchdetail.page."""
    entries: list[dict[str, Any]] = []
    # Split on accordion headers containing supplement date and (SUPPL-N)
    header_pat = re.compile(
        r'<h3[^>]*class=["\'][^"\']*accordion-header[^"\']*["\'][^>]*>\s*(\d{2}/\d{2}/\d{4})\s*</a>\s*<small>\s*\(([^)]+)\)\s*</small>',
        flags=re.IGNORECASE | re.DOTALL,
    )
    matches = list(header_pat.finditer(html_text))
    for i, m in enumerate(matches):
        supp_date = _parse_mmddyyyy(m.group(1))
        supp_no = m.group(2).strip()
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(html_text)
        block = html_text[start:end]

        sec_m = re.search(r"<h4[^>]*>(.*?)</h4>", block, flags=re.IGNORECASE | re.DOTALL)
        raw_sec = _strip_html(sec_m.group(1)) if sec_m else ""
        # Normalize leading section number like "6 Adverse Reactions" -> "Adverse Reactions"
        section = re.sub(r"^\d+\s+", "", raw_sec).strip()
        underlined = extract_underlined_spans(block)
        plain = _strip_html(block)
        entries.append(
            {
                "drug": drug,
                "label_date": supp_date,
                "supplement": supp_no,
                "section": section,
                "underlined": underlined,
                "text": plain,
                "source_id": f"srlc:{drug_name_id}:{supp_no}:{supp_date}",
            }
        )
    return entries


class SrLCCollector:
    """Polite, cached collector for FDA Drug Safety-related Labeling Changes."""

    def __init__(self, cache_dir: str | pathlib.Path = "data/srlc_cache", delay_s: float = 0.25):
        self.cache_dir = pathlib.Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.delay_s = delay_s
        self.client = build_http_client(timeout=30.0)

    def _cache_file(self, key: str) -> pathlib.Path:
        return self.cache_dir / f"{hashlib.sha256(key.encode('utf-8')).hexdigest()}.html"

    def search_drug(self, drug_name: str) -> list[dict[str, str]]:
        cfile = self._cache_file(f"search:{drug_name.lower()}")
        if cfile.exists():
            html_text = cfile.read_text(encoding="utf-8")
        else:
            time.sleep(self.delay_s)
            resp = request_with_retry(
                self.client,
                "POST",
                f"{SRLC_BASE}index.cfm?event=searchResult.page",
                data={"drug_name": drug_name, "TextSearch": ""},
            )
            html_text = resp.text
            cfile.write_text(html_text, encoding="utf-8")
        return parse_srlc_search_results(html_text)

    def fetch_detail(self, drug_name_id: str, drug_name: str) -> list[dict[str, Any]]:
        cfile = self._cache_file(f"detail:{drug_name_id}")
        if cfile.exists():
            html_text = cfile.read_text(encoding="utf-8")
        else:
            time.sleep(self.delay_s)
            resp = request_with_retry(
                self.client,
                "GET",
                f"{SRLC_BASE}index.cfm",
                params={"event": "searchdetail.page", "DrugNameID": drug_name_id},
            )
            html_text = resp.text
            cfile.write_text(html_text, encoding="utf-8")
        return parse_srlc_detail_page(html_text, drug=drug_name, drug_name_id=drug_name_id)

    def close(self) -> None:
        self.client.close()


def parse_slrc_rows(rows: list[dict[str, Any]]) -> list[SlrcEntry]:
    out: list[SlrcEntry] = []
    for row in rows:
        term_val = str(row.get("term") or row.get("event_term") or "")
        sent_val = str(row.get("source_sentence") or "")
        under_val = str(row.get("underlined_text") or sent_val)
        out.append(
            SlrcEntry(
                drug=str(row.get("drug", "")),
                event_term=term_val,
                section=str(row.get("section", "")),
                label_date=str(row.get("label_date", "")),
                source_id=str(row.get("source_id") or row.get("supplement") or ""),
                underlined_text=under_val,
                drug_class=str(row.get("drug_class", "")),
                status=str(row.get("status", "pending")),
                source_sentence=sent_val,
                source_url=str(row.get("source_url", "")),
                supplement=str(row.get("supplement", "")),
                split=str(row.get("split", "")),
                already_on_prior_label=str(row.get("already_on_prior_label") or "unknown"),
                window=str(row.get("window", "")),
                reviewer_1=str(row.get("reviewer_1", "")),
                reviewer_1_status=str(row.get("reviewer_1_status", "")),
                reviewer_2=str(row.get("reviewer_2", "")),
                reviewer_2_status=str(row.get("reviewer_2_status", "")),
            )
        )
    return out


def import_srlc_csv(csv_path: str | pathlib.Path) -> list[SlrcEntry]:
    """Import an official FDA SrLC CSV download into pending human-review candidates."""
    p = pathlib.Path(csv_path)
    if not p.exists():
        return []
    out: list[SlrcEntry] = []
    with p.open("r", newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            norm = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
            drug = (
                norm.get("active ingredient")
                or norm.get("drug")
                or norm.get("drug name")
                or ""
            )
            desc = (
                norm.get("description")
                or norm.get("underlined_text")
                or norm.get("event_term")
                or norm.get("labeling change")
                or ""
            )
            sec_raw = norm.get("section") or norm.get("sections modified") or ""
            section = re.sub(r"^\d+\s+", "", sec_raw).strip()
            raw_dt = (
                norm.get("supplement approval date")
                or norm.get("supplement date")
                or norm.get("label_date")
                or ""
            )
            label_date = _parse_mmddyyyy(raw_dt) if raw_dt else ""
            src = (
                norm.get("source_id")
                or f"srlc:csv:{norm.get('drugnameid') or norm.get('appl no') or drug}:{label_date}"
            )
            if not drug or not desc:
                continue
            out.append(
                SlrcEntry(
                    drug=drug.upper(),
                    event_term=desc[:120],
                    section=section,
                    label_date=label_date,
                    source_id=src,
                    underlined_text=desc[:500],
                    drug_class=norm.get("drug_class", ""),
                    status="pending",
                )
            )
    return out


def export_candidate_queue(entries: list[SlrcEntry], csv_path: str | pathlib.Path) -> pathlib.Path:
    """Write SrLC candidates to CSV (v3 schema) for mandatory human verification."""
    p = pathlib.Path(csv_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "drug",
        "term",
        "label_date",
        "section",
        "source_sentence",
        "source_url",
        "supplement",
        "drug_class",
        "split",
        "already_on_prior_label",
        "window",
        "status",
        "reviewer_1",
        "reviewer_1_status",
        "reviewer_2",
        "reviewer_2_status",
        "source_id",
        "underlined_text",
    ]
    with p.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        for e in entries:
            writer.writerow(
                {
                    "drug": e.drug,
                    "term": e.event_term,
                    "label_date": e.label_date,
                    "section": e.section,
                    "source_sentence": e.source_sentence or e.underlined_text,
                    "source_url": e.source_url,
                    "supplement": e.supplement,
                    "drug_class": e.drug_class,
                    "split": e.split,
                    "already_on_prior_label": e.already_on_prior_label or "unknown",
                    "window": e.window,
                    "status": e.status,
                    "reviewer_1": e.reviewer_1,
                    "reviewer_1_status": e.reviewer_1_status,
                    "reviewer_2": e.reviewer_2,
                    "reviewer_2_status": e.reviewer_2_status,
                    "source_id": e.source_id,
                    "underlined_text": e.underlined_text,
                }
            )
    return p


def load_candidate_queue(csv_path: str | pathlib.Path) -> list[SlrcEntry]:
    p = pathlib.Path(csv_path)
    if not p.exists():
        return []
    with p.open("r", newline="", encoding="utf-8") as f:
        return parse_slrc_rows(list(csv.DictReader(f)))


def load_pt_synonyms(path: str | pathlib.Path | None = None) -> dict[str, list[str]]:
    if path is None:
        return {}
    p = pathlib.Path(path)
    if not p.exists():
        return {}
    synonyms: dict[str, list[str]] = {}
    with p.open("r", newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            term = normalize_pt(row.get("event_term"))
            pt = normalize_pt(row.get("pt"))
            if term and pt:
                synonyms.setdefault(term, []).append(pt)
    return synonyms


def build_reference_set_parquet(
    candidate_csv: str | pathlib.Path,
    out_parquet: str | pathlib.Path,
    synonyms_csv: str | pathlib.Path | None = None,
    umls_index: Any = None,
) -> int:
    """Persist ONLY human-approved SrLC entries into reference_set.parquet."""
    entries = load_candidate_queue(candidate_csv)
    syn_map = load_pt_synonyms(synonyms_csv)
    use_umls = umls_index is not None and bool(getattr(umls_index, "available", False))
    approved_rows: list[dict[str, Any]] = []
    for e in entries:
        if e.status.strip().lower() != "approved":
            continue
        if e.section and e.section not in GROUND_TRUTH_SECTIONS:
            continue
        norm_term = normalize_pt(e.event_term)
        if not norm_term:
            continue
        umls_syns: list[str] = []
        if use_umls:
            canon = umls_index.canonical_pt(norm_term)
            if canon:
                umls_syns.append(canon)
            umls_syns.extend(umls_index.pt_synonyms(norm_term, limit=25))
        pt_set = sorted({norm_term, *syn_map.get(norm_term, []), *umls_syns})
        approved_rows.append(
            {
                "drug": e.drug.strip().upper(),
                "event_term": e.event_term.strip(),
                "pt_set": pt_set,
                "section": e.section.strip(),
                "label_date": e.label_date.strip(),
                "source_id": e.source_id.strip(),
                "drug_class": e.drug_class.strip(),
            }
        )

    out = pathlib.Path(out_parquet)
    out.parent.mkdir(parents=True, exist_ok=True)
    if approved_rows:
        tbl = pa.Table.from_pylist(approved_rows)
    else:
        tbl = pa.table(
            {
                "drug": pa.array([], type=pa.string()),
                "event_term": pa.array([], type=pa.string()),
                "pt_set": pa.array([], type=pa.list_(pa.string())),
                "section": pa.array([], type=pa.string()),
                "label_date": pa.array([], type=pa.string()),
                "source_id": pa.array([], type=pa.string()),
                "drug_class": pa.array([], type=pa.string()),
            }
        )
    pq.write_table(tbl, out, compression="zstd")
    return len(approved_rows)


__all__ = [
    "CANDIDATE_QUEUE_FILENAME",
    "GROUND_TRUTH_SECTIONS",
    "SRLC_BASE",
    "SlrcEntry",
    "SrLCCollector",
    "build_reference_set_parquet",
    "candidate_queue_path",
    "export_candidate_queue",
    "extract_underlined_spans",
    "import_srlc_csv",
    "load_candidate_queue",
    "load_pt_synonyms",
    "parse_slrc_rows",
    "parse_srlc_detail_page",
    "parse_srlc_search_results",
]
