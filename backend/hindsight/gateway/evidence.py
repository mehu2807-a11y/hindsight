"""Evidence store queries."""

from __future__ import annotations

from typing import Any

from hindsight.gateway.time_lock import TimeLockGateway


def get_evidence(gw: TimeLockGateway, evidence_id: str) -> dict[str, Any] | None:
    return gw.get_evidence(evidence_id)


def get_evidence_bundle(gw: TimeLockGateway, evidence_ids: list[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for eid in evidence_ids:
        if not eid or eid in seen:
            continue
        seen.add(eid)
        ev = gw.get_evidence(eid)
        if ev is not None:
            out.append(ev)
    return out


__all__ = ["get_evidence", "get_evidence_bundle"]
