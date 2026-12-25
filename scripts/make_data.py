"""make data: discover & download FAERS quarters (2012Q4+), build Parquet/DuckDB as-of views,
fetch 2015-2016 FDA novel drug cohort, and export SrLC candidate review queue.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from hindsight.data.cohort.definitions import (  # noqa: E402
    fetch_fda_novel_approvals_2015_2016,
    load_split,
    make_split,
    write_split,
)
from hindsight.data.faers.asof import AsOfViews  # noqa: E402
from hindsight.data.faers.download import (  # noqa: E402
    KNOWN_QUARTERS,
    discover_faers_quarters,
    download_quarter,
    file_entry,
    write_manifest,
)
from hindsight.data.faers.parse import ingest_faers_zip  # noqa: E402
from hindsight.data.srlc.extract import (  # noqa: E402
    SlrcEntry,
    SrLCCollector,
    candidate_queue_path,
    export_candidate_queue,
    import_srlc_csv,
)
from hindsight.data.umls.loader import build_sqlite_index  # noqa: E402
from hindsight.settings import settings  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Download and ingest FAERS, cohort, and SrLC data")
    parser.add_argument("--data-dir", default=str(ROOT / settings.data_dir))
    parser.add_argument(
        "--quarters", nargs="*", default=[], help="Specific quarters e.g. 2018Q1 2018Q2"
    )
    parser.add_argument(
        "--max-quarters", type=int, default=0, help="Limit number of quarters (0 = all)"
    )
    parser.add_argument(
        "--workers", type=int, default=4, help="Parallel download workers (default: 4)"
    )
    parser.add_argument("--skip-faers", action="store_true", help="Skip downloading FAERS zips")
    parser.add_argument("--skip-srlc", action="store_true", help="Skip fetching SrLC candidates")
    parser.add_argument("--srlc-csv", default="", help="Optional manually downloaded SrLC CSV")
    parser.add_argument("--cohort-only", action="store_true", help="Fetch cohort + split only")
    args = parser.parse_args(argv)

    data_dir = pathlib.Path(args.data_dir)
    raw_dir = data_dir / "faers_raw"
    parquet_dir = data_dir / "faers_parquet"
    manifest_dir = data_dir / "manifest"

    # 1. Cohort (2015-2016 FDA novel drug approvals)
    print("Fetching FDA 2015-2016 novel drug approvals via openFDA Drugs@FDA...")
    cohort = fetch_fda_novel_approvals_2015_2016(api_key=settings.openfda_api_key)
    cohort_dicts = [
        {
            "drug_id": c.drug_id,
            "ingredient": c.ingredient,
            "brand": c.brand,
            "application_number": c.application_number,
            "approval_date": c.approval_date,
            "drug_class": c.drug_class,
            "setid": c.setid,
        }
        for c in cohort
    ]
    cohort_path = data_dir / "cohort_2015_2016.json"
    cohort_path.parent.mkdir(parents=True, exist_ok=True)
    cohort_path.write_text(json.dumps(cohort_dicts, indent=2), encoding="utf-8")
    print(f"Saved {len(cohort_dicts)} cohort drugs to {cohort_path}")

    split_path = ROOT / settings.results_dir / "split.json"
    existing_split = load_split(split_path)
    if not existing_split.get("dev") and cohort_dicts:
        names = [c["ingredient"] for c in cohort_dicts]
        dev, test = make_split(names, dev_frac=0.3, seed=42)
        write_split(dev, test, seed=42, path=split_path, cohort=cohort_dicts)
        print(f"Wrote initial dev/test split ({len(dev)} dev, {len(test)} test) to {split_path}")

    if args.cohort_only:
        return 0

    # 2. FAERS quarterly ASCII download + Parquet ingestion
    if not args.skip_faers:
        try:
            quarters = discover_faers_quarters(min_quarter="2012Q4")
        except Exception as exc:  # noqa: BLE001
            print(f"Warning: live quarter discovery failed ({exc}); using KNOWN_QUARTERS")
            quarters = list(KNOWN_QUARTERS)

        if args.quarters:
            wanted = {q.upper() for q in args.quarters}
            quarters = [q for q in quarters if q.quarter.upper() in wanted]
        if args.max_quarters > 0:
            quarters = quarters[: args.max_quarters]

        import time
        from concurrent.futures import ThreadPoolExecutor, as_completed

        def _fetch(qf_item: object) -> tuple[object, pathlib.Path, int, float]:
            t0 = time.monotonic()
            d_path = raw_dir / qf_item.filename  # type: ignore[attr-defined]
            sz = download_quarter(qf_item.url, d_path)  # type: ignore[attr-defined]
            return qf_item, d_path, sz, time.monotonic() - t0

        entries_by_q: dict[str, dict[str, object]] = {}
        quarter_counts: dict[str, object] = {}
        failed: list[tuple[str, str]] = []
        total_q = len(quarters)
        done_q = 0
        workers = max(1, args.workers)
        print(f"Downloading & ingesting {total_q} quarters (workers={workers})...", flush=True)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {pool.submit(_fetch, qf): qf for qf in quarters}
            for fut in as_completed(futs):
                qf = futs[fut]
                done_q += 1
                try:
                    qf_item, dest, sz, elapsed = fut.result()
                    print(
                        f"[{done_q}/{total_q}] Downloaded {qf.quarter} "
                        f"({sz / 1e6:.1f} MB in {elapsed:.1f}s); ingesting to Parquet...",
                        flush=True,
                    )
                    entries_by_q[qf.quarter] = file_entry(qf.quarter, qf.filename, dest, url=qf.url)
                    quarter_counts[qf.quarter] = ingest_faers_zip(dest, qf.quarter, parquet_dir)
                except Exception as exc:  # noqa: BLE001
                    print(f"[{done_q}/{total_q}] FAILED {qf.quarter}: {exc}", flush=True)
                    failed.append((qf.quarter, str(exc)))

        entries = [entries_by_q[k] for k in sorted(entries_by_q)]
        write_manifest(manifest_dir, entries)
        (ROOT / settings.results_dir / "faers_counts.json").write_text(
            json.dumps(dict(sorted(quarter_counts.items())), indent=2), encoding="utf-8"
        )
        views = AsOfViews(str(data_dir / "warehouse.duckdb"))
        registered = views.register_faers_tree(parquet_dir)
        views.close()
        print(f"Registered DuckDB views: {registered}", flush=True)
        if failed:
            print(f"Warning: {len(failed)} quarter(s) failed: {failed}", flush=True)

    # 3. SrLC candidate collection for human review queue
    if not args.skip_srlc and cohort_dicts:
        candidates: list[SlrcEntry] = []
        srlc_csv = pathlib.Path(args.srlc_csv) if args.srlc_csv else (data_dir / "srlc_export.csv")
        if srlc_csv.exists():
            candidates = import_srlc_csv(srlc_csv)
            print(f"Imported {len(candidates)} SrLC candidates from {srlc_csv}")
        else:
            collector = SrLCCollector(cache_dir=data_dir / "srlc_cache")
            try:
                for c in cohort_dicts:
                    query_name = c["brand"] or c["ingredient"]
                    matches = collector.search_drug(query_name)
                    for m in matches[:2]:
                        details = collector.fetch_detail(m["drug_name_id"], c["ingredient"])
                        for det in details:
                            underlined = det.get("underlined", [])
                            if not underlined:
                                continue
                            candidates.append(
                                SlrcEntry(
                                    drug=c["ingredient"],
                                    event_term=underlined[0][:120],
                                    section=str(det.get("section", "")),
                                    label_date=str(det.get("label_date", "")),
                                    source_id=str(det.get("source_id", "")),
                                    underlined_text=" | ".join(underlined)[:500],
                                    drug_class=c.get("drug_class", ""),
                                    status="pending",
                                )
                            )
            except Exception as exc:  # noqa: BLE001
                print(
                    f"Warning: live SrLC fetch blocked or unavailable ({exc}). "
                    "Download the official SrLC CSV export manually into data/srlc_export.csv "
                    "and re-run with --srlc-csv."
                )
            finally:
                collector.close()
        queue_path = candidate_queue_path(data_dir)
        if candidates or not queue_path.exists():
            export_candidate_queue(candidates, queue_path)
            print(f"Exported {len(candidates)} SrLC candidates to {queue_path} for human review.")

    if settings.umls_data_dir and pathlib.Path(settings.umls_data_dir).exists():
        umls_db = build_sqlite_index(settings.umls_data_dir)
        print(f"Compiled UMLS index ready at {umls_db}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
