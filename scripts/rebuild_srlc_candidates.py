"""TASK 5: Rebuild a clean SrLC candidate CSV matched strictly against FAERS REAC PTs.

Leaves the original data/srlc_candidate_queue.csv untouched. Writes
data/srlc_candidate_queue_clean.csv with every row status='pending'.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import pathlib
import random
import re
import sys
from collections import Counter
from typing import Any

import duckdb

ROOT = pathlib.Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

SAFETY_SECTION_PATTERNS: tuple[tuple[str, str], ...] = (
    ("boxed warning", "Boxed Warning"),
    ("contraindications", "Contraindications"),
    ("warnings and precautions", "Warnings and Precautions"),
    ("adverse reactions", "Adverse Reactions"),
)

# Headings & non-ADR fragment tokens to exclude even if they occur in REAC noise
HEADING_OR_STOP_TERMS: frozenset[str] = frozenset(
    {
        "use",
        "drug",
        "dose",
        "risk",
        "time",
        "date",
        "type",
        "case",
        "rate",
        "term",
        "six",
        "ten",
        "one",
        "two",
        "age",
        "sex",
        "test",
        "none",
        "other",
        "general",
        "product",
        "section",
        "warning",
        "warnings",
        "reaction",
        "reactions",
        "disorder",
        "disorders",
        "event",
        "events",
        "therapy",
        "treatment",
        "administration",
        "information",
        "patients",
        "patient",
        "off label use",
        "no adverse event",
        "product use issue",
        "drug ineffective",
        "medication error",
        "condition aggravated",
        "disease progression",
    }
)

MEDDRA_SOC_SUFFIXES: tuple[str, ...] = (
    " disorders",
    " investigations",
    " procedures",
    " conditions",
    " circumstances",
    " infestations",
    " injuries",
    " neoplasms",
)

SENT_SPLIT_RE = re.compile(r"(?<=[.!?;])\s+|\n{2,}")
WORD_RE = re.compile(r"[a-z0-9]+")


def _canonical_section(raw: str) -> str | None:
    low = (raw or "").strip().lower()
    for needle, canon in SAFETY_SECTION_PATTERNS:
        if needle in low:
            return canon
    return None


def _parse_iso_date(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%Y/%m/%d"):
        try:
            return dt.datetime.strptime(s[:10], fmt).date().isoformat()
        except ValueError:
            continue
    return s[:10]


def _load_faers_pt_vocab(reac_dir: pathlib.Path, min_count: int = 10) -> set[str]:
    """Load distinct normalized FAERS REAC preferred terms appearing >= min_count times."""
    con = duckdb.connect(":memory:")
    files = sorted(str(p).replace("\\", "/") for p in reac_dir.rglob("*.parquet"))
    if not files:
        raise FileNotFoundError(f"No REAC parquet files found under {reac_dir}")
    quoted = ", ".join("'" + f.replace("'", "''") + "'" for f in files)
    rows = con.execute(
        f"""
        SELECT LOWER(TRIM(pt)) AS pt_norm, COUNT(*) AS cnt
        FROM read_parquet([{quoted}], hive_partitioning=true, union_by_name=true)
        WHERE pt IS NOT NULL AND TRIM(pt) <> ''
        GROUP BY 1
        HAVING COUNT(*) >= ?
        """,
        [min_count],
    ).fetchall()
    con.close()

    vocab: set[str] = set()
    for pt_raw, _ in rows:
        pt = str(pt_raw).strip().lower()
        if len(pt) < 4 or pt.isdigit():
            continue
        if pt in HEADING_OR_STOP_TERMS:
            continue
        # Drop pure MedDRA SOC heading strings (e.g. "gastrointestinal disorders")
        if pt.endswith(MEDDRA_SOC_SUFFIXES) and len(pt.split()) <= 4:
            if pt not in (
                "mental disorders",
                "eating disorders",
                "sleep disorders",
                "mood disorders",
            ):
                continue
        vocab.add(pt)
    return vocab


def _extract_changed_spans(sec: dict[str, Any]) -> list[str]:
    """Extract strictly changed/newly-added text spans (underlined tags first)."""
    underlined = sec.get("underlined") or []
    spans: list[str] = []
    if isinstance(underlined, list):
        for u in underlined:
            txt = re.sub(r"\s+", " ", str(u or "")).strip()
            # Drop headings ending in ':' and tiny fragments
            if len(txt) < 4 or txt.endswith(":"):
                continue
            spans.append(txt)
    if spans:
        return spans

    # Fallback ONLY to text explicitly marked under "Newly added information:"
    plain = str(sec.get("plain_text") or "")
    m = re.search(
        r"newly added information\s*:\s*(.+)", plain, flags=re.IGNORECASE | re.DOTALL
    )
    if m:
        block = m.group(1).strip()
        if len(block) >= 4:
            return [block]
    return []


def _sentence_for_span(plain_text: str, span: str) -> str:
    clean_plain = re.sub(r"\s+", " ", plain_text or "").strip()
    clean_span = re.sub(r"\s+", " ", span or "").strip()
    if not clean_plain:
        return clean_span[:350]
    for sent in SENT_SPLIT_RE.split(clean_plain):
        s_clean = sent.strip()
        if clean_span.lower()[:40] in s_clean.lower():
            return s_clean[:350]
    return clean_span[:350]


def _match_terms_in_text(
    text: str,
    vocab: set[str],
    by_first_word: dict[str, list[str]],
) -> list[str]:
    """Exact token-sequence match against FAERS REAC preferred terms."""
    words = WORD_RE.findall(text.lower())
    if not words:
        return []
    hits: list[str] = []
    seen: set[str] = set()
    n = len(words)
    for i, w in enumerate(words):
        cands = by_first_word.get(w)
        if not cands:
            continue
        for term_words, term_str in cands:
            k = len(term_words)
            if i + k <= n and words[i : i + k] == term_words:
                if term_str in vocab and term_str not in seen:
                    seen.add(term_str)
                    hits.append(term_str)
    return hits


def rebuild_candidates(
    *,
    srlc_details_path: pathlib.Path,
    reac_dir: pathlib.Path,
    out_csv: pathlib.Path,
    min_pt_count: int = 10,
) -> dict[str, Any]:
    vocab = _load_faers_pt_vocab(reac_dir, min_count=min_pt_count)
    by_first_word: dict[str, list[Any]] = {}
    for term in sorted(vocab, key=len, reverse=True):
        tw = WORD_RE.findall(term)
        if tw:
            by_first_word.setdefault(tw[0], []).append((tw, term))

    raw = json.loads(srlc_details_path.read_text(encoding="utf-8"))
    # Merge duplicates (drug, term) -> earliest label_date
    merged: dict[tuple[str, str], dict[str, str]] = {}
    for drug_rec in raw.get("drugs", []):
        drug = str(drug_rec.get("ingredient") or "").strip().upper()
        split = str(drug_rec.get("split") or "").strip().lower()
        drug_class = str(drug_rec.get("drug_class") or "").strip()
        if not drug:
            continue
        for supp in drug_rec.get("supplements", []):
            label_date = _parse_iso_date(str(supp.get("supplement_date") or ""))
            source_url = str(supp.get("label_pdf_url") or "").strip()
            supp_no = str(supp.get("supplement") or "").strip()
            if not label_date:
                continue
            for sec in supp.get("sections", []):
                canon_sec = _canonical_section(str(sec.get("section") or ""))
                if not canon_sec:
                    continue
                plain = str(sec.get("plain_text") or "")
                changed_spans = _extract_changed_spans(sec)
                if not changed_spans:
                    continue
                for span in changed_spans:
                    terms = _match_terms_in_text(span, vocab, by_first_word)
                    if not terms:
                        continue
                    sent = _sentence_for_span(plain, span)
                    for term in terms:
                        key = (drug, term)
                        prev = merged.get(key)
                        if prev is None or label_date < prev["label_date"]:
                            merged[key] = {
                                "drug": drug,
                                "term": term,
                                "label_date": label_date,
                                "section": canon_sec,
                                "source_sentence": sent,
                                "source_url": source_url,
                                "supplement": supp_no,
                                "drug_class": drug_class,
                                "split": split,
                                "status": "pending",
                            }

    rows = sorted(
        merged.values(),
        key=lambda r: (r["split"], r["drug"], r["label_date"], r["term"]),
    )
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
        "status",
    ]
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with out_csv.open("w", encoding="utf-8", newline="\n") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    by_drug = Counter(r["drug"] for r in rows)
    by_year = Counter(r["label_date"][:4] for r in rows if r["label_date"])
    by_split = Counter(r["split"] for r in rows)
    by_section = Counter(r["section"] for r in rows)
    sample_30 = random.Random(42).sample(rows, k=min(30, len(rows)))

    return {
        "vocab_size": len(vocab),
        "total_clean_rows": len(rows),
        "by_split": dict(sorted(by_split.items())),
        "by_year": dict(sorted(by_year.items())),
        "by_section": dict(sorted(by_section.items())),
        "by_drug": dict(sorted(by_drug.items())),
        "sample_30": sample_30,
        "out_csv": str(out_csv),
    }


def main() -> int:
    res = rebuild_candidates(
        srlc_details_path=ROOT / "data" / "srlc_all_details.json",
        reac_dir=ROOT / "data" / "faers_parquet" / "reac",
        out_csv=ROOT / "data" / "srlc_candidate_queue_clean.csv",
        min_pt_count=10,
    )
    print(f"FAERS REAC PT vocabulary (>=10 reports): {res['vocab_size']}")
    print(f"Clean pending rows written: {res['total_clean_rows']} -> {res['out_csv']}")
    print(f"By split:   {res['by_split']}")
    print(f"By section: {res['by_section']}")
    print(f"By year:    {res['by_year']}")
    print(f"By drug ({len(res['by_drug'])} drugs): {res['by_drug']}")
    print("\n--- 30 random rows (seed=42) for human review ---")
    for i, r in enumerate(res["sample_30"], start=1):
        print(
            f"{i:2d}. [{r['split']}] {r['drug']} | {r['term']} | {r['label_date']} | "
            f"{r['section']} | {r['source_sentence'][:110]}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
