"""Human-reviewed RxNorm overrides for cohort drugs (brand names, salts, misspellings)."""

from __future__ import annotations

import csv
import pathlib


class RxNormOverrides:
    def __init__(self, path: str | pathlib.Path = "data/rxnorm_overrides.csv"):
        self.path = pathlib.Path(path)
        self.mapping: dict[str, str] = {}
        self.aliases: dict[str, list[str]] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        with self.path.open(newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                drug = (row.get("cohort_drug") or "").strip()
                rxcui = (row.get("rxcui") or "").strip()
                alias = (row.get("alias") or "").strip()
                if drug and rxcui:
                    self.mapping[drug.lower()] = rxcui
                if alias and rxcui:
                    self.mapping[alias.lower()] = rxcui
                if drug and alias:
                    self.aliases.setdefault(drug.lower(), []).append(alias.lower())

    def get(self, name: str) -> str | None:
        return self.mapping.get(name.strip().lower())

    def save_rows(self, rows: list[dict[str, str]]) -> pathlib.Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=["cohort_drug", "alias", "rxcui", "notes"])
            writer.writeheader()
            for r in rows:
                writer.writerow(
                    {
                        "cohort_drug": r.get("cohort_drug", ""),
                        "alias": r.get("alias", ""),
                        "rxcui": r.get("rxcui", ""),
                        "notes": r.get("notes", ""),
                    }
                )
        self._load()
        return self.path

    def example_csv(self) -> str:
        return "cohort_drug,alias,rxcui,notes\n"


__all__ = ["RxNormOverrides"]
