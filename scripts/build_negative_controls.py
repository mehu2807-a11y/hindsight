"""Build cohort negative-control pair inventory from cached labels + SrLC through 2026."""

from __future__ import annotations

import json
import pathlib
import sys
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from hindsight.data.cohort.definitions import load_split  # noqa: E402
from hindsight.data.srlc.extract import candidate_queue_path  # noqa: E402
from hindsight.eval.negative_controls import (  # noqa: E402
    build_negative_controls,
    collect_srlc_texts_through,
)


def _load_all_cached_label_texts(
    cache_dir: pathlib.Path, cohort: list[dict[str, Any]]
) -> dict[str, str]:
    buckets: dict[str, list[str]] = {}
    if not cache_dir.exists():
        return {}
    setid_to_drug = {
        str(c.get("setid") or "").lower(): str(c.get("ingredient") or "").upper()
        for c in cohort
        if c.get("setid") and c.get("ingredient")
    }
    for fp in cache_dir.iterdir():
        if fp.suffix == ".xml":
            txt = fp.read_text(encoding="utf-8", errors="ignore")
            low_name = fp.stem.lower()
            matched_drug = ""
            for sid, ing in setid_to_drug.items():
                if sid and sid in low_name:
                    matched_drug = ing
                    break
            if not matched_drug:
                low_txt = txt[:4000].lower()
                for c in cohort:
                    ing = str(c.get("ingredient") or "").upper()
                    brand = str(c.get("brand") or "").lower()
                    if ing and (ing.lower() in low_txt or (brand and brand in low_txt)):
                        matched_drug = ing
                        break
            if matched_drug and txt.strip():
                buckets.setdefault(matched_drug, []).append(txt)
        elif fp.suffix == ".json":
            try:
                payload: dict[str, Any] = json.loads(fp.read_text(encoding="utf-8"))
            except Exception:
                continue
            data = payload.get("data")
            if isinstance(data, dict) and data.get("drug"):
                drug = str(data["drug"]).upper()
                parts = [
                    str(v)
                    for v in (data.get("_content"), *((data.get("sections") or {}).values()))
                    if isinstance(v, str) and v.strip()
                ]
                if parts:
                    buckets.setdefault(drug, []).extend(parts)
    return {k: "\n".join(v) for k, v in buckets.items()}


def main() -> int:
    data_dir = ROOT / "data"
    results_dir = ROOT / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    split = load_split(results_dir / "split.json")
    cohort = split.get("cohort", [])
    srlc_texts = collect_srlc_texts_through(
        srlc_details_path=data_dir / "srlc_all_details.json",
        srlc_queue_path=candidate_queue_path(data_dir),
        max_year=2026,
    )
    label_texts = _load_all_cached_label_texts(data_dir / "dailymed_cache", cohort)
    # Candidate PT universe comes only from observed FAERS signals if available; never invent pairs
    obs_pairs: list[tuple[str, str]] = []
    ledger_dir = ROOT / "ledger"
    if ledger_dir.exists():
        for pf in sorted(ledger_dir.rglob("predictions.json")):
            try:
                pjson = json.loads(pf.read_text(encoding="utf-8"))
            except Exception:
                continue
            for item in pjson.get("predictions", []) or []:
                d_u = str(item.get("drug") or "").upper()
                ev_l = str(item.get("event") or "").lower()
                if d_u and ev_l:
                    obs_pairs.append((d_u, ev_l))
    neg = build_negative_controls(
        obs_pairs,
        label_texts,
        srlc_texts,
        require_label_text=True,
    )
    summary = {
        "status": "awaiting_full_label_versions_and_eval",
        "cohort_total": len(cohort),
        "drugs_with_srlc_through_2026": len(srlc_texts),
        "drugs_with_cached_dailymed_labels": len(label_texts),
        "candidate_pairs_checked": len(set(obs_pairs)),
        "negative_control_pairs_verified": len(neg),
        "negative_controls": neg,
        "false_alarm_rates": {
            "B1": None,
            "B3": None,
            "B3F": None,
            "B3FM": None,
        },
        "note": (
            "Only drugs with cached DailyMed label text are eligible; "
            "FARs remain null until B1/B3/B3F/B3FM evaluations run on the cohort."
        ),
    }
    out_path = results_dir / "negative_controls_summary.json"
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"Wrote {out_path} ({len(neg)} verified negative-control pairs)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
