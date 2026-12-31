# Data sources

## FAERS

- Source: FDA Adverse Event Reporting System quarterly ASCII extract files.
- URL: https://fis.fda.gov/extensions/FPD-QDE-FAERS/FPD-QDE-FAERS.html
- Verified earliest FAERS-format quarter: **2012 Q4** (`faers_ascii_2012q4.zip`, transitioning from legacy AERS `ISR` format to FAERS `PRIMARYID` format), extending through **2026 Q3** (`faers_ascii_2026q3.zip`) — **56 / 56 quarters ingested cleanly** (`results/faers_counts.json`, `data/manifest/data_manifest.json`, zero rejected rows, zero empty `DEMO` quarters):
  - `DEMO`: **20,957,628** accepted / `0` rejected
  - `DRUG`: **86,179,257** accepted / `0` rejected
  - `REAC`: **67,622,618** accepted / `0` rejected
  - `INDI`: **56,905,307** accepted / `0` rejected
  - `OUTC`: **15,466,228** accepted / `0` rejected
  - `RPSR`: **931,679** accepted / `0` rejected
  - `deleted_cases`: **241,245** excluded case IDs
- Files (`$`-delimited ASCII with a header row):
  - `DEMO`: `primaryid`, `caseid`, `caseversion`, `i_f_code`, `event_dt`, `init_fda_dt`, `fda_dt`, `rept_cod`, `occp_cod`, `age`, `sex`, `occr_country`
  - `DRUG`: `primaryid`, `caseid`, `drug_seq`, `role_cod` (`PS`, `SS`, `C`, `I`), `drugname`, `prod_ai`
  - `REAC`: `primaryid`, `caseid`, `pt`
  - `OUTC`: `primaryid`, `caseid`, `outc_cod`
  - `RPSR`: `primaryid`, `caseid`, `rpsr_cod`
  - `INDI`: `primaryid`, `caseid`, `indi_drug_seq`, `indi_pt` (parsed by column header name so 2012Q4–2014Q2 vs 2014Q3+ schema variations align cleanly)
- Deleted-case lists: included inside FAERS quarterly zip archives (`deleted/*.txt`, one `caseid` per line). Parsed by `parse_deleted_cases()` and excluded in both Python `as_of_cases(T)` and DuckDB SQL views.
- Processing: streaming download with SHA-256 checksums recorded in `data/manifest/data_manifest.json`; raw zips excluded from git; defensive line-by-line parsing logging rejected rows with counts; stored as Zstd-compressed Parquet partitioned by quarter and queried via DuckDB views (`AsOfViews`).

## SrLC (ground truth, eval only)

- Source: FDA Drug Safety-related Labeling Changes database.
- URL: https://www.accessdata.fda.gov/scripts/cder/safetylabelingchanges/
- Verified search & detail endpoints: `POST index.cfm?event=searchResult.page` -> `GET index.cfm?event=searchdetail.page&DrugNameID=<id>` (and CSV export `event=downloadDetails.page&DrugNameID=<id>`), preserving `<u>...</u>` underlined additions/revisions and supplement dates. Note: FDA's Akamai WAF may reject automated HTTP `POST` requests with `abuse-detection-apology.html`; `make_data.py --srlc-csv` / `data/srlc_export.csv` (`import_srlc_csv`) ingests manually downloaded official SrLC CSV exports without bypassing access controls.
- Covers January 2016 onward. Human-approved rows only enter `reference_set.parquet`, accessed exclusively by the `eval` package.

## DailyMed (label versions)

- URL: https://dailymed.nlm.nih.gov/dailymed/webservices-help/v2/spls_setid_history_api.cfm
- Verified v2 endpoints:
  - Search SETIDs: `/spls.json?drug_name=<drug>`
  - Version history: `/spls/{SETID}/history.json` returns `data.history` with `spl_version` and `published_date` (formatted e.g. `Nov 16, 2015`, parsed to ISO date).
  - Historical label download: `/spls/{SETID}.xml?version={spl_version}` returns full HL7 v3 SPL XML (`.json?version=` returns 415 Unsupported Media Type).
- Sections extracted via HL7 LOINC codes: Boxed Warning (`34066-1`), Contraindications (`34070-3`), Warnings and Precautions (`43685-7` / `34071-1`), Adverse Reactions (`34084-4`). Returns `UNKNOWN` if unavailable.

## PubMed

- Source: NCBI E-utilities (`esearch.fcgi`, `efetch.fcgi`), API key from env, concurrency- and rate-limited.
- Time-lock rule: searches use `datetype=edat` with `maxdate=T`; `efetch` XML parses `PubMedPubDate[@PubStatus="entrez"]` (`edat`) and the Time-Lock Gateway drops and logs any record with `edat > T` or missing `edat`.

## RxNorm & Optional UMLS Backup

- Source: NLM RxNav REST API (`rxcui.json`, `approximateTerm.json`, `rxcui/{rxcui}/related.json`, `rxclass/class/byRxcui.json`).
- Every response disk-cached; `prod_ai` matched first, then `drugname`; human-reviewed `data/rxnorm_overrides.csv`.
- Local UMLS 2026AB Metathesaurus integration (`hindsight/data/umls/loader.py`, configured via `UMLS_DATA_DIR`): extracts `MRCONSO.RRF`, `MRREL.RRF`, `MRSTY.RRF`, and `MRSAB.RRF` (`MDR` MedDRA 29.0, `RXNORM`, `ATC`, `MED-RT`, `MTHSPL`) and compiles a sub-millisecond indexed SQLite cache (`umls_pv.sqlite`, 296.7 MB via `scripts/build_umls_index.py`), resolving **66/67** cohort drugs to RxNorm CUIs, **56/67** to MED-RT mechanisms/classes, and mapping MedDRA PT/LLT synonyms and SMQs.

## Cohort drugs

- Novel FDA approvals 2015–2016 (`Type 1` / `Type 1/4` NMEs and `Type 1` BLAs via openFDA Drugs@FDA, excluding non-novel follow-on `Type 5`/`Type 9` BLAs and `Type 10` matches): **67** drugs verified and stored in `data/cohort_2015_2016.json` (`45` approved in 2015, `22` in 2016), deterministically split `30/70` (`20` dev / `47` test, `seed=42`) in `results/split.json`.
