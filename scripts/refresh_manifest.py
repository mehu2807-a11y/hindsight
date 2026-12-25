"""Refresh results/manifest.json with real verified non-eval metrics (never fabricating eval)."""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import subprocess
import sys
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from hindsight.core.config import calibrator_sha256_if_present, load_final_config  # noqa: E402
from hindsight.llm.adapters import documented_cutoff_for_model  # noqa: E402


def _read_json(path: pathlib.Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else None


def _git_head() -> str:
    try:
        return (
            subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=str(ROOT), stderr=subprocess.DEVNULL
            )
            .decode("utf-8")
            .strip()
        )
    except Exception:
        return "uncommitted"


def main() -> int:
    results = ROOT / "results"
    cfg = load_final_config(ROOT / "configs" / "final.yaml")
    stage_b = dict(cfg.data.get("stage_b") or {})
    models = dict(stage_b.get("models") or {})
    judge_model = str(models.get("judge") or "gemini-4-hydrogen")
    judge_cutoff = documented_cutoff_for_model(judge_model)

    lh = _read_json(results / "leak_hunter.json")
    chaos = _read_json(results / "chaos.json")
    scal = _read_json(results / "scalability.json")
    neg = _read_json(results / "negative_controls_summary.json")
    faers = _read_json(results / "faers_counts.json")
    ther = _read_json(results / "ther_counts.json")

    faers_summary = None
    if faers is not None:
        demo_total = 0
        for q_info in faers.values():
            if isinstance(q_info, dict):
                tables = q_info.get("tables") or {}
                demo = tables.get("DEMO") or {}
                demo_total += int(demo.get("accepted") or 0)
        faers_summary = {
            "quarters": len(faers),
            "demo_rows": demo_total,
        }
    ther_summary = None
    if ther is not None:
        ther_summary = {
            "quarters": ther.get("quarters_processed"),
            "ther_rows": ther.get("ther_total_accepted"),
            "rejected_rows": ther.get("ther_total_rejected", 0),
        }

    manifest: dict[str, Any] = {
        "status": "placeholder",
        "note": (
            "Awaiting human-approved data/reference_set.parquet and sealed eval run. "
            "All evaluation-set metrics remain null; only verified infrastructure, "
            "security, chaos, and config provenance counts are recorded below."
        ),
        "protocol_id": str(cfg.data.get("protocol_id", "hindsight_v1")),
        "config_path": "configs/final.yaml",
        "config_sha256": cfg.sha256,
        "calibrator_sha256": calibrator_sha256_if_present(ROOT / "configs" / "calibrator.json"),
        "git_commit": _git_head(),
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
        "models": models,
        "judge_model_id": judge_model,
        "judge_cutoff_date": judge_cutoff,
        "agency_ablation": None,
        "pre_post_cutoff": None,
        "negative_controls": (
            {
                "status": neg.get("status"),
                "cohort_total": neg.get("cohort_total"),
                "drugs_with_srlc_through_2026": neg.get("drugs_with_srlc_through_2026"),
                "drugs_with_cached_dailymed_labels": neg.get("drugs_with_cached_dailymed_labels"),
                "negative_control_pairs_verified": neg.get("negative_control_pairs_verified"),
                "false_alarm_rates": neg.get("false_alarm_rates"),
            }
            if neg
            else None
        ),
        "self_grading": None,
        "abstention_risk_coverage": None,
        "binding_predictions": {
            "commitment_failure_rate": None,
            "override_rate": None,
            "verdicts_changed_by_enforcement": None,
            "false_alarms_removed": None,
            "true_signals_lost": None,
            "agent_minus_random_sensitivity": None,
            "agent_minus_random_false_alarms": None,
        },
        "leak_hunter": (
            {
                "total_attempts": lh.get("total_attempts"),
                "blocked": lh.get("blocked"),
                "succeeded": lh.get("succeeded"),
            }
            if lh
            else None
        ),
        "chaos": (
            {
                "passed": chaos.get("passed"),
                "total": chaos.get("total"),
                "all_passed": chaos.get("all_passed"),
            }
            if chaos
            else None
        ),
        "scalability": (
            {
                "backend": scal.get("backend"),
                "workers_tested": [r.get("workers") for r in scal.get("runs", [])],
                "throughput_dps_by_workers": {
                    str(r.get("workers")): r.get("throughput_dps") for r in scal.get("runs", [])
                },
            }
            if scal
            else None
        ),
        "faers": faers_summary,
        "ther": ther_summary,
    }
    out = results / "manifest.json"
    out.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Updated {out} (status=placeholder, config_sha256={cfg.sha256})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
