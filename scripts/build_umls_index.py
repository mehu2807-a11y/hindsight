"""Compile full UMLS Metathesaurus RRF tables into umls_pv.sqlite for sub-millisecond lookups."""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from hindsight.data.umls.loader import UmlsIndex, build_sqlite_index  # noqa: E402
from hindsight.settings import settings  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compile UMLS RRF release into umls_pv.sqlite")
    parser.add_argument(
        "--umls-dir",
        default=settings.umls_data_dir,
        help="Directory containing local licensed UMLS MRCONSO.RRF / MRREL.RRF / MRSTY.RRF",
    )
    parser.add_argument("--overwrite", action="store_true", help="Rebuild existing SQLite index")
    args = parser.parse_args(argv)
    if not args.umls_dir:
        parser.error("Set UMLS_DATA_DIR in .env or pass --umls-dir /path/to/umls/META")

    t0 = time.perf_counter()
    db_path = build_sqlite_index(args.umls_dir, overwrite=args.overwrite)
    elapsed = round(time.perf_counter() - t0, 2)
    idx = UmlsIndex.from_dir(args.umls_dir)

    cohort_path = ROOT / settings.data_dir / "cohort_2015_2016.json"
    cohort_stats = {"drugs": 0, "matched_rxcui": 0, "with_mechanism": 0}
    if cohort_path.exists():
        cohort = json.loads(cohort_path.read_text(encoding="utf-8"))
        cohort_stats["drugs"] = len(cohort)
        for c in cohort:
            ing = str(c.get("ingredient", ""))
            brand = str(c.get("brand", ""))
            if idx.rxnorm_cui(ing) or (brand and idx.rxnorm_cui(brand)):
                cohort_stats["matched_rxcui"] += 1
            if idx.drug_mechanisms(ing) or (brand and idx.drug_mechanisms(brand)):
                cohort_stats["with_mechanism"] += 1

    print(
        json.dumps(
            {
                "sqlite_index": str(db_path),
                "size_mb": round(db_path.stat().st_size / (1024 * 1024), 2),
                "build_seconds": elapsed,
                "cohort_coverage": cohort_stats,
                "sample_palbociclib_synonyms": idx.drug_synonyms("palbociclib")[:6],
                "sample_neutropenia_pt_synonyms": idx.pt_synonyms("neutropenia")[:6],
                "sample_atezolizumab_mech": idx.drug_mechanisms("atezolizumab")[:4],
            },
            indent=2,
        )
    )
    idx.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
