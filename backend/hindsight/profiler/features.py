"""Case features for a (drug, event, T): reporter mix, co-suspects with PRR,
indication overlap, duplicate-like clusters (identical PT set), serious outcomes,
source mix, spike flag, and class-level SrLC check.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from hindsight.data.faers.normalize import normalize_drug_text, normalize_pt
from hindsight.stats.disproportionality import prr
from hindsight.stats.timeseries import poisson_cusum_spike, series_from_cases


def age_band(age: str | None) -> str:
    if age is None:
        return "unknown"
    try:
        a = float(str(age).strip())
    except ValueError:
        return "unknown"
    if a < 18:
        return "<18"
    if a < 65:
        return "18-64"
    return "65+"


def compute(
    drug: str,
    event: str,
    as_of: str,
    cases: list[dict[str, Any]],
    drugs_by_case: dict[int, list[dict[str, Any]]],
    indications_by_case: dict[int, list[dict[str, Any]]],
    sources_by_case: dict[int, list[dict[str, Any]]],
    outcomes_by_case: dict[int, list[dict[str, Any]]] | None = None,
    reactions_by_case: dict[int, list[dict[str, Any]]] | None = None,
    drug_marginals: dict[str, int] | None = None,
    event_total_cases: int | None = None,
    total_as_of_cases: int | None = None,
    co_suspect_event_counts: dict[str, int] | None = None,
    class_srlc_items: list[dict[str, Any]] | None = None,
    target_drug_aliases: set[str] | None = None,
    event_synonyms: list[str] | None = None,
) -> dict[str, Any]:
    """Compute deterministic case-level profiler features for (drug, event, T)."""
    reporter_mix: Counter[str] = Counter()
    country_mix: Counter[str] = Counter()
    sex_mix: Counter[str] = Counter()
    age_mix: Counter[str] = Counter()
    outcomes: Counter[str] = Counter()
    co_suspects: Counter[str] = Counter()
    indication_overlap_count = 0
    dup_keys: Counter[tuple[Any, ...]] = Counter()
    source_mix: Counter[str] = Counter()

    drug_norm = (normalize_drug_text(drug) or drug).upper()
    drug_alias_set = {drug_norm, *(a.upper() for a in (target_drug_aliases or set()))}
    event_norm = (normalize_pt(event) or event).lower()
    event_syn_set = {event_norm, *(s.strip().lower() for s in (event_synonyms or []) if s.strip())}
    outc_map = outcomes_by_case or {}
    reac_map = reactions_by_case or {}

    for case in cases:
        cid_raw = case.get("caseid")
        if cid_raw is None:
            continue
        cid = int(cid_raw)
        reporter_mix[str(case.get("occp_cod") or case.get("rept_cod") or "unknown")] += 1
        country_mix[str(case.get("occr_country") or "unknown")] += 1
        sex_mix[str(case.get("sex") or "unknown")] += 1
        age_mix[age_band(case.get("age"))] += 1

        for o in outc_map.get(cid, []):
            code = o.get("outc_cod")
            if code:
                outcomes[str(code)] += 1

        seen_co: set[str] = set()
        for d in drugs_by_case.get(cid, []):
            if d.get("role_cod") not in ("PS", "SS"):
                continue
            cand = normalize_drug_text(d.get("prod_ai") or d.get("drugname"))
            if cand and cand not in drug_alias_set and cand not in seen_co:
                co_suspects[cand] += 1
                seen_co.add(cand)

        for ind in indications_by_case.get(cid, []):
            ipt = normalize_pt(ind.get("indi_pt") or ind.get("indi_drug"))
            if ipt and (
                ipt in event_syn_set
                or any(es in ipt or ipt in es for es in event_syn_set)
            ):
                indication_overlap_count += 1
                break

        pt_set = tuple(
            sorted(
                {p for r in reac_map.get(cid, []) for p in [normalize_pt(r.get("pt"))] if p}
                or [event_norm]
            )
        )
        dup_keys[
            (
                case.get("age"),
                case.get("sex"),
                case.get("event_dt"),
                case.get("occr_country"),
                pt_set,
            )
        ] += 1

        for s in sources_by_case.get(cid, []):
            source_mix[str(s.get("rpsr_cod") or "unknown")] += 1

    total = len(cases)
    dup_clusters = sum(1 for v in dup_keys.values() if v > 1)
    q_series = series_from_cases(cases, as_of=as_of)
    spike_flag = poisson_cusum_spike([int(q["a"]) for q in q_series])

    top_co: list[dict[str, Any]] = []
    for co_drug, co_count in co_suspects.most_common(10):
        co_prr: float | None = None
        if drug_marginals is not None and event_total_cases is not None and total_as_of_cases:
            co_a = (co_suspect_event_counts or {}).get(co_drug, co_count)
            n_co = drug_marginals.get(co_drug, co_a)
            co_b = max(0, n_co - co_a)
            co_c = max(0, event_total_cases - co_a)
            co_d = max(0, total_as_of_cases - co_a - co_b - co_c)
            co_prr = prr(co_a, co_b, co_c, co_d)["prr"]
        top_co.append({"drug": co_drug, "count": co_count, "prr_for_event": co_prr})

    srlc_list = class_srlc_items or []
    return {
        "drug": drug_norm,
        "event": event_norm,
        "as_of": as_of,
        "case_count": total,
        "reporter_type_mix": dict(reporter_mix),
        "country_mix": dict(country_mix),
        "sex_mix": dict(sex_mix),
        "age_band_mix": dict(age_mix),
        "serious_outcomes": dict(outcomes),
        "top_co_suspects": top_co,
        "indication_overlap": (indication_overlap_count / total) if total else 0.0,
        "duplicate_clusters": dup_clusters,
        "spike_flag": spike_flag,
        "quarterly_counts": q_series,
        "source_mix": dict(source_mix),
        "class_srlc_exists": bool(srlc_list),
        "class_srlc_details": srlc_list,
    }


__all__ = ["compute", "age_band"]
