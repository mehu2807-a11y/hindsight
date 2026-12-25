"""Token-minimizing evidence aliases and compact JSON serializers for agent prompts.

Short prompt-local aliases (``E1``, ``E2``, ...) replace 64-character SHA-256 hex
strings inside LLM prompts and outputs, then expand deterministically back to the
exact full SHA-256 ``evidence_id`` BEFORE the Verifier runs. The Verifier, evidence
store, dossiers, and exported zip bundles always operate on full SHA-256 IDs.
"""

from __future__ import annotations

import json
from typing import Any


class EvidenceAliasTable:
    """Deterministic bijective mapping between short ``E#`` tags and full SHA-256 IDs."""

    def __init__(self) -> None:
        self._eid_to_alias: dict[str, str] = {}
        self._alias_to_eid: dict[str, str] = {}

    def alias(self, eid: str) -> str:
        clean = str(eid or "").strip()
        if not clean:
            return ""
        if clean in self._eid_to_alias:
            return self._eid_to_alias[clean]
        if clean in self._alias_to_eid:
            return clean
        tag = f"E{len(self._eid_to_alias) + 1}"
        self._eid_to_alias[clean] = tag
        self._alias_to_eid[tag] = clean
        return tag

    def alias_list(self, eids: list[str] | tuple[str, ...] | None) -> list[str]:
        if not eids:
            return []
        return [t for t in (self.alias(str(x)) for x in eids if x) if t]

    def expand(self, tag: str) -> str:
        clean = str(tag or "").strip()
        return self._alias_to_eid.get(clean, clean)

    def expand_structure(self, obj: Any) -> Any:
        """Recursively expand ``evidence_id`` and ``evidence_ids`` fields back to SHA-256."""
        if isinstance(obj, list):
            return [self.expand_structure(x) for x in obj]
        if isinstance(obj, dict):
            out: dict[str, Any] = {}
            for k, v in obj.items():
                if k == "evidence_id" and isinstance(v, str):
                    out[k] = self.expand(v)
                elif k == "evidence_ids" and isinstance(v, list):
                    out[k] = [self.expand(str(x)) for x in v]
                else:
                    out[k] = self.expand_structure(v)
            return out
        return obj

    def __bool__(self) -> bool:
        return True

    def __len__(self) -> int:
        return len(self._eid_to_alias)


def _r3(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        return round(float(val), 3)
    except (TypeError, ValueError):
        return None


def compact_json(obj: Any) -> str:
    """Serialize compactly without extra whitespace or Python repr overhead."""
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False, default=str)


def compact_stats(stats: dict[str, Any] | None, aliases: EvidenceAliasTable | None = None) -> str:
    if not stats:
        return "{}"
    cnt = stats.get("counts") or {}
    raw_eid = stats.get("evidence_id") or ""
    e_tag = aliases.alias(str(raw_eid)) if (aliases and raw_eid) else str(raw_eid)
    d: dict[str, Any] = {
        "a": cnt.get("a"),
        "b": cnt.get("b"),
        "c": cnt.get("c"),
        "prr": _r3(stats.get("prr")),
        "ror": _r3(stats.get("ror")),
        "chi2": _r3(stats.get("chi2")),
        "ic": _r3(stats.get("ic")),
        "ic025": _r3(stats.get("ic025")),
        "ev": bool(stats.get("evans_signal")),
        "ics": bool(stats.get("ic_signal")),
    }
    if e_tag:
        d["e"] = e_tag
    return compact_json({k: v for k, v in d.items() if v is not None})


def compact_features(
    feat: dict[str, Any] | None, aliases: EvidenceAliasTable | None = None
) -> str:
    if not feat:
        return "{}"
    raw_eid = feat.get("evidence_id") or ""
    e_tag = aliases.alias(str(raw_eid)) if (aliases and raw_eid) else str(raw_eid)
    q_cnts = feat.get("quarterly_counts") or []
    q_tail = [
        [
            str(q.get("quarter", "")),
            int(str(q["a"] if q.get("a") is not None else (q.get("count") or 0))),
        ]
        for q in q_cnts[-4:]
        if isinstance(q, dict)
    ]
    co_top = [
        [str(c.get("drug", ""))[:20], int(c.get("count", 0)), _r3(c.get("prr_for_event"))]
        for c in (feat.get("top_co_suspects") or [])[:3]
        if isinstance(c, dict)
    ]
    ind_ov = feat.get("indication_overlap") or {}
    ind_val = _r3(ind_ov.get("share") if isinstance(ind_ov, dict) else ind_ov)
    dup = feat.get("duplicate_clusters") or {}
    dup_val = dup.get("share") if isinstance(dup, dict) else dup
    d: dict[str, Any] = {
        "n": feat.get("case_count"),
        "ind_ovlp": ind_val,
        "dup": _r3(dup_val),
        "spike": bool(feat.get("spike_flag") or (feat.get("timeseries") or {}).get("spike")),
        "cls_srlc": len(feat.get("class_srlc_hits") or []),
        "co": co_top,
        "q4": q_tail,
    }
    if feat.get("serious_outcomes_share") is not None:
        d["ser"] = _r3(feat.get("serious_outcomes_share"))
    rep = feat.get("reporter_mix") or feat.get("by_reporter")
    if isinstance(rep, dict) and rep:
        d["rep"] = {str(k): _r3(v) for k, v in list(rep.items())[:4]}
    rpsr = feat.get("report_source_mix")
    if isinstance(rpsr, dict) and rpsr:
        d["src"] = {str(k): _r3(v) for k, v in list(rpsr.items())[:3]}
    if e_tag:
        d["e"] = e_tag
    return compact_json({k: v for k, v in d.items() if v not in (None, [], {})})


def compact_label(lbl: dict[str, Any] | None, aliases: EvidenceAliasTable | None = None) -> str:
    if not lbl:
        return "{}"
    eids = list(lbl.get("evidence_ids") or [])
    d: dict[str, Any] = {
        "st": lbl.get("status", "UNKNOWN"),
        "sec": lbl.get("section", ""),
        "q": str(lbl.get("quote", ""))[:180],
        "e": aliases.alias_list(eids) if aliases else eids,
    }
    return compact_json({k: v for k, v in d.items() if v not in ("", [], None)})


def compact_lit(lit: dict[str, Any] | None, aliases: EvidenceAliasTable | None = None) -> str:
    if not lit:
        return "{}"
    ev_rows = []
    for item in (lit.get("evidence") or [])[:5]:
        if not isinstance(item, dict):
            continue
        raw_eid = str(item.get("evidence_id") or "")
        ev_rows.append(
            {
                "pmid": item.get("pmid"),
                "cls": item.get("classification"),
                "q": str(item.get("quote", ""))[:160],
                "e": aliases.alias(raw_eid) if (aliases and raw_eid) else raw_eid,
            }
        )
    return compact_json({"ev": ev_rows, "sum": str(lit.get("summary", ""))[:220]})


def compact_mech(mech: dict[str, Any] | None, aliases: EvidenceAliasTable | None = None) -> str:
    if not mech:
        return "{}"
    eids = list(mech.get("evidence_ids") or [])
    return compact_json(
        {
            "p": mech.get("plausibility", "unknown"),
            "why": str(mech.get("rationale", ""))[:200],
            "q": str(mech.get("quote", ""))[:160],
            "e": aliases.alias_list(eids) if aliases else eids,
        }
    )


def compact_objections(
    objs: list[dict[str, Any]] | None, aliases: EvidenceAliasTable | None = None
) -> str:
    rows = []
    for o in objs or []:
        if not isinstance(o, dict):
            continue
        eids = list(o.get("evidence_ids") or [])
        rows.append(
            {
                "t": o.get("type"),
                "s": o.get("severity"),
                "d": str(o.get("description", ""))[:180],
                "e": aliases.alias_list(eids) if aliases else eids,
            }
        )
    return compact_json(rows)


def compact_rebuttals(
    rebs: list[dict[str, Any]] | None, aliases: EvidenceAliasTable | None = None
) -> str:
    rows = []
    for r in rebs or []:
        if not isinstance(r, dict):
            continue
        eids = list(r.get("evidence_ids") or [])
        rows.append(
            {
                "t": r.get("objection_type"),
                "r": str(r.get("rebuttal", ""))[:180],
                "e": aliases.alias_list(eids) if aliases else eids,
            }
        )
    return compact_json(rows)


def slim_json_schema(schema: dict[str, Any] | None) -> dict[str, Any] | None:
    """Strip redundant JSON Schema metadata (titles, verbose defaults) to reduce prompt tokens."""
    if not schema:
        return schema

    def _strip(node: Any) -> Any:
        if isinstance(node, list):
            return [_strip(x) for x in node]
        if isinstance(node, dict):
            return {
                k: _strip(v)
                for k, v in node.items()
                if k not in ("title", "default", "examples")
            }
        return node

    result = _strip(schema)
    return result if isinstance(result, dict) else schema


__all__ = [
    "EvidenceAliasTable",
    "compact_json",
    "compact_stats",
    "compact_features",
    "compact_label",
    "compact_lit",
    "compact_mech",
    "compact_objections",
    "compact_rebuttals",
    "slim_json_schema",
]
