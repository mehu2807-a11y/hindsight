# Devpost submission draft

- **Project**: Hindsight — Time-Locked, Evidence-Locked Pharmacovigilance Replay
- **Live URL**: (set `LIVE_URL` before submission; local development only so far)
- **Repo**: `hindsight`
- **Video**: ~3 minutes, following the evaluation & Time Machine walkthrough (pending recording)
- **What it does**: Replays pharmacovigilance history quarter-by-quarter at historical `as_of` dates (`T`) over FDA FAERS, DailyMed HL7 SPL versions, and PubMed `edat`-locked abstracts, scoring multi-agent investigations strictly against future FDA Safety-related Labeling Changes (`SrLC`).
- **Key guarantees**:
  - **Time-Lock Gateway**: SQLite-backed evidence store (`evidence_id = SHA-256(content)`) dropping and auditing any item dated after `as_of` (`source_date > T` or missing `source_date`), with capability separation isolating ground-truth `SrLC`/`reference_set` to `eval` only.
  - **Deterministic Stats + Independent Cross-Check**: Vectorized single-pass PRR, ROR, Evans, MHRA, chi-square, and Norén (2013) BCPNN IC025 cross-checked against an independent exact-Gamma/determinant module (verified to `2.183e-11` max diff over 20 random pairs across `17.9M` deduplicated FAERS cases), plus quarterly Poisson CUSUM, Stage A non-ADR artefact filters (`indication`, `product_quality`, `disease_progression`), and `OUTC`/co-suspect/duplicate profiling.
  - **Mechanical Verifier**: Checks every `evidence_id` (required by default), `(evidence_id, as_of)` multi-date `evidence_seen` membership, whitespace-normalized verbatim quotes, labeled and prose numeric mentions, and PMID `edat <= T`, triggering repair or dropping ungrounded claims, backed by a 20-abstract synthetic prompt-injection sanitization suite.
  - **Durable Postgres/SQLite Orchestrator**: `FOR UPDATE SKIP LOCKED` / lease-based step journal with response caching, exponential backoff, circuit breaking, budgets, and OpenTelemetry spans.
- **Current verified data/eval state**:
  - openFDA Drugs@FDA cohort saved in `data/cohort_2015_2016.json` (`67` novel approvals from 2015–2016; `20` dev / `47` test split in `results/split.json`, `0` overlap).
  - UMLS 2026AB SQLite index built (`66/67` cohort drugs resolved to RxCUIs, `56/67` to MED-RT mechanisms).
  - FDA SrLC candidate queue extracted (`652` pending rows in `data/srlc_candidate_queue.csv`, awaiting human review at `/review` to produce `data/reference_set.parquet`).
  - All `56/56` FAERS quarters (`2012Q4`–`2026Q3`) are ingested (`20.96M` DEMO rows, `17.95M` deduplicated cases at `2026-09-30`); Google Gemini (`gemini-3.1-flash-lite-preview` + `gemini-2.5-flash`) compact replay verified at `$0.003270` / dossier (`7,429` tokens, `8.42s`) on a **disclosed** pre-freeze `PALBOCICLIB` (`2018-06-30`) smoke benchmark.
  - Frozen `--split test` evaluation has **not** been run yet (blocked by `PROTOCOL_FROZEN_COMMIT` until humans approve `reference_set.parquet` and freeze `PROTOCOL.md`). Zero fabricated or placeholder evaluation metrics are claimed.
- **Disclosures & Safety**: See `ARCHITECTURE.md`, `DATA.md`, `PROTOCOL.md`, `EVIDENCE.md`, `SAFETY.md`, `THIRD_PARTY.md`, and `AI_USAGE.md`. Research tool only; not medical advice.
- **Submission checklist**: All `<=4` student team members listed on Devpost; sealed ledger hash (`ledger/predictions.sha256`) committed and quoted on Devpost after final run.
