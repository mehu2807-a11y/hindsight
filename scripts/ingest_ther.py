"""Incremental FAERS THER ingestion across already-downloaded quarterly zip archives."""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
import time
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from hindsight.data.faers.parse import ingest_faers_zip  # noqa: E402

_QUARTER_RE = re.compile(r"(20\d{2}[qQ][1-4])")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ingest FAERS THER table to Parquet")
    parser.add_argument("--raw-dir", default=str(ROOT / "data" / "faers_raw"))
    parser.add_argument("--parquet-root", default=str(ROOT / "data" / "faers_parquet"))
    parser.add_argument("--out-json", default=str(ROOT / "results" / "ther_counts.json"))
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument(
        "--include-drug",
        action="store_true",
        help="Also re-ingest DRUG table to populate dechal/rechal columns",
    )
    args = parser.parse_args(argv)

    raw_dir = pathlib.Path(args.raw_dir)
    pq_root = pathlib.Path(args.parquet_root)
    zips = sorted(raw_dir.glob("*.zip"))
    tables: tuple[str, ...] = ("THER", "DRUG") if args.include_drug else ("THER",)

    t0 = time.perf_counter()
    total_accepted = 0
    total_rejected = 0
    quarters: list[dict[str, Any]] = []
    for zp in zips:
        m = _QUARTER_RE.search(zp.name)
        if not m:
            continue
        quarter = m.group(1).upper()
        ther_out = pq_root / "ther" / f"quarter={quarter}" / "part.parquet"
        if ther_out.exists() and not args.overwrite and not args.include_drug:
            continue
        res = ingest_faers_zip(zp, quarter, pq_root, tables=tables)
        st = res["tables"].get("THER", {"accepted": 0, "rejected": 0})
        total_accepted += int(st["accepted"])
        total_rejected += int(st["rejected"])
        quarters.append({"quarter": quarter, **res["tables"]})
        print(f"ingested {quarter}: THER accepted={st['accepted']} rejected={st['rejected']}")

    summary = {
        "tables": list(tables),
        "zips_found": len(zips),
        "quarters_processed": len(quarters),
        "ther_total_accepted": total_accepted,
        "ther_total_rejected": total_rejected,
        "elapsed_s": round(time.perf_counter() - t0, 2),
    }
    out_p = pathlib.Path(args.out_json)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print("THER_INGEST_SUMMARY=" + json.dumps(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
