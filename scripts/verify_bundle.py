"""make verify-bundle: offline re-verification of a downloaded evidence bundle zip."""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from hindsight.eval.bundle import verify_evidence_bundle  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify a Hindsight evidence bundle zip offline")
    parser.add_argument("bundle", nargs="?", default="", help="Path to evidence_bundle_<id>.zip")
    parser.add_argument(
        "--ledger-merkle-root",
        default="",
        help="Optional sealed ledger Merkle root to verify the dossier inclusion proof against",
    )
    args = parser.parse_args(argv)

    bundle_path = pathlib.Path(args.bundle) if args.bundle else None
    if not bundle_path or not bundle_path.exists():
        # Auto-pick first zip in results/bundles if omitted
        candidates = sorted((ROOT / "results").rglob("*bundle*.zip"))
        if not candidates:
            print("verify-bundle: provide path to a downloaded evidence bundle zip.")
            return 1
        bundle_path = candidates[0]

    res = verify_evidence_bundle(
        bundle_path,
        expected_merkle_root=args.ledger_merkle_root or None,
    )
    print(json.dumps(res, indent=2))
    return 0 if res.get("valid") else 1


if __name__ == "__main__":
    raise SystemExit(main())
