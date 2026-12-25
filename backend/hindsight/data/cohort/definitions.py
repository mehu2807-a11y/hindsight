"""Cohort drug list (novel FDA approvals 2015-2016) and replay dates."""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import random
import re
from dataclasses import dataclass
from typing import Any

from hindsight.core.http import build_http_client, request_with_retry
from hindsight.core.time import add_quarters, iter_quarters, next_quarter_end, parse_date


@dataclass(frozen=True)
class CohortDrug:
    drug_id: str
    ingredient: str
    brand: str
    application_number: str
    approval_date: str  # YYYY-MM-DD
    drug_class: str = ""
    setid: str = ""


def load_split(path: str | pathlib.Path = "results/split.json") -> dict[str, Any]:
    p = pathlib.Path(path)
    if not p.exists():
        return {"dev": [], "test": [], "seed": None}
    data = json.loads(p.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {"dev": [], "test": [], "seed": None}


def write_split(
    dev: list[str],
    test: list[str],
    seed: int,
    path: str | pathlib.Path = "results/split.json",
    cohort: list[dict[str, Any]] | None = None,
) -> None:
    p = pathlib.Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {"dev": dev, "test": test, "seed": seed}
    if cohort is not None:
        payload["cohort"] = cohort
    p.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def make_split(
    drugs: list[str], dev_frac: float = 0.3, seed: int = 42
) -> tuple[list[str], list[str]]:
    if not drugs:
        return [], []
    rng = random.Random(seed)
    shuffled = sorted(set(drugs))
    rng.shuffle(shuffled)
    n_dev = max(1, int(round(len(shuffled) * dev_frac)))
    if len(shuffled) > 1 and n_dev >= len(shuffled):
        n_dev = len(shuffled) - 1
    return sorted(shuffled[:n_dev]), sorted(shuffled[n_dev:])


def replay_dates(approval_date: str, end: str = "2019-12-31") -> list[str]:
    """Quarter ends from approval + 1 year through end inclusive."""
    start = parse_date(approval_date)
    one_year_later = add_quarters(start, 4)
    first_q = next_quarter_end(one_year_later)
    end_d = parse_date(end)
    return [d.isoformat() for d in iter_quarters(first_q, end_d)]


def fetch_fda_novel_approvals_2015_2016(api_key: str = "") -> list[CohortDrug]:
    """Fetch 2015-2016 original FDA NME/BLA approvals via openFDA Drugs@FDA."""
    base = "https://api.fda.gov/drug/drugsfda.json"
    query = (
        "submissions.submission_status_date:[20150101 TO 20161231] "
        "AND submissions.submission_type:ORIG "
        "AND submissions.submission_status:AP "
        "AND (application_number:NDA* OR application_number:BLA*)"
    )
    results: list[dict[str, Any]] = []
    with build_http_client(timeout=30.0) as client:
        skip = 0
        while True:
            params: dict[str, Any] = {"search": query, "limit": 100, "skip": skip}
            if api_key:
                params["api_key"] = api_key
            resp = request_with_retry(client, "GET", base, params=params)
            payload = resp.json()
            batch = payload.get("results", [])
            results.extend(batch)
            total = int(payload.get("meta", {}).get("results", {}).get("total", 0))
            if len(batch) < 100 or len(results) >= total:
                break
            skip += 100

    cohort: dict[str, CohortDrug] = {}
    for app in results:
        app_no = str(app.get("application_number", ""))
        for sub in app.get("submissions", []):
            if (
                sub.get("submission_type") == "ORIG"
                and sub.get("submission_status") == "AP"
                and "20150101" <= str(sub.get("submission_status_date", "")) <= "20161231"
            ):
                class_code = str(sub.get("submission_class_code") or "").upper()
                if not re.match(r"^TYPE 1(?:\b|/)", class_code):
                    continue
                prods = app.get("products", [])
                if not prods:
                    continue
                brand = str(prods[0].get("brand_name") or "").strip().upper()
                ings = [
                    str(ai.get("name") or "").strip().upper()
                    for ai in prods[0].get("active_ingredients", [])
                    if ai.get("name")
                ]
                ingredient = "; ".join(sorted(set(ings))) if ings else brand
                if not ingredient:
                    continue
                raw_dt = str(sub.get("submission_status_date"))
                iso_dt = dt.datetime.strptime(raw_dt, "%Y%m%d").date().isoformat()
                openfda = app.get("openfda", {})
                setids = openfda.get("spl_set_id", []) if isinstance(openfda, dict) else []
                pharm_cls = openfda.get("pharm_class_epc", []) if isinstance(openfda, dict) else []
                drug_id = f"Drug-{len(cohort) + 1:02d}"
                cohort.setdefault(
                    app_no,
                    CohortDrug(
                        drug_id=drug_id,
                        ingredient=ingredient,
                        brand=brand,
                        application_number=app_no,
                        approval_date=iso_dt,
                        drug_class=str(pharm_cls[0]) if pharm_cls else "",
                        setid=str(setids[0]) if setids else "",
                    ),
                )
                break
    ordered = sorted(cohort.values(), key=lambda c: (c.approval_date, c.ingredient))
    return [
        CohortDrug(
            drug_id=f"Drug-{idx:02d}",
            ingredient=c.ingredient,
            brand=c.brand,
            application_number=c.application_number,
            approval_date=c.approval_date,
            drug_class=c.drug_class,
            setid=c.setid,
        )
        for idx, c in enumerate(ordered, start=1)
    ]


def mask_drug_text(
    text: str, drug_name: str, drug_id: str, synonyms: list[str] | None = None
) -> str:
    """Replace drug name and synonyms with 'Drug-<id>' while keeping drug class (Arm M)."""
    out = text
    targets = [drug_name, *(synonyms or [])]
    for t in sorted({x.strip() for x in targets if x and x.strip()}, key=len, reverse=True):
        out = re.sub(re.escape(t), drug_id, out, flags=re.IGNORECASE)
    return out


__all__ = [
    "CohortDrug",
    "fetch_fda_novel_approvals_2015_2016",
    "load_split",
    "make_split",
    "mask_drug_text",
    "replay_dates",
    "write_split",
]
