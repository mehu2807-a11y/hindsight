"""Read-only view of the committed development pilot (results/pilot_v2).

The pilot has no human-approved reference set, so accuracy fields in its metrics files
(sensitivity, precision, false alarms) are structurally zero. They are deliberately NOT
exposed here: only decisions, workload, cost, and latency are reported.
"""

from __future__ import annotations

import csv
import json
import pathlib
from collections import Counter
from typing import Any

PILOT_REL = pathlib.PurePosixPath("pilot_v2") / "hindsight_v1"
ARM_LABELS = {
    "B1": "Statistics only (IC025)",
    "B3": "Multi-agent team",
    "B3F": "Multi-agent team + binding tests",
    "B3F_RAND": "Multi-agent team + random tests (control)",
}
DEFAULT_ARM = "B3F"
NOTE = (
    "Development pilot, not an accuracy result: no human-approved reference set exists yet, "
    "so sensitivity, precision, and lead time have not been measured."
)
_METRIC_FIELDS = (
    "n_replays",
    "n_dossiers",
    "total_cost_usd",
    "cost_per_dossier_usd",
    "latency_p50_s",
    "latency_p95_s",
    "tests_per_dossier",
    "verifier_rejections",
)


def _num(raw: str | None) -> float | None:
    try:
        return float(raw) if raw else None
    except ValueError:
        return None


def _read_items(path: pathlib.Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def load_pilot(results_dir: pathlib.Path) -> dict[str, Any]:
    """Join per-arm pilot decisions on (drug, event, as_of)."""
    root = results_dir / PILOT_REL
    arms: list[dict[str, Any]] = []
    joined: dict[tuple[str, str, str], dict[str, Any]] = {}
    for arm, label in ARM_LABELS.items():
        items = _read_items(root / arm / "items.csv")
        metrics_path = root / arm / "metrics.json"
        if not items or not metrics_path.exists():
            continue
        metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
        arms.append(
            {
                "arm": arm,
                "label": label,
                "signals": len(items),
                "decisions": dict(Counter(it["decision"] for it in items)),
                **{k: metrics.get(k) for k in _METRIC_FIELDS},
            }
        )
        for it in items:
            row = joined.setdefault(
                (it["drug"], it["as_of"], it["event"]),
                {
                    "drug": it["drug"],
                    "event": it["event"],
                    "as_of": it["as_of"],
                    "ic025": _num(it.get("ic025")),
                    "prr": _num(it.get("prr")),
                    "a": _num(it.get("a")),
                    "decisions": {},
                    "confidence": {},
                },
            )
            row["decisions"][arm] = it["decision"]
            row["confidence"][arm] = it["confidence"]

    manifest_path = results_dir / "pilot_v2" / "manifest.json"
    manifest = (
        json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    )
    return {
        "available": bool(arms),
        "note": NOTE,
        "split": manifest.get("split"),
        "generated_at": manifest.get("generated_at"),
        "served_models": manifest.get("served_models", []),
        "config_sha256": manifest.get("config_sha256"),
        "source": "results/pilot_v2",
        "arms": arms,
        "items": [joined[k] for k in sorted(joined)],
    }


def pilot_signals_for_drug(results_dir: pathlib.Path, drug: str) -> dict[str, list[dict[str, Any]]]:
    """Pilot decisions for one drug by as_of date, in the timeline signal shape."""
    out: dict[str, list[dict[str, Any]]] = {}
    for it in _read_items(results_dir / PILOT_REL / DEFAULT_ARM / "items.csv"):
        if it["drug"].upper() != drug.upper():
            continue
        out.setdefault(it["as_of"], []).append(
            {
                "dossier_id": None,
                "event": it["event"],
                "decision": it["decision"],
                "confidence": it["confidence"],
                "ic025": _num(it.get("ic025")),
                "prr": _num(it.get("prr")),
                "a": _num(it.get("a")),
                "evidence_count": int(_num(it.get("evidence_count")) or 0),
            }
        )
    return out


__all__ = ["load_pilot", "pilot_signals_for_drug"]
