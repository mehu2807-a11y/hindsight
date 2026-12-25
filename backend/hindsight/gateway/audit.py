"""Audit log queries."""

from __future__ import annotations

from typing import Any

from hindsight.gateway.time_lock import TimeLockGateway


def audit_entries(gw: TimeLockGateway, run_id: str) -> list[dict[str, Any]]:
    return gw.audit_for_run(run_id)


def time_lock_receipt(gw: TimeLockGateway, run_id: str) -> dict[str, Any]:
    """Summarize total items returned and dropped as future-dated for a run."""
    entries = gw.audit_for_run(run_id)
    dropped = sum(int(e.get("items_dropped") or 0) for e in entries)
    returned = sum(int(e.get("items_returned") or 0) for e in entries)
    reasons = [str(e.get("reason")) for e in entries if e.get("items_dropped") and e.get("reason")]
    return {
        "run_id": run_id,
        "gateway_calls": len(entries),
        "items_returned": returned,
        "dropped_future": dropped,
        "reasons": reasons,
    }


__all__ = ["audit_entries", "time_lock_receipt"]
