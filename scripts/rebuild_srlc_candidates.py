"""TASK 3: Build clean FDA SrLC candidate queue v3 with indication, population,
generic-term, and nested-span filters plus prior-label comparison and replay window.

Leaves data/srlc_candidate_queue.csv (v1) and data/srlc_candidate_queue_clean.csv (v2)
untouched. Writes data/srlc_candidate_queue_v3.csv with every row status='pending'.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import pathlib
import random
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from typing import Any

import duckdb

ROOT = pathlib.Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from hindsight.agents.label import expand_label_synonyms  # noqa: E402
from hindsight.data.cohort.definitions import replay_dates  # noqa: E402
from hindsight.data.faers.normalize import normalize_drug_text  # noqa: E402
from hindsight.data.labels.dailymed import (  # noqa: E402
    DailyMedClient,
    extract_spl_sections,
)

SAFETY_SECTION_PATTERNS: tuple[tuple[str, str], ...] = (
    ("boxed warning", "Boxed Warning"),
    ("contraindications", "Contraindications"),
    ("warnings and precautions", "Warnings and Precautions"),
    ("adverse reactions", "Adverse Reactions"),
)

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

GENERIC_TERMS: frozenset[str] = frozenset(
    {
        "adverse reaction",
        "injection",
        "infusion",
        "injury",
        "weight",
        "scan",
        "chemotherapy",
        "laboratory test",
        "blood pressure",
        "lipase",
        "amylase",
    }
)

POPULATION_ONLY_TERMS: frozenset[str] = frozenset(
    {
        "infant",
        "infants",
        "child",
        "children",
        "adolescent",
        "adolescents",
        "elderly",
        "geriatric",
        "pediatric",
        "paediatric",
        "adult",
        "adults",
        "neonate",
        "neonates",
        "pregnancy",
        "pregnant",
        "breast feeding",
        "lactation",
        "contraception",
        "fertility",
        "postmenopausal",
        "premenopausal",
        "smoker",
        "smokers",
        "male",
        "female",
        "healthy volunteer",
    }
)

DISEASE_SUFFIXES: tuple[str, ...] = (
    "cancer",
    "carcinoma",
    "lymphoma",
    "leukemia",
    "leukaemia",
    "myeloma",
    "sarcoma",
    "melanoma",
    "neuroblastoma",
    "hepatitis",
    "diabetes",
    "schizophrenia",
    "depression",
    "arthritis",
    "psoriasis",
    "asthma",
    "fibrosis",
    "epilepsy",
    "colitis",
    "obesity",
    "gout",
    "migraine",
)

_INDI_IGNORE_TERMS: frozenset[str] = frozenset(
    {
        "product used for unknown indication",
        "unknown",
        "prophylaxis",
        "treatment",
        "therapy",
        "disease",
        "pain",
        "infection",
        "bleeding",
        "haemorrhage",
        "hemorrhage",
    }
)

_CAUSAL_ADR_RE = re.compile(
    r"\b(can cause|may cause|caused|reported in|cases of|developed|worsening|"
    r"fatal|life[- ]threatening|serious including|adverse reaction[s]? (?:was|were|include))\b",
    re.IGNORECASE,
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


def _local_tag(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def extract_spl_indications(xml_text: str) -> str:
    """Extract HL7 SPL LOINC 34067-9 (Indications and Usage) plain text."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return ""
    parts: list[str] = []
    for elem in root.iter():
        if _local_tag(elem.tag) != "section":
            continue
        code_el = None
        for child in elem:
            if _local_tag(child.tag) == "code":
                code_el = child
                break
        if code_el is None:
            continue
        if (code_el.attrib.get("code") or "").strip() != "34067-9":
            continue
        text = " ".join(p.strip() for p in elem.itertext() if p and p.strip())
        cleaned = re.sub(r"\s+", " ", text).strip()
        if cleaned:
            parts.append(cleaned)
    return "\n\n".join(parts)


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


def _load_faers_indications_by_drug(
    *,
    drug_dir: pathlib.Path,
    indi_dir: pathlib.Path,
    cohort_meta: dict[str, dict[str, Any]],
    min_count: int = 5,
    min_share: float = 0.01,
) -> dict[str, set[str]]:
    """Build per-drug FAERS INDI term sets from PS/SS reports."""
    if not drug_dir.exists() or not indi_dir.exists():
        return {}
    drug_files = sorted(str(p).replace("\\", "/") for p in drug_dir.rglob("*.parquet"))
    indi_files = sorted(str(p).replace("\\", "/") for p in indi_dir.rglob("*.parquet"))
    if not drug_files or not indi_files:
        return {}

    alias_to_drug: dict[str, set[str]] = defaultdict(set)
    for drug_up, meta in cohort_meta.items():
        cands = {normalize_drug_text(drug_up)}
        brand = normalize_drug_text(str(meta.get("brand") or ""))
        if brand:
            cands.add(brand)
        # Include base salt-stripped tokens for single-ingredient drugs
        parts = [p.strip() for p in drug_up.split(";") if p.strip()]
        if len(parts) == 1:
            base = re.sub(
                r"\s+(HYDROCHLORIDE|MESYLATE|TOSYLATE|LACTATE|MALEATE|SODIUM|"
                r"FUMARATE|SULFATE|SULPHATE|CITRATE|TARTRATE|BESYLATE|ACETATE|"
                r"CAMSYLATE|PHOSPHATE|SUCCINATE|HCL)$",
                "",
                parts[0],
            ).strip()
            if len(base) >= 4:
                cands.add(normalize_drug_text(base))
        for c in cands:
            if c:
                alias_to_drug[c].add(drug_up)

    if not alias_to_drug:
        return {}

    d_quoted = ", ".join("'" + f.replace("'", "''") + "'" for f in drug_files)
    i_quoted = ", ".join("'" + f.replace("'", "''") + "'" for f in indi_files)
    con = duckdb.connect(":memory:")
    con.execute("CREATE TEMP TABLE target_aliases (alias TEXT, drug_up TEXT)")
    con.executemany(
        "INSERT INTO target_aliases VALUES (?, ?)",
        [(a, d) for a, ds in alias_to_drug.items() for d in ds],
    )
    rows = con.execute(
        f"""
        WITH d AS (
            SELECT DISTINCT primaryid,
                   UPPER(TRIM(COALESCE(NULLIF(prod_ai, ''), drugname, ''))) AS norm_nm
            FROM read_parquet([{d_quoted}], hive_partitioning=true, union_by_name=true)
            WHERE UPPER(TRIM(COALESCE(role_cod, ''))) IN ('PS', 'SS')
        ),
        matched AS (
            SELECT DISTINCT t.drug_up, d.primaryid
            FROM d
            JOIN target_aliases t ON d.norm_nm = t.alias
        ),
        totals AS (
            SELECT drug_up, COUNT(DISTINCT primaryid) AS total_cases
            FROM matched
            GROUP BY 1
        ),
        indi AS (
            SELECT primaryid, LOWER(TRIM(indi_pt)) AS indi_pt
            FROM read_parquet([{i_quoted}], hive_partitioning=true, union_by_name=true)
            WHERE indi_pt IS NOT NULL AND TRIM(indi_pt) <> ''
        )
        SELECT m.drug_up, i.indi_pt, COUNT(DISTINCT m.primaryid) AS cnt, t.total_cases
        FROM matched m
        JOIN indi i ON m.primaryid = i.primaryid
        JOIN totals t ON m.drug_up = t.drug_up
        GROUP BY 1, 2, 4
        HAVING COUNT(DISTINCT m.primaryid) >= ?
        """,
        [min_count],
    ).fetchall()
    con.close()

    out: dict[str, set[str]] = defaultdict(set)
    for drug_up, indi_pt, cnt, total_cases in rows:
        term = str(indi_pt or "").strip().lower()
        if not term or term in _INDI_IGNORE_TERMS or len(term) < 4:
            continue
        share = float(cnt) / float(total_cases) if total_cases else 0.0
        if share >= min_share:
            out[str(drug_up)].add(term)
    return dict(out)


def map_or_drop_generic_term(term: str, sentence: str, vocab: set[str]) -> str | None:
    """For the 11 generic terms, return a specific event ONLY if sentence states a change."""
    t = term.strip().lower()
    if t not in GENERIC_TERMS:
        return t
    s = (sentence or "").lower()
    candidates: list[str] = []
    if t == "weight":
        if re.search(
            r"\b(weight\s+(?:increase|increased|increases|gain|gained)|"
            r"(?:increase|increased|gain|gained)\s+(?:in\s+)?weight)\b",
            s,
        ):
            candidates.append("weight increased")
        elif re.search(
            r"\b(weight\s+(?:decrease|decreased|decreases|loss|lost)|"
            r"(?:decrease|decreased|loss|lost)\s+(?:in\s+)?weight)\b",
            s,
        ):
            candidates.append("weight decreased")
    elif t == "blood pressure":
        if re.search(
            r"\b(blood pressure\s+(?:increase|increased|increases|elevat\w*|high)|"
            r"(?:increas\w*|elevat\w*|high)\s+blood pressure|hypertension)\b",
            s,
        ):
            candidates.extend(["blood pressure increased", "hypertension"])
        elif re.search(
            r"\b(blood pressure\s+(?:decrease|decreased|decreases|drop\w*|low)|"
            r"(?:decreas\w*|drop\w*|low)\s+blood pressure|hypotension)\b",
            s,
        ):
            candidates.extend(["blood pressure decreased", "hypotension"])
    elif t == "lipase":
        if re.search(
            r"\b(lipase\s+(?:increase|increased|increases|elevat\w*|high)|"
            r"(?:increas\w*|elevat\w*|high)(?:\s+\w+){0,3}\s+lipase)\b",
            s,
        ):
            candidates.append("lipase increased")
        elif re.search(r"\b(lipase\s+(?:decrease|decreased|low)|decreased\s+lipase)\b", s):
            candidates.append("lipase decreased")
    elif t == "amylase":
        if re.search(
            r"\b(amylase\s+(?:increase|increased|increases|elevat\w*|high)|"
            r"(?:increas\w*|elevat\w*|high)(?:\s+\w+){0,3}\s+amylase)\b",
            s,
        ):
            candidates.append("amylase increased")
        elif re.search(r"\b(amylase\s+(?:decrease|decreased|low)|decreased\s+amylase)\b", s):
            candidates.append("amylase decreased")
    elif t == "injury":
        if re.search(r"\bdrug[- ]induced liver injury\b", s):
            candidates.append("drug-induced liver injury")
        if re.search(r"\b(liver injury|hepatic injury)\b", s):
            candidates.append("liver injury")
        if re.search(r"\b(acute kidney injury|kidney injury|renal injury)\b", s):
            candidates.extend(["acute kidney injury", "renal injury"])
    elif t == "infusion":
        if re.search(r"\binfusion[- ]related reaction[s]?\b|\binfusion reaction[s]?\b", s):
            candidates.append("infusion related reaction")
    elif t == "injection":
        if re.search(r"\binjection[- ]site reaction[s]?\b|\binjection reaction[s]?\b", s):
            candidates.append("injection site reaction")
    elif t == "laboratory test":
        if re.search(r"\blaboratory test[s]?\s+abnormal\b", s):
            candidates.append("laboratory test abnormal")
    # adverse reaction, scan, chemotherapy -> always drop (no specific ADR change)
    for cand in candidates:
        if cand in vocab:
            return cand
    return None


def _term_matches_indication(
    term: str,
    faers_indis: set[str],
    label_indication_text: str,
) -> bool:
    """Return True if term matches the drug's own indication (FAERS INDI or SPL 34067-9)."""
    t = term.strip().lower()
    if not t or t in _INDI_IGNORE_TERMS:
        return False
    if t in faers_indis:
        return True
    # Substring check against substantial FAERS indications (e.g. "colorectal cancer")
    for ind in faers_indis:
        if len(ind) >= 6 and (t == ind or (len(t.split()) >= 2 and t in ind)):
            return True
    if not label_indication_text:
        return False
    ind_low = label_indication_text.lower()
    # Ignore limitation clauses like "is not indicated for ..."
    cleaned_ind = re.sub(r"[^.]*\bnot indicated\b[^.]*\.", " ", ind_low)
    cleaned_ind = re.sub(r"limitations of use[^.]*\.", " ", cleaned_ind)
    if not re.search(rf"\b{re.escape(t)}\b", cleaned_ind):
        return False
    if len(t.split()) >= 2:
        return True
    if any(t.endswith(suf) for suf in DISEASE_SUFFIXES):
        return True
    return False


def is_trial_population_only(term: str, sentence: str) -> bool:
    """Return True if the term only describes the trial population/eligibility."""
    t = term.strip().lower()
    s = (sentence or "").strip()
    if t in POPULATION_ONLY_TERMS:
        return True
    if not s:
        return False
    esc = re.escape(t)
    pop_ctx = re.compile(
        rf"(?:patients?|subjects?|adults?|children|paediatric|pediatric|population|"
        rf"clinical trials?|study|studies|subgroup|evaluated in|enrolled)\s+"
        rf"(?:with|having|requiring|of|in)\s+(?:[a-z0-9\-/]+\s+){{0,5}}{esc}\b"
        rf"|\bin\s+(?:mild|moderate|severe)\s+{esc}\b"
        rf"|\badverse reactions?\s+in\s+(?:adults?|patients?|subjects?)\s+with\s+"
        rf"(?:[a-z0-9\-/]+\s+){{0,5}}{esc}\b",
        re.IGNORECASE,
    )
    if pop_ctx.search(s) and not _CAUSAL_ADR_RE.search(s):
        return True
    return False


def compute_window(label_date: str, approval_date: str) -> str:
    """Classify label_date relative to the drug's replay window."""
    if not label_date:
        return "after_window"
    rds = replay_dates(approval_date or "2016-01-01")
    if not rds:
        return "after_window"
    first_r = rds[0][:10]
    last_r = rds[-1][:10]
    ld = label_date[:10]
    if ld < first_r:
        return "before_first_replay"
    if ld <= last_r:
        return "in_window"
    return "after_window"


def _extract_changed_spans(sec: dict[str, Any]) -> list[str]:
    underlined = sec.get("underlined") or []
    spans: list[str] = []
    if isinstance(underlined, list):
        for u in underlined:
            txt = re.sub(r"\s+", " ", str(u or "")).strip()
            if len(txt) < 4 or txt.endswith(":"):
                continue
            spans.append(txt)
    if spans:
        return spans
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
    by_first_word: dict[str, list[Any]],
) -> list[str]:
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


def drop_nested_short_terms(
    rows: list[dict[str, str]],
) -> tuple[list[dict[str, str]], Counter[str]]:
    """For each (drug, label_date), drop shorter term sitting inside a longer one."""
    by_group: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    for r in rows:
        by_group[(r["drug"], r["label_date"])].append(r)

    kept: list[dict[str, str]] = []
    removed_by_split: Counter[str] = Counter()
    for grp_rows in by_group.values():
        terms = sorted({r["term"] for r in grp_rows}, key=len, reverse=True)
        shadowed: set[str] = set()
        for t_short in terms:
            pat = re.compile(rf"\b{re.escape(t_short)}\b")
            for t_long in terms:
                if len(t_long) > len(t_short) and pat.search(t_long):
                    shadowed.add(t_short)
                    break
        for r in grp_rows:
            if r["term"] in shadowed:
                removed_by_split[r["split"]] += 1
            else:
                kept.append(r)
    return kept, removed_by_split


def _check_term_on_safety_text(term: str, safety_text: str) -> bool:
    if not safety_text:
        return False
    low = safety_text.lower()
    for cand in [term, *expand_label_synonyms(term)]:
        c = cand.strip().lower()
        if c and re.search(rf"\b{re.escape(c)}\b", low):
            return True
    return False


def _load_cohort_meta(split_path: pathlib.Path) -> dict[str, dict[str, Any]]:
    if not split_path.exists():
        return {}
    raw = json.loads(split_path.read_text(encoding="utf-8"))
    dev_set = {str(x).upper() for x in raw.get("dev", [])}
    out: dict[str, dict[str, Any]] = {}
    for c in raw.get("cohort", []):
        ing = str(c.get("ingredient") or "").strip().upper()
        if not ing:
            continue
        out[ing] = {
            **c,
            "split": "dev" if ing in dev_set else "test",
        }
    return out


class _LabelVersionHelper:
    def __init__(self, cache_dir: pathlib.Path, enabled: bool = True) -> None:
        self.enabled = enabled
        self.client = DailyMedClient(cache_dir=cache_dir) if enabled else None
        self._history_cache: dict[str, list[dict[str, Any]]] = {}
        self._xml_cache: dict[tuple[str, Any], str] = {}
        self._safety_cache: dict[tuple[str, Any], str] = {}
        self._indi_cache: dict[tuple[str, Any], str] = {}

    def close(self) -> None:
        if self.client is not None:
            self.client.client.close()

    def _history(self, setid: str) -> list[dict[str, Any]]:
        if not self.enabled or not self.client or not setid:
            return []
        if setid not in self._history_cache:
            try:
                self._history_cache[setid] = self.client.setid_history(setid)
            except Exception:
                self._history_cache[setid] = []
        return self._history_cache[setid]

    def _fetch_xml(self, setid: str, spl_version: Any) -> str:
        if not self.enabled or not self.client or not setid or spl_version is None:
            return ""
        key = (setid, spl_version)
        if key not in self._xml_cache:
            try:
                self._xml_cache[key] = self.client._get_text(
                    f"spls/{setid}.xml", {"version": spl_version}
                )
            except Exception:
                self._xml_cache[key] = ""
        return self._xml_cache[key]

    def _version_strictly_before(self, setid: str, label_date: str) -> dict[str, Any] | None:
        best: dict[str, Any] | None = None
        best_sd = ""
        target = label_date[:10]
        for entry in self._history(setid):
            sd = str(entry.get("source_date") or "")[:10]
            if sd and sd < target and sd > best_sd:
                best_sd = sd
                best = entry
        return best

    def _latest_version(self, setid: str) -> dict[str, Any] | None:
        hist = [h for h in self._history(setid) if h.get("source_date")]
        if not hist:
            return None
        return max(hist, key=lambda h: str(h.get("source_date") or ""))

    def indications_text(self, setid: str, label_date: str) -> str:
        if not setid:
            return ""
        chosen = self._version_strictly_before(setid, label_date) or self._latest_version(setid)
        if chosen is None:
            return ""
        key = (setid, chosen.get("spl_version"))
        if key not in self._indi_cache:
            xml = self._fetch_xml(setid, chosen.get("spl_version"))
            self._indi_cache[key] = extract_spl_indications(xml) if xml else ""
        return self._indi_cache[key]

    def prior_label_status(self, setid: str, label_date: str, term: str) -> str:
        if not self.enabled or not setid or not label_date:
            return "unknown"
        prior = self._version_strictly_before(setid, label_date)
        if prior is None:
            return "unknown"
        key = (setid, prior.get("spl_version"))
        if key not in self._safety_cache:
            xml = self._fetch_xml(setid, prior.get("spl_version"))
            if not xml:
                return "unknown"
            try:
                secs = extract_spl_sections(xml)
            except ET.ParseError:
                return "unknown"
            self._safety_cache[key] = "\n\n".join(secs.values())
        safety_txt = self._safety_cache[key]
        if not safety_txt:
            return "unknown"
        return "yes" if _check_term_on_safety_text(term, safety_txt) else "no"


def rebuild_candidates_v3(
    *,
    srlc_details_path: pathlib.Path,
    reac_dir: pathlib.Path | None,
    out_csv: pathlib.Path,
    drug_dir: pathlib.Path | None = None,
    indi_dir: pathlib.Path | None = None,
    split_path: pathlib.Path | None = None,
    dailymed_cache_dir: pathlib.Path | None = None,
    min_pt_count: int = 10,
    vocab_override: set[str] | None = None,
    faers_indis_override: dict[str, set[str]] | None = None,
    label_indis_override: dict[str, str] | None = None,
    prior_status_override: dict[tuple[str, str, str], str] | None = None,
    use_dailymed: bool = True,
) -> dict[str, Any]:
    if vocab_override is not None:
        vocab = set(vocab_override)
    elif reac_dir is not None:
        vocab = _load_faers_pt_vocab(reac_dir, min_count=min_pt_count)
    else:
        raise ValueError("Provide either reac_dir or vocab_override")

    cohort_meta = _load_cohort_meta(split_path) if split_path else {}
    if faers_indis_override is not None:
        faers_indis = faers_indis_override
    elif drug_dir and indi_dir and cohort_meta:
        faers_indis = _load_faers_indications_by_drug(
            drug_dir=drug_dir, indi_dir=indi_dir, cohort_meta=cohort_meta
        )
    else:
        faers_indis = {}

    by_first_word: dict[str, list[Any]] = {}
    for term in sorted(vocab, key=len, reverse=True):
        tw = WORD_RE.findall(term)
        if tw:
            by_first_word.setdefault(tw[0], []).append((tw, term))

    raw = json.loads(srlc_details_path.read_text(encoding="utf-8"))
    # Step 0: raw matched candidates deduplicated by (drug, term) -> earliest label_date
    merged: dict[tuple[str, str], dict[str, str]] = {}
    for drug_rec in raw.get("drugs", []):
        drug = str(drug_rec.get("ingredient") or "").strip().upper()
        split = str(
            drug_rec.get("split") or (cohort_meta.get(drug) or {}).get("split") or ""
        ).strip().lower()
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

    base_rows = sorted(
        merged.values(),
        key=lambda r: (r["split"], r["drug"], r["label_date"], r["term"]),
    )
    removed: dict[str, Counter[str]] = {
        "generic_removed": Counter(),
        "generic_mapped": Counter(),
        "generic_map_deduped": Counter(),
        "indication": Counter(),
        "trial_population": Counter(),
        "nested_short_term": Counter(),
    }
    initial_by_split = Counter(r["split"] for r in base_rows)

    helper = _LabelVersionHelper(
        cache_dir=dailymed_cache_dir or (ROOT / "data" / "dailymed_cache"),
        enabled=use_dailymed,
    )
    try:
        # Filter 1: Generic terms (map ONLY if sentence states a change)
        after_generic: dict[tuple[str, str], dict[str, str]] = {}
        for r in base_rows:
            orig_t = r["term"]
            sp = r["split"]
            if orig_t in GENERIC_TERMS:
                mapped = map_or_drop_generic_term(orig_t, r["source_sentence"], vocab)
                if mapped is None:
                    removed["generic_removed"][sp] += 1
                    continue
                removed["generic_mapped"][sp] += 1
                r = {**r, "term": mapped}
            key = (r["drug"], r["term"])
            prev = after_generic.get(key)
            if prev is not None:
                if orig_t in GENERIC_TERMS:
                    removed["generic_map_deduped"][sp] += 1
                if r["label_date"] < prev["label_date"]:
                    after_generic[key] = r
            else:
                after_generic[key] = r

        # Filter 2: Drug's own indication (label 34067-9 + FAERS INDI)
        after_indi: list[dict[str, str]] = []
        for r in after_generic.values():
            drug = r["drug"]
            sp = r["split"]
            meta = cohort_meta.get(drug) or {}
            setid = str(meta.get("setid") or "")
            if label_indis_override is not None and drug in label_indis_override:
                ind_text = label_indis_override[drug]
            else:
                ind_text = helper.indications_text(setid, r["label_date"])
            if _term_matches_indication(r["term"], faers_indis.get(drug, set()), ind_text):
                removed["indication"][sp] += 1
                continue
            after_indi.append(r)

        # Filter 3: Trial-population-only descriptors
        after_pop: list[dict[str, str]] = []
        for r in after_indi:
            if is_trial_population_only(r["term"], r["source_sentence"]):
                removed["trial_population"][r["split"]] += 1
                continue
            after_pop.append(r)

        # Filter 4: Nested short-term dedup within same (drug, label_date)
        kept_rows, nested_rem = drop_nested_short_terms(after_pop)
        removed["nested_short_term"].update(nested_rem)

        # Enrich with already_on_prior_label and window; force status='pending'
        final_rows: list[dict[str, str]] = []
        for r in kept_rows:
            drug = r["drug"]
            meta = cohort_meta.get(drug) or {}
            setid = str(meta.get("setid") or "")
            app_dt = str(meta.get("approval_date") or "2016-01-01")
            if prior_status_override is not None:
                prior_st = prior_status_override.get((drug, r["term"], r["label_date"]), "unknown")
            else:
                prior_st = helper.prior_label_status(setid, r["label_date"], r["term"])
            win = compute_window(r["label_date"], app_dt)
            final_rows.append(
                {
                    **r,
                    "already_on_prior_label": prior_st,
                    "window": win,
                    "status": "pending",
                }
            )
    finally:
        helper.close()

    final_rows.sort(key=lambda r: (r["split"], r["drug"], r["label_date"], r["term"]))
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
    ]
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with out_csv.open("w", encoding="utf-8", newline="\n") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(final_rows)

    by_split = Counter(r["split"] for r in final_rows)
    by_section = Counter(r["section"] for r in final_rows)
    by_year = Counter(r["label_date"][:4] for r in final_rows if r["label_date"])
    by_drug = Counter(r["drug"] for r in final_rows)
    prior_by_split: dict[str, dict[str, int]] = {}
    window_by_split: dict[str, dict[str, int]] = {}
    for sp in sorted(set(by_split) | set(initial_by_split)):
        sp_rows = [r for r in final_rows if r["split"] == sp]
        prior_counts = Counter(r["already_on_prior_label"] for r in sp_rows)
        prior_by_split[sp] = dict(sorted(prior_counts.items()))
        window_by_split[sp] = dict(sorted(Counter(r["window"] for r in sp_rows).items()))

    return {
        "vocab_size": len(vocab),
        "initial_by_split": dict(sorted(initial_by_split.items())),
        "initial_total": sum(initial_by_split.values()),
        "removed_by_filter": {k: dict(sorted(v.items())) for k, v in removed.items()},
        "total_clean_rows": len(final_rows),
        "by_split": dict(sorted(by_split.items())),
        "by_section": dict(sorted(by_section.items())),
        "by_year": dict(sorted(by_year.items())),
        "by_drug": dict(sorted(by_drug.items())),
        "prior_by_split": prior_by_split,
        "window_by_split": window_by_split,
        "sample_20": random.Random(42).sample(final_rows, k=min(20, len(final_rows))),
        "out_csv": str(out_csv),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Rebuild SrLC candidate queue v3")
    parser.add_argument(
        "--out",
        default=str(ROOT / "data" / "srlc_candidate_queue_v3.csv"),
    )
    parser.add_argument("--skip-dailymed", action="store_true")
    parser.add_argument("--min-pt-count", type=int, default=10)
    args = parser.parse_args(argv)

    res = rebuild_candidates_v3(
        srlc_details_path=ROOT / "data" / "srlc_all_details.json",
        reac_dir=ROOT / "data" / "faers_parquet" / "reac",
        drug_dir=ROOT / "data" / "faers_parquet" / "drug",
        indi_dir=ROOT / "data" / "faers_parquet" / "indi",
        split_path=ROOT / "results" / "split.json",
        dailymed_cache_dir=ROOT / "data" / "dailymed_cache",
        out_csv=pathlib.Path(args.out),
        min_pt_count=args.min_pt_count,
        use_dailymed=not args.skip_dailymed,
    )
    print(f"FAERS REAC PT vocabulary (>={args.min_pt_count} reports): {res['vocab_size']}")
    print(f"Initial (drug, term) rows: {res['initial_total']} {res['initial_by_split']}")
    print("Filter removals / mappings by split:")
    for fname, counts in res["removed_by_filter"].items():
        print(f"  {fname}: {counts}")
    print(f"Final v3 pending rows: {res['total_clean_rows']} -> {res['out_csv']}")
    print(f"By split:   {res['by_split']}")
    print(f"By section: {res['by_section']}")
    print(f"By year:    {res['by_year']}")
    print(f"Prior label by split: {res['prior_by_split']}")
    print(f"Window by split:      {res['window_by_split']}")
    print(f"Drugs represented:    {len(res['by_drug'])}")
    print("\n--- 20 random v3 rows (seed=42) ---")
    for i, r in enumerate(res["sample_20"], start=1):
        print(
            f"{i:2d}. [{r['split']}|{r['window']}|prior={r['already_on_prior_label']}] "
            f"{r['drug']} | {r['term']} | {r['label_date']} | {r['section']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
