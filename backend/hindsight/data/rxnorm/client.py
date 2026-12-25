"""RxNav REST client with disk caching, retries, RxClass lookup, and drug normalizer."""

from __future__ import annotations

import hashlib
import json
import pathlib
import threading
from typing import Any

from hindsight.core.http import build_http_client, request_with_retry
from hindsight.data.rxnorm.overrides import RxNormOverrides


class RxNavClient:
    def __init__(
        self,
        base_url: str = "https://rxnav.nlm.nih.gov/REST",
        cache_dir: str | pathlib.Path | None = None,
        max_concurrency: int = 4,
    ):
        self.base_url = base_url.rstrip("/")
        self.cache_dir = pathlib.Path(cache_dir) if cache_dir else pathlib.Path("data/rxnorm_cache")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.client = build_http_client(timeout=30.0)
        self._sem = threading.BoundedSemaphore(max(1, max_concurrency))

    def _cache_path(self, key: str) -> pathlib.Path:
        safe = hashlib.sha256(key.encode("utf-8")).hexdigest() + ".json"
        return self.cache_dir / safe

    def get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        cache = self._cache_path(path + json.dumps(params or {}, sort_keys=True))
        if cache.exists():
            loaded = json.loads(cache.read_text(encoding="utf-8"))
            return loaded if isinstance(loaded, dict) else {}
        url = f"{self.base_url}/{path.lstrip('/')}"
        with self._sem:
            resp = request_with_retry(self.client, "GET", url, params=params)
        data: dict[str, Any] = resp.json()
        cache.write_text(json.dumps(data), encoding="utf-8")
        return data

    def rxcui_from_name(self, name: str) -> str | None:
        data = self.get("rxcui.json", {"name": name, "search": "2"})
        group = data.get("idGroup", {})
        rxcuis = group.get("rxnormId", [])
        return str(rxcuis[0]) if rxcuis else None

    def approximate_term(self, term: str, max_entries: int = 10) -> list[dict[str, Any]]:
        data = self.get("approximateTerm.json", {"term": term, "maxEntries": str(max_entries)})
        cand = data.get("approximateTerm", {}).get("candidate", [])
        return cand if isinstance(cand, list) else []

    def ingredient_rxcui(self, rxcui: str) -> str | None:
        """Resolve a drug/product RxCUI to its IN/PIN ingredient RxCUI."""
        data = self.get(f"rxcui/{rxcui}/related.json", {"tty": "IN PIN"})
        groups = data.get("relatedGroup", {}).get("conceptGroup", [])
        for g in groups if isinstance(groups, list) else []:
            props = g.get("conceptProperties", [])
            if props:
                return str(props[0].get("rxcui"))
        return None

    def rxclass(self, rxcui: str) -> list[dict[str, Any]]:
        """Query RxClass ATC / EPC / MoA classes for an RxCUI."""
        data = self.get("rxclass/class/byRxcui.json", {"rxcui": rxcui})
        infos = data.get("rxclassDrugInfoList", {}).get("rxclassDrugInfo", [])
        if isinstance(infos, list) and infos:
            return infos
        # Fallback to allrelated concept properties
        rel = self.get(f"rxcui/{rxcui}/allrelated.json", {})
        props = rel.get("allRelatedGroup", {}).get("conceptGroup", [])
        return props if isinstance(props, list) else []

    def resolve_drug(
        self,
        prod_ai: str | None,
        drugname: str | None,
        overrides: RxNormOverrides | None = None,
    ) -> str | None:
        """Normalize FAERS drug entry: human overrides -> prod_ai -> drugname."""
        for candidate in (prod_ai, drugname):
            if not candidate:
                continue
            if overrides is not None:
                ov = overrides.get(candidate)
                if ov:
                    return ov
            rxcui = self.rxcui_from_name(candidate)
            if rxcui:
                return rxcui
            approx = self.approximate_term(candidate, max_entries=1)
            if approx and approx[0].get("rxcui"):
                return str(approx[0]["rxcui"])
        return None

    def build_mapping_report(
        self,
        cohort_drugs: list[dict[str, Any]],
        faers_drug_rows: list[dict[str, Any]],
        overrides: RxNormOverrides | None = None,
    ) -> list[dict[str, Any]]:
        """Produce human-reviewable mapping report of matched FAERS strings and counts."""
        from collections import Counter

        string_counts: Counter[tuple[str, str]] = Counter()
        for row in faers_drug_rows:
            pai = (row.get("prod_ai") or "").strip().upper()
            dn = (row.get("drugname") or "").strip().upper()
            if pai or dn:
                string_counts[(pai, dn)] += 1

        report: list[dict[str, Any]] = []
        for drug in cohort_drugs:
            canonical = str(drug.get("ingredient") or drug.get("name") or "").upper()
            brand = str(drug.get("brand") or "").upper()
            synonyms = {s.upper() for s in drug.get("synonyms", []) if s}
            if canonical:
                synonyms.add(canonical)
            if brand:
                synonyms.add(brand)

            matched_strings: dict[str, int] = {}
            total_matched = 0
            for (pai, dn), cnt in string_counts.items():
                if any(syn in pai or syn in dn for syn in synonyms):
                    label = pai or dn
                    matched_strings[label] = matched_strings.get(label, 0) + cnt
                    total_matched += cnt

            rxcui = overrides.get(canonical) if overrides else None
            report.append(
                {
                    "cohort_drug": canonical,
                    "brand": brand,
                    "rxcui": rxcui or "",
                    "matched_count": total_matched,
                    "matched_strings": matched_strings,
                }
            )
        return report

    def close(self) -> None:
        self.client.close()


__all__ = ["RxNavClient"]
