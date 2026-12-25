"""DailyMed SPL version history client and HL7 SPL section extractor.

Uses DailyMed v2 REST API:
- ``/spls.json?drug_name=...`` to find SETIDs
- ``/spls/{setid}/history.json`` -> ``data.history`` for historical version publish dates
- ``/spls/{setid}.xml?version={spl_version}`` for exact historical SPL XML
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import pathlib
import re
import threading
import xml.etree.ElementTree as ET
from typing import Any

from hindsight.core.http import build_http_client, request_with_retry
from hindsight.core.time import parse_date

# HL7 SPL LOINC section codes for safety-relevant labeling sections
SECTION_CODES: dict[str, str] = {
    "34066-1": "Boxed Warning",
    "34070-3": "Contraindications",
    "43685-7": "Warnings and Precautions",
    "34071-1": "Warnings",
    "34072-9": "General Precautions",
    "34084-4": "Adverse Reactions",
}

_WHITESPACE_RE = re.compile(r"\s+")


def parse_dailymed_date(value: str | None) -> str | None:
    """Parse DailyMed published_date (e.g. 'Sep 25, 2026' or '2019-12-31') into ISO YYYY-MM-DD."""
    if not value:
        return None
    s = value.strip()
    for fmt in ("%Y-%m-%d", "%b %d, %Y", "%B %d, %Y", "%Y%m%d", "%m/%d/%Y"):
        try:
            return dt.datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _local_tag(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def extract_spl_sections(xml_text: str) -> dict[str, str]:
    """Extract Boxed Warning, Contraindications, Warnings/Precautions, Adverse Reactions text."""
    root = ET.fromstring(xml_text)
    sections: dict[str, list[str]] = {
        "Boxed Warning": [],
        "Contraindications": [],
        "Warnings and Precautions": [],
        "Adverse Reactions": [],
    }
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
        code = (code_el.attrib.get("code") or "").strip()
        if code not in SECTION_CODES:
            continue
        canonical_section = SECTION_CODES[code]
        if canonical_section in ("Warnings", "General Precautions"):
            canonical_section = "Warnings and Precautions"
        text = " ".join(part.strip() for part in elem.itertext() if part and part.strip())
        cleaned = _WHITESPACE_RE.sub(" ", text).strip()
        if cleaned:
            sections[canonical_section].append(cleaned)

    return {k: "\n\n".join(v) for k, v in sections.items() if v}


class DailyMedClient:
    def __init__(
        self,
        base_url: str = "https://dailymed.nlm.nih.gov/dailymed/services/v2",
        cache_dir: str | pathlib.Path = "data/dailymed_cache",
        max_concurrency: int = 4,
    ):
        self.base_url = base_url.rstrip("/")
        self.cache_dir = pathlib.Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.client = build_http_client(timeout=30.0)
        self._sem = threading.BoundedSemaphore(max(1, max_concurrency))

    def _cache_file(self, key: str, ext: str) -> pathlib.Path:
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        return self.cache_dir / f"{digest}.{ext}"

    def _get_json(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        cache_key = f"{path}?{json.dumps(params or {}, sort_keys=True)}"
        cfile = self._cache_file(cache_key, "json")
        if cfile.exists():
            loaded = json.loads(cfile.read_text(encoding="utf-8"))
            return loaded if isinstance(loaded, dict) else {}
        url = f"{self.base_url}/{path.lstrip('/')}"
        with self._sem:
            resp = request_with_retry(self.client, "GET", url, params=params)
        data: dict[str, Any] = resp.json()
        cfile.write_text(json.dumps(data), encoding="utf-8")
        return data

    def _get_text(self, path: str, params: dict[str, Any] | None = None) -> str:
        cache_key = f"{path}?{json.dumps(params or {}, sort_keys=True)}"
        cfile = self._cache_file(cache_key, "xml")
        if cfile.exists():
            return cfile.read_text(encoding="utf-8")
        url = f"{self.base_url}/{path.lstrip('/')}"
        with self._sem:
            resp = request_with_retry(self.client, "GET", url, params=params)
        cfile.write_text(resp.text, encoding="utf-8")
        return resp.text

    def search_setids(self, drug_name: str, page_size: int = 20) -> list[dict[str, Any]]:
        data = self._get_json("spls.json", {"drug_name": drug_name, "pagesize": page_size})
        items = data.get("data", [])
        return items if isinstance(items, list) else []

    def setid_history(self, setid: str) -> list[dict[str, Any]]:
        data = self._get_json(f"spls/{setid}/history.json")
        inner = data.get("data", {})
        if isinstance(inner, dict) and "history" in inner:
            raw_hist = inner.get("history", [])
        else:
            # Support legacy/test shapes if encountered
            raw_hist = data.get("spl_versions", {}).get("spl_version", [])
        normalized: list[dict[str, Any]] = []
        for entry in raw_hist if isinstance(raw_hist, list) else []:
            iso_date = parse_dailymed_date(
                entry.get("published_date") or entry.get("effective_time")
            )
            normalized.append(
                {
                    "spl_version": entry.get("spl_version"),
                    "published_date": entry.get("published_date"),
                    "source_date": iso_date,
                }
            )
        return normalized

    def latest_on_or_before(self, setid: str, on_or_before: str) -> dict[str, Any] | None:
        cutoff = parse_date(on_or_before)
        versions = self.setid_history(setid)
        best: dict[str, Any] | None = None
        best_date: dt.date | None = None
        for v in versions:
            sd = v.get("source_date")
            if not sd:
                continue
            v_date = parse_date(sd)
            if v_date <= cutoff:
                if (
                    best_date is None
                    or v_date > best_date
                    or (
                        v_date == best_date
                        and int(v.get("spl_version") or 0)
                        > int((best or {}).get("spl_version") or 0)
                    )
                ):
                    best = v
                    best_date = v_date
        return best

    def fetch_spl_xml(self, setid: str, version: str | int) -> str:
        return self._get_text(f"spls/{setid}.xml", {"version": str(version)})

    def fetch_label_as_of(
        self, drug_name: str, as_of: str, setid: str | None = None
    ) -> dict[str, Any] | None:
        """Fetch latest label sections published on or before as_of, or None if unavailable."""
        chosen_setid = setid
        if not chosen_setid:
            candidates = self.search_setids(drug_name)
            if not candidates:
                return None
            chosen_setid = str(candidates[0].get("setid") or "")
        if not chosen_setid:
            return None

        best = self.latest_on_or_before(chosen_setid, as_of)
        if not best or not best.get("spl_version"):
            return None
        xml_text = self.fetch_spl_xml(chosen_setid, best["spl_version"])
        sections = extract_spl_sections(xml_text)
        combined = "\n\n".join(f"[{sec}]\n{txt}" for sec, txt in sections.items())
        return {
            "source_id": f"dailymed:{chosen_setid}:v{best['spl_version']}",
            "setid": chosen_setid,
            "spl_version": best["spl_version"],
            "source_date": best["source_date"],
            "sections": sections,
            "_content": combined,
        }

    def close(self) -> None:
        self.client.close()


__all__ = ["DailyMedClient", "SECTION_CODES", "extract_spl_sections", "parse_dailymed_date"]
