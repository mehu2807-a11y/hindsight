"""Run the 50-attempt adversarial Leak Hunter suite and write results/leak_hunter.json."""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from hindsight.eval.leak_hunter import run_leak_hunter  # noqa: E402


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        report = run_leak_hunter(pathlib.Path(td))
    out_path = ROOT / "results" / "leak_hunter.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(
        f"Leak Hunter: {report['blocked']}/{report['total_attempts']} blocked, "
        f"{report['succeeded']} succeeded -> {out_path}"
    )
    if report["succeeded"] > 0:
        for a in report["attempts"]:
            if a["outcome"] == "succeeded":
                print(f"  LEAKED #{a['attempt_id']} [{a['vector']}]: {a['detail']}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
