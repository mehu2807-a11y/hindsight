"""Claims-check & synthetic-data ban in CI (Lessons 9 & 13).

1. Every claim tagged ``[manifest:<dot.path>=<value>]`` in README.md, JUDGES.md,
   and docs/devpost.md must match the corresponding field in results/manifest.json.
2. Fails if any file under results/ or ledger/ references a ``synthetic_`` source.
3. Optional ``--report-untagged`` lists numeric tokens without manifest tags for review.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
CLAIM_DOCS = [ROOT / "README.md", ROOT / "JUDGES.md", ROOT / "docs" / "devpost.md"]
CLAIM_TAG_RE = re.compile(r"\[manifest:([a-zA-Z0-9_.-]+)=([^\]]+)\]")
NUM_RE = re.compile(r"\b\d+(?:\.\d+)?%?\b")


def _resolve_dotpath(obj: dict[str, Any], dotpath: str) -> Any:
    cur: Any = obj
    for part in dotpath.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def check_synthetic_ban(base_dirs: list[pathlib.Path] | None = None) -> list[str]:
    errors: list[str] = []
    targets = base_dirs if base_dirs is not None else [ROOT / "results", ROOT / "ledger"]
    for d in targets:
        if not d.exists():
            continue
        for p in d.rglob("*"):
            if not p.is_file() or p.suffix not in (".json", ".csv", ".md", ".txt", ".parquet"):
                continue
            if "synthetic_" in p.name.lower():
                errors.append(f"forbidden synthetic_ filename in production path: {p}")
                continue
            if p.suffix != ".parquet":
                txt = p.read_text(encoding="utf-8", errors="ignore")
                if "synthetic_" in txt:
                    errors.append(f"forbidden 'synthetic_' reference inside {p}")
    return errors


def check_claims(
    manifest_path: pathlib.Path | None = None, docs: list[pathlib.Path] | None = None
) -> list[str]:
    mpath = manifest_path or (ROOT / "results" / "manifest.json")
    if not mpath.exists():
        return []
    raw_manifest = mpath.read_text(encoding="utf-8")
    manifest = json.loads(raw_manifest)
    errors: list[str] = []
    if "fake-deterministic" in raw_manifest:
        errors.append(
            f"{mpath.name}: forbidden 'fake-deterministic' model found in manifest"
        )
    if manifest.get("status") == "partial":
        errors.append(
            f"{mpath.name}: manifest status is 'partial'; headline metrics cannot be claimed "
            "from an incomplete evaluation run"
        )
    if manifest.get("status") == "invalid":
        errors.append(
            f"{mpath.name}: manifest status is 'invalid'; headline metrics cannot be claimed "
            "from an invalid evaluation run"
        )
    if manifest.get("status") == "placeholder":
        return errors
    invalid_arms = sorted(
        str(arm_name)
        for arm_name, arm_data in (manifest.get("arms") or {}).items()
        if isinstance(arm_data, dict) and arm_data.get("arm_valid") is False
    )
    if invalid_arms:
        errors.append(
            f"{mpath.name}: arm(s) {', '.join(invalid_arms)} have arm_valid=false; "
            "headline metrics cannot be published"
        )
    for doc in docs or CLAIM_DOCS:
        if not doc.exists():
            continue
        content = doc.read_text(encoding="utf-8")
        for m in CLAIM_TAG_RE.finditer(content):
            dotpath, claimed = m.group(1), m.group(2).strip()
            actual = _resolve_dotpath(manifest, dotpath)
            if actual is None:
                errors.append(f"{doc.name}: manifest key '{dotpath}' not found")
            elif str(actual) != claimed:
                errors.append(
                    f"{doc.name}: claim '{dotpath}={claimed}' != manifest value '{actual}'"
                )
    return errors


def report_untagged_numbers(docs: list[pathlib.Path] | None = None) -> list[str]:
    notes: list[str] = []
    for doc in docs or CLAIM_DOCS:
        if not doc.exists():
            continue
        for lineno, line in enumerate(doc.read_text(encoding="utf-8").splitlines(), start=1):
            stripped = CLAIM_TAG_RE.sub("", line)
            hits = NUM_RE.findall(stripped)
            if hits:
                notes.append(f"{doc.name}:{lineno}: {', '.join(hits)}")
    return notes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--report-untagged",
        action="store_true",
        help="Print numeric tokens not wrapped in [manifest:...] tags (advisory).",
    )
    args = parser.parse_args(argv)

    ban_errors = check_synthetic_ban()
    claim_errors = check_claims()
    all_errors = ban_errors + claim_errors
    if all_errors:
        for e in all_errors:
            print(f"claims-check ERROR: {e}")
        return 1
    print("claims-check: passed (zero synthetic_ leakage; all manifest claims match).")
    if args.report_untagged:
        notes = report_untagged_numbers()
        print(f"claims-check advisory: {len(notes)} lines contain untagged numeric tokens.")
        for line in notes:
            print(f"  {line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
