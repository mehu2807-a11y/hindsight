"""make reproduce-eval: regenerate every evaluation table and EVIDENCE.md from cached outputs."""

from __future__ import annotations

import json
import pathlib
import sys
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from hindsight.eval.metrics import write_evidence_md  # noqa: E402
from hindsight.settings import settings  # noqa: E402


def main() -> int:
    results_root = ROOT / settings.results_dir
    manifest_path = results_root / "manifest.json"
    if not manifest_path.exists():
        print("make reproduce-eval: no results/manifest.json found; run make eval first.")
        return 1

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    protocol_id = str(manifest.get("protocol_id", "hindsight_v1"))
    proto_dir = results_root / protocol_id
    rebuilt_arms: dict[str, dict[str, Any]] = {}
    if proto_dir.exists():
        for arm_dir in sorted(proto_dir.iterdir()):
            mfile = arm_dir / "metrics.json"
            if arm_dir.is_dir() and mfile.exists():
                rebuilt_arms[arm_dir.name] = json.loads(mfile.read_text(encoding="utf-8"))

    if not rebuilt_arms and isinstance(manifest.get("arms"), dict):
        rebuilt_arms = manifest["arms"]

    scal_path = results_root / "scalability.json"
    scal = json.loads(scal_path.read_text(encoding="utf-8")) if scal_path.exists() else None
    write_evidence_md(
        ROOT / "EVIDENCE.md",
        results_by_arm=rebuilt_arms,
        manifest=manifest,
        baseline_repro=manifest.get("baseline_reproduction"),
        injection_summary=manifest.get("injection_defense"),
        scalability=scal,
    )
    print(f"make reproduce-eval: regenerated EVIDENCE.md from {len(rebuilt_arms)} arms.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
