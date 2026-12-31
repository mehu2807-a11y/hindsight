# Devpost submission draft

## Text to paste

**Tagline:** Would AI agents have caught a drug's side effect before the FDA did?

**Inspiration:** Drug side effects often surface in public reports before the label changes. Testing AI on past cases is hard, because it may see future data or remember the answer.

**What it does:** Hindsight goes back to a past date and gives a team of AI agents only the FDA reports, labels and papers available then. The agents argue over each possible side effect, and decide whether to investigate, monitor or dismiss it. Before testing an idea, they must state what result would prove them wrong, and the code holds them to it.

**How we built it:** Python and FastAPI, DuckDB, PostgreSQL, Next.js and Gemini (`gemini-3.1-flash-lite`). A gateway blocks anything dated after the replay date. Statistics come from code, not the model. A verifier checks every quote and number. A step journal lets a crashed run resume without repeating finished work.

**What we found so far:** In a development pilot with 3 drugs and 2 past dates, statistics alone marked 43 of 43 signals for investigation. The agents with binding tests marked 16 of 44, monitored 17, dismissed 7 and found 4 already on the label. This describes behaviour, not accuracy.

A separate live run on 2026-12-31 produced 10 full case files for one drug, with no failed steps, for about $0.03. It found the same 10 signals as the pilot, but only 5 got the same decision, so decisions are not yet stable. None of its binding tests could be evaluated.

**Engineering checks:** The time lock blocked 50 of 50 attempts to read future data. The system handled 6 of 6 injected faults, including a killed worker. In the pilot, the verifier rejected 54 claims from the agents with binding tests. With simulated model delays, 8 workers finished in 13.1 seconds what took one worker 112.7.

**Sealed predictions:** We sealed predictions on 2026-12-25 with SHA-256 `36b23145fcef21d9f346f8aff79ea5dfc8ebd691536074cd22a0933ab7eac9b7`. Sealed predictions cannot be evaluated yet.

**Challenges:** Keeping future data out, and stopping agents from ignoring tests they had failed.

**What's next:** Human review of the 547 candidate FDA label changes, then one sealed test run to measure accuracy.

**Credits:** Public data from FDA FAERS, FDA label changes, DailyMed, PubMed and RxNorm. Built with open-source libraries, all listed with their licences in `docs/third-party.md`. We used AI coding assistants (Claude Code and Antigravity), as described in `docs/ai-usage.md`.

**Limits:** Accuracy has not been measured. We test for memorisation but cannot rule it out. Research tool, not medical advice.

## Detailed notes

- **Project**: Hindsight — Time-Locked, Evidence-Locked Pharmacovigilance Replay
- **Live URL**: https://hindsight-q9vv.onrender.com
- **Repo**: https://github.com/mehu2807-a11y/hindsight
- **Video**: PENDING (script: `docs/video_script.md`)
- **What it does**: Replays pharmacovigilance history quarter-by-quarter at historical `as_of` dates (`T`) over FDA FAERS, DailyMed HL7 SPL versions, and PubMed `edat`-locked abstracts, scoring multi-agent investigations strictly against future FDA Safety-related Labeling Changes (`SrLC`).
- **Key guarantees**:
  - **Time-Lock Gateway**: SQLite-backed evidence store (`evidence_id = SHA-256(content)`) dropping and auditing any item dated after `as_of` (`source_date > T` or missing `source_date`), with capability separation isolating ground-truth `SrLC`/`reference_set` to `eval` only.
  - **Deterministic Stats + Independent Cross-Check**: Vectorized single-pass PRR, ROR, Evans, MHRA, chi-square, and Norén (2013) BCPNN IC025 cross-checked against an independent exact-Gamma/determinant module (verified to `2.183e-11` max diff over 20 random pairs across `17.9M` deduplicated FAERS cases), plus quarterly Poisson CUSUM, Stage A non-ADR artefact filters (`indication`, `product_quality`, `disease_progression`), and `OUTC`/co-suspect/duplicate profiling.
  - **Mechanical Verifier**: Checks every `evidence_id` (required by default), `(evidence_id, as_of)` multi-date `evidence_seen` membership, whitespace-normalized verbatim quotes, labeled and prose numeric mentions, and PMID `edat <= T`, triggering repair or dropping ungrounded claims, backed by a 20-abstract synthetic prompt-injection sanitization suite.
  - **Durable Postgres/SQLite Orchestrator**: `FOR UPDATE SKIP LOCKED` / lease-based step journal with response caching, exponential backoff, circuit breaking, budgets, and OpenTelemetry spans.
- **Current verified data/eval state**:
  - openFDA Drugs@FDA cohort saved in `data/cohort_2015_2016.json` (`67` novel approvals from 2015–2016; `20` dev / `47` test split in `results/split.json`, `0` overlap).
  - UMLS 2026AB SQLite index built (`66/67` cohort drugs resolved to RxCUIs, `56/67` to MED-RT mechanisms).
  - FDA SrLC candidate queue v3 built (`547` pending rows in `data/srlc_candidate_queue_v3.csv` across `51` drugs: `104` dev / `443` test; `326` Adverse Reactions, `197` Warnings and Precautions, `17` Contraindications, `7` Boxed Warning; awaiting human dual-reviewer verification at `/review` to produce `data/reference_set.parquet`). Filter removals from `764` v2 rows: `33` generic terms removed (`13` mapped to specific events, `3` map-deduped), `54` drug indications, `18` trial-population descriptors, and `107` nested short terms. Prior DailyMed SPL check: `dev` `2` no / `64` yes / `38` unknown, `test` `19` no / `396` yes / `28` unknown. Replay window: `dev` `7` before_first_replay / `61` in_window / `36` after_window, `test` `9` before_first_replay / `194` in_window / `240` after_window.
  - All `56/56` FAERS quarters (`2012Q4`–`2026Q3`) are ingested (`20.96M` DEMO rows, `17.95M` deduplicated cases at `2026-09-30`).
  - Configured models (`configs/final.yaml`, SHA-256 `9c39484fe511752712e7236b8ab156bcd0c2f0f586d2bfb887f7a6700bd5dd3e`): primary (`triage`, `label`, `literature`, `skeptic`, `mechanism`, `advocate`, `judge`, `writer`) = `gemini-3.1-flash-lite` (stated cutoff `2025-01-31`); secondary/abstention (`judge_secondary`) = `gemini-3.5-flash-lite` (cutoff `2026-03-31`); comparison (`judge_comparison`) = `gemini-4-hydrogen` (cutoff `2026-03-31`).
  - Pre-freeze 3-drug dev `B3` pilot v2 (`results/pilot_b3_3drugs_summary_v2.json`, exact `served_model=gemini-3.1-flash-lite`): `21` dossiers (`135` steps), `0.0` failure rate across all 7 roles (`arm_valid=true`), `62,474` tokens (`2,974.95` tok/dossier), `$0.034607` total (`$0.001648`/dossier), `15.99s` resumed wall time re-running the 3 cleared 429 steps (`28,000,000` tokens / `$16.00` USD per-arm budgets set with `>50%` headroom).
  - Pre-freeze 3-drug × 2-date dev parallel pilot on PostgreSQL 15.20 (`results/pilot_v2`, `--parallel-replays 4 --max-rpm 14`, `0` HTTP 429s, all 4 arms `arm_valid=true`, `0.0` role failure rate): `B1` (`43` dossiers, `$0.00`, `p95=1.04s`), `B3` (`40` dossiers, `$0.109108`, `p95=952.32s`, `42` verifier rejections), `B3F` (`40` dossiers, `$0.080728`, `p95=440.17s`, `3.825` tests/dossier, `54` verifier rejections, `5/5` commitment overrides changing `5/40` verdicts), `B3F_RAND` (`40` dossiers, `$0.059385`, `p95=422.07s`, `4.0` tests/dossier, `58` verifier rejections). `B3F` vs `B3F_RAND` diverged on `13/44` (`29.55%`) shared items. Live 2-worker Postgres `SKIP LOCKED` kill-and-resume verified byte-for-byte Merkle equality (`e44350289315403ddbc8ee1290f046ea42e220990a75b54d322fc6c31f3f6dac`).
  - Full 16-date dev-only Stage A diagnostic sweep logged (`tuning/trials_multidate.csv`, `20` dev drugs × `16` quarters = `259` replays, `108` configurations, `lag_days=90`, `status=blocked_missing_reference_set`, `47` test drugs sealed).
  - Frozen `--split test` evaluation has **not** been run yet (blocked by `PROTOCOL_FROZEN_COMMIT` until humans approve `reference_set.parquet` and freeze `PROTOCOL.md`). Zero fabricated or placeholder evaluation metrics are claimed.
- **Disclosures & Safety**: See `ARCHITECTURE.md`, `docs/data.md`, `PROTOCOL.md`, `EVIDENCE.md`, `docs/safety.md`, `docs/third-party.md`, and `docs/ai-usage.md`. Research tool only; not medical advice.
- **Submission checklist**: All `<=4` student team members listed on Devpost; sealed ledger hash (`ledger/predictions.sha256`) committed and quoted on Devpost after final run.
