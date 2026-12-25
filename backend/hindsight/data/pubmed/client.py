"""NCBI E-utilities esearch/efetch client with edat <= T time-lock parsing."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import pathlib
import threading
import time
import xml.etree.ElementTree as ET
from typing import Any

from hindsight.core.http import build_http_client, request_with_retry

_MONTH_MAP: dict[str, int] = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}


def _parse_xml_date(node: ET.Element | None) -> str | None:
    if node is None:
        return None
    y_txt = (node.findtext("Year") or "").strip()
    m_txt = (node.findtext("Month") or "1").strip()
    d_txt = (node.findtext("Day") or "1").strip()
    if not y_txt.isdigit():
        return None
    year = int(y_txt)
    if m_txt.isdigit():
        month = int(m_txt)
    else:
        month = _MONTH_MAP.get(m_txt[:3].lower(), 1)
    day = int(d_txt) if d_txt.isdigit() else 1
    try:
        return dt.date(
            year, max(1, min(12, month)), max(1, min(28, day)) if day > 28 else max(1, day)
        ).isoformat()
    except ValueError:
        try:
            return dt.date(year, max(1, min(12, month)), 1).isoformat()
        except ValueError:
            return None


def parse_pubmed_xml(xml_text: str) -> list[dict[str, Any]]:
    """Parse PubMed efetch XML into structured records with Entrez date (edat / source_date)."""
    root = ET.fromstring(xml_text)
    records: list[dict[str, Any]] = []
    for art in root.findall(".//PubmedArticle"):
        pmid = (art.findtext("./MedlineCitation/PMID") or "").strip()
        if not pmid:
            continue
        title_el = art.find("./MedlineCitation/Article/ArticleTitle")
        title = "".join(title_el.itertext()).strip() if title_el is not None else ""
        abs_parts: list[str] = []
        for ab in art.findall("./MedlineCitation/Article/Abstract/AbstractText"):
            label = ab.attrib.get("Label")
            txt = "".join(ab.itertext()).strip()
            if txt:
                abs_parts.append(f"{label}: {txt}" if label else txt)
        abstract = "\n".join(abs_parts)

        # Entrez date (edat) is the date the record entered PubMed
        edat: str | None = None
        for pub_dt in art.findall("./PubmedData/History/PubMedPubDate"):
            if pub_dt.attrib.get("PubStatus") == "entrez":
                edat = _parse_xml_date(pub_dt)
                break
        if edat is None:
            edat = _parse_xml_date(art.find("./MedlineCitation/DateCompleted"))

        pub_date = _parse_xml_date(
            art.find("./MedlineCitation/Article/Journal/JournalIssue/PubDate")
        )
        records.append(
            {
                "pmid": pmid,
                "source_id": f"pmid:{pmid}",
                "edat": edat,
                "source_date": edat,
                "pub_date": pub_date,
                "title": title,
                "abstract": abstract,
                "_content": f"PMID:{pmid}\nTitle: {title}\nAbstract: {abstract}",
            }
        )
    return records


class PubMedClient:
    def __init__(
        self,
        base_url: str = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils",
        api_key: str | None = None,
        cache_dir: str | pathlib.Path = "data/pubmed_cache",
        max_concurrency: int = 3,
    ):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.cache_dir = pathlib.Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.client = build_http_client(timeout=30.0)
        self._sem = threading.BoundedSemaphore(max(1, max_concurrency))
        self._min_interval = 0.12 if api_key else 0.35
        self._last_req = 0.0
        self._lock = threading.Lock()

    def _throttle(self) -> None:
        with self._lock:
            now = time.monotonic()
            wait = self._min_interval - (now - self._last_req)
            if wait > 0:
                time.sleep(wait)
            self._last_req = time.monotonic()

    def _cache_path(self, key: str, ext: str) -> pathlib.Path:
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        return self.cache_dir / f"{digest}.{ext}"

    def esearch(self, term: str, maxdate: str, retmax: int = 50) -> list[str]:
        """Return PMIDs added on or before maxdate using datetype=edat."""
        maxdate_fmt = maxdate.replace("-", "/")
        cache_key = f"esearch:{term}|{maxdate_fmt}|{retmax}"
        cpath = self._cache_path(cache_key, "json")
        if cpath.exists():
            loaded = json.loads(cpath.read_text(encoding="utf-8"))
            return [str(x) for x in loaded] if isinstance(loaded, list) else []

        params: dict[str, Any] = {
            "db": "pubmed",
            "term": term,
            "datetype": "edat",
            "mindate": "1900/01/01",
            "maxdate": maxdate_fmt,
            "retmax": retmax,
            "retmode": "json",
        }
        if self.api_key:
            params["api_key"] = self.api_key
        with self._sem:
            self._throttle()
            resp = request_with_retry(
                self.client, "GET", f"{self.base_url}/esearch.fcgi", params=params
            )
        data = resp.json()
        idlist = data.get("esearchresult", {}).get("idlist", [])
        out = [str(p) for p in idlist]
        cpath.write_text(json.dumps(out), encoding="utf-8")
        return out

    def efetch(self, pmids: list[str]) -> list[dict[str, Any]]:
        if not pmids:
            return []
        joined = ",".join(sorted(set(pmids)))
        cache_key = f"efetch:{joined}"
        cpath = self._cache_path(cache_key, "json")
        if cpath.exists():
            loaded = json.loads(cpath.read_text(encoding="utf-8"))
            return [x for x in loaded if isinstance(x, dict)] if isinstance(loaded, list) else []

        params: dict[str, Any] = {
            "db": "pubmed",
            "id": joined,
            "retmode": "xml",
        }
        if self.api_key:
            params["api_key"] = self.api_key
        with self._sem:
            self._throttle()
            resp = request_with_retry(
                self.client, "GET", f"{self.base_url}/efetch.fcgi", params=params
            )
        records = parse_pubmed_xml(resp.text)
        cpath.write_text(json.dumps(records), encoding="utf-8")
        return records

    def search_and_fetch(self, term: str, maxdate: str, retmax: int = 20) -> list[dict[str, Any]]:
        pmids = self.esearch(term=term, maxdate=maxdate, retmax=retmax)
        return self.efetch(pmids)

    def close(self) -> None:
        self.client.close()


__all__ = ["PubMedClient", "parse_pubmed_xml"]
