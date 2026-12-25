"""Fast batch marginal precomputation for all (drug, event) pairs at one as_of date T.

Precomputes N, drug marginals (a + b), event marginals (a + c), and pair counts (a)
in one pass over deduplicated as-of cases so scoring the entire cohort at one T
completes in well under 60 seconds.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Any

from hindsight.data.faers.normalize import normalize_drug_text, normalize_pt
from hindsight.stats.disproportionality import compute_all_stats


def _case_drugs(
    drug_rows: list[dict[str, Any]],
    valid_pids: set[int],
    roles: tuple[str, ...],
    aliases: dict[str, set[str]] | None = None,
) -> dict[int, set[str]]:
    """Map primaryid -> set of canonical drug keys matching role_cod."""
    role_set = {r.upper() for r in roles}
    by_pid: dict[int, set[str]] = defaultdict(set)
    alias_lookup: dict[str, str] = {}
    alias_patterns: list[tuple[re.Pattern[str], str]] = []
    if aliases:
        for canon, syns in aliases.items():
            c_up = canon.upper()
            alias_lookup[c_up] = c_up
            for s in syns:
                s_up = s.strip().upper()
                if s_up:
                    alias_lookup[s_up] = c_up
        for k in sorted(alias_lookup, key=len, reverse=True):
            alias_patterns.append((re.compile(rf"\b{re.escape(k)}\b"), alias_lookup[k]))

    for row in drug_rows:
        pid = row.get("primaryid")
        if pid is None or int(pid) not in valid_pids:
            continue
        role = str(row.get("role_cod") or "").upper()
        if role not in role_set:
            continue
        pai = normalize_drug_text(row.get("prod_ai"))
        dn = normalize_drug_text(row.get("drugname"))
        matched: str | None = None
        for cand in (pai, dn):
            if not cand:
                continue
            if cand in alias_lookup:
                matched = alias_lookup[cand]
                break
            for pat, canon in alias_patterns:
                if pat.search(cand):
                    matched = canon
                    break
            if matched:
                break
        key = matched or pai or dn
        if key:
            by_pid[int(pid)].add(key)
    return by_pid


def _case_events(reac_rows: list[dict[str, Any]], valid_pids: set[int]) -> dict[int, set[str]]:
    by_pid: dict[int, set[str]] = defaultdict(set)
    for row in reac_rows:
        pid = row.get("primaryid")
        if pid is None or int(pid) not in valid_pids:
            continue
        pt = normalize_pt(row.get("pt"))
        if pt:
            by_pid[int(pid)].add(pt)
    return by_pid


def compute_cohort_signals_with_context(
    as_of: str,
    cases: list[dict[str, Any]],
    drug_rows: list[dict[str, Any]],
    reac_rows: list[dict[str, Any]],
    cohort_drugs: list[str],
    roles: tuple[str, ...] = ("PS", "SS"),
    aliases: dict[str, set[str]] | None = None,
    min_a: int = 1,
    precomputed_marginals: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute cohort signals plus marginals and primaryid drug/event maps in one pass."""
    valid_pids = {int(c["primaryid"]) for c in cases if c.get("primaryid") is not None}
    n_total = len(valid_pids)
    pre_n = int((precomputed_marginals or {}).get("n_total") or 0)
    if pre_n > n_total:
        n_total = pre_n
    if n_total == 0:
        return {
            "signals_by_drug": {d.upper(): [] for d in cohort_drugs},
            "drug_marginals": {},
            "event_marginals": {},
            "total_as_of_cases": 0,
            "drugs_by_pid": {},
            "events_by_pid": {},
        }

    drugs_by_pid = _case_drugs(drug_rows, valid_pids, roles=roles, aliases=aliases)
    events_by_pid = _case_events(reac_rows, valid_pids)

    drug_marginals: Counter[str] = Counter()
    event_marginals: Counter[str] = Counter()
    pair_counts: dict[str, Counter[str]] = defaultdict(Counter)
    cohort_set = {d.upper() for d in cohort_drugs}

    for pid in valid_pids:
        ds = drugs_by_pid.get(pid, set())
        es = events_by_pid.get(pid, set())
        for d in ds:
            drug_marginals[d] += 1
        for e in es:
            event_marginals[e] += 1
        for d in ds & cohort_set:
            pc = pair_counts[d]
            for e in es:
                pc[e] += 1

    if precomputed_marginals:
        for dk, dv in (precomputed_marginals.get("drug_marginals") or {}).items():
            dk_u = str(dk).upper()
            drug_marginals[dk_u] = max(drug_marginals[dk_u], int(dv))
        for ek, ev_v in (precomputed_marginals.get("event_marginals") or {}).items():
            ek_l = str(ek).lower()
            event_marginals[ek_l] = max(event_marginals[ek_l], int(ev_v))

    out: dict[str, list[dict[str, Any]]] = {}
    for d in cohort_drugs:
        d_up = d.upper()
        n_drug = drug_marginals[d_up]
        signals: list[dict[str, Any]] = []
        for ev, a in pair_counts.get(d_up, Counter()).items():
            if a < min_a:
                continue
            n_ev = event_marginals[ev]
            b = max(0, n_drug - a)
            c = max(0, n_ev - a)
            d_cell = max(0, n_total - a - b - c)
            signals.append(
                compute_all_stats(drug=d_up, event=ev, as_of=as_of, a=a, b=b, c=c, d=d_cell)
            )
        signals.sort(
            key=lambda s: (
                s.get("ic025") if s.get("ic025") is not None else -999.0,
                s["counts"]["a"],
            ),
            reverse=True,
        )
        out[d_up] = signals
    return {
        "signals_by_drug": out,
        "drug_marginals": dict(drug_marginals),
        "event_marginals": dict(event_marginals),
        "total_as_of_cases": n_total,
        "drugs_by_pid": drugs_by_pid,
        "events_by_pid": events_by_pid,
    }


def compute_cohort_signals(
    as_of: str,
    cases: list[dict[str, Any]],
    drug_rows: list[dict[str, Any]],
    reac_rows: list[dict[str, Any]],
    cohort_drugs: list[str],
    roles: tuple[str, ...] = ("PS", "SS"),
    aliases: dict[str, set[str]] | None = None,
    min_a: int = 1,
) -> dict[str, list[dict[str, Any]]]:
    """Compute disproportionality stats for all (D, E) pairs of cohort_drugs at date T."""
    res = compute_cohort_signals_with_context(
        as_of=as_of,
        cases=cases,
        drug_rows=drug_rows,
        reac_rows=reac_rows,
        cohort_drugs=cohort_drugs,
        roles=roles,
        aliases=aliases,
        min_a=min_a,
    )
    sigs: dict[str, list[dict[str, Any]]] = res["signals_by_drug"]
    return sigs


__all__ = ["compute_cohort_signals", "compute_cohort_signals_with_context"]
