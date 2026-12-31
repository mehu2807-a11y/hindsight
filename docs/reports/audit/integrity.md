# Integrity & Evaluation-Validity Checks (Phase 1)

All 11 checks from `audit-and-tuning.md` §1.3, verified directly against local databases, FAERS Parquet files, and code on `2026-12-25`.

1. **Time-lock violations — PASS (`0` violations)**
   - `data/eval_gateway.db`: `17` audit rows, `6` stored evidence rows, **`future_served_violations = 0`** (`SELECT COUNT(*) FROM evidence WHERE source_date > as_of`).
   - Breakdown by tool (`returned`, `dropped`): `drug_metadata (1, 0)`, `faers_cases (4, 0)`, `label_version (0, 0)`, `profiler (2, 0)`, `pubmed_records (0, 0)`, `stats (8, 0)`.
   - Hypothesis property test (`test_time_lock_property.py`, `max_examples=1000`): `2/2 passed` in `0.55s`.

2. **Reference-set isolation — PASS (tightened in Phase 2)**
   - `lint-imports`: `2 kept, 0 broken` across `90` files and `146` dependencies (`hindsight.agents`, `hindsight.gateway`, `hindsight.orchestrator`, `hindsight.profiler`, `hindsight.stats`, `hindsight.verifier` cannot import `hindsight.data.srlc` or `hindsight.eval`; `hindsight.api` ignores only `hindsight.eval.reveal`).
   - Grep over `agents/`, `orchestrator/`, `gateway/`, and `prompts/*.md` for `reference_set|srlc_candidate_queue|srlc_all_details|srlc_export|hindsight.data.srlc|hindsight.eval`: only docstring comments in `gateway/time_lock.py` (lines 8 and 475); **0 runtime imports or path reads**.

3. **Test-set hygiene — PARTIAL (1 pre-freeze live benchmark disclosed)**
   - `results/split.json`: `dev=20`, `test=47`, `overlap=0`.
   - `data/eval_journal.db`: `4` runs (all `2016-03-31`, arms `B0/B1/B2/B3`), `1` dossier (`PARATHYROID HORMONE`, in `dev`), `0` test drugs inside `eval_journal.db`.
   - `data/hindsight.db`: dev-only sealed ledger runs (`PARATHYROID HORMONE`, `PANOBINOSTAT LACTATE`, `DINUTUXIMAB`, `IVABRADINE HYDROCHLORIDE`, `CANGRELOR` — all in `dev`).
   - **Disclosed pre-freeze test-split run:** `PALBOCICLIB` (`test` split) was executed **once** in a temporary directory at `T=2018-06-30` (`B3`, `K=1`, live Gemini + DailyMed + PubMed) solely as a latency/token/cost smoke benchmark, and the output (`DISMISS (high)` on `neoplasm progression`) was observed. Disclosed in `PROTOCOL_AMENDMENT.md` and `TUNING_REPORT.md`; handle before freeze by moving `PALBOCICLIB` to `dev` or reporting test metrics both with and without it.
   - `PROTOCOL_FROZEN_COMMIT` gate verified enforced in `eval/runner.py:36` and `scripts/make_eval.py:77`.

4. **Claims check — PARTIAL**
   - `scripts/claims_check.py` passed (`zero synthetic_ leakage; all manifest claims match`), because `results/manifest.json` is still placeholder.
   - **Gap found**: `README.md`, `JUDGES.md`, and `docs/devpost.md` contain **0** `[manifest:dotpath=value]` tags. `docs/devpost.md` line 13 cites cohort counts (`67`, `45`, `22`, `20`, `47`) untagged; `make_eval.py:306` hardcodes `injection_summary={"total": 20, "neutralized": 20}`. Fix in Phase 2.

5. **Synthetic-data isolation — PASS**
   - `claims_check.py` confirms `0` `synthetic_` files or references under `results/` or `ledger/`.
   - `api/app.py` blocks/strips `synthetic_` sources on public endpoints.

6. **Verifier effectiveness — PASS (small sample; re-run after full eval)**
   - `data/eval_journal.db`: `16` steps total, **`verifier_failed_steps = 0`**.
   - Live `PALBOCICLIB` `B3` Gemini run (`2018-06-30`): `6` LLM calls, `verifier_rejections = 0`, exported evidence bundle verified offline (`valid: true`, `6` evidence items, `errors: []`).
   - Full 20-claim manual spot-check awaits full dev/test runs once `reference_set.parquet` exists (`NOT_VERIFIABLE` yet for 20 claims).

7. **Statistics correctness — PASS (`MAX_ABS_DIFF = 4.547e-13`)**
   - Checked **20 random `(drug, event)` pairs** at `T = 2018-06-30` across **4,607,204 deduplicated real FAERS cases** (`2012Q4`–`2016Q3`, `2018Q1`–`2018Q2`) against an independent scratch calculation and `stats/independent.py`:
     - `PRR`, `ROR`, `chi2_yates`, `IC`, `IC025`: **`MAX_ABS_DIFF = 4.547e-13`** (well under `1e-9`), **`MISMATCHES = 0`**.

8. **De-duplication correctness — PASS (`60/60`)**
   - Checked **20 random multi-version `caseid`s × 3 dates** (`2014-12-31`, `2016-03-31`, `2018-06-30`) against raw `demo` rows: **`DEDUPE_CHECKED=20x3=60 MISMATCHES=0`**.

9. **Baseline reproduction (Haguinet et al. `0.501`) — NOT_VERIFIABLE yet**
   - `eval/reproduce_baseline.py` is implemented and compares B1 (`IC025 > 0`) vs published `0.501` (`arXiv:2504.12052v3`, 69 drugs, 2015–2019).
   - Cannot compute a valid reproduced sensitivity yet because `data/reference_set.parquet` does not exist. (All `56/56` FAERS quarters `2012Q4`–`2026Q3` are now complete; see update section below.)
   - **Gap found**: `make_eval.py` runs `reproduce_ic_baseline` on whatever `--split` is passed (dev = 20 drugs) without explicitly flagging `cohort_scope` in output JSON. Fix in Phase 2.

10. **Leak controls — PARTIAL (bug found in `probe_status` casing)**
    - Leak probe (`eval/leak_probe.py`), masked-name arm (`M`), placebo arm (`P`), and `post_cutoff_positives` check are implemented; `MODELS.md` records `2025-01-31` cutoff for all Google Gemini roles.
    - **Bugs found**:
      - `eval/runner.py:49` stores `probe_status[(d, pts[0])]` without `.lower()`, whereas `eval/metrics.py:164` looks up `pt.lower()`.
      - `make_eval.py` reports `post_cutoff_positive_count` but does not score a separate post-cutoff replay table.
      - `Workflow.replay` returns cumulative `model_gateway.stats` instead of per-replay deltas, causing `O(N^2)` cost double-counting across replay dates/arms in `eval/metrics.py`.

11. **Ground truth — NOT_VERIFIABLE yet (human gate preserved)**
    - `data/srlc_candidate_queue.csv`: **`652` rows, all `status='pending'`**.
    - `data/reference_set.parquet`: **does not exist (`False`)**.
    - Double-review 20% agreement rate: **not yet available** (awaiting human review at `/review`).

## Full 56-Quarter FAERS Verification Update (`2026-12-25 12:21 IST`)

- **All `56 / 56` FAERS quarters (`2012Q4`–`2026Q3`) complete** (`results/faers_counts.json`, `data/manifest/data_manifest.json` — `56` files, `0` rejected rows, `0` empty `DEMO` quarters):
  - `DEMO`: `20,957,628`, `DRUG`: `86,179,257`, `REAC`: `67,622,618`, `INDI`: `56,905,307`, `OUTC`: `15,466,228`, `RPSR`: `931,679`, `deleted_cases`: `241,245`
- **Registered DuckDB views:** `['demo', 'drug', 'reac', 'outc', 'rpsr', 'indi', 'deleted']`
- **De-duplication (`20` multi-version `caseid`s × `3` dates: `2016-12-31`, `2021-06-30`, `2026-09-30`):** `60/60`, **`MISMATCHES = 0`**
- **Independent statistics (`20` random pairs at `2026-09-30` over `17,945,283` deduplicated cases):** **`MAX_ABS_DIFF = 2.183e-11` (`<< 1e-9`)**, **`MISMATCHES = 0`**
- **20% Double-Review Worksheet prepared:** `data/srlc_double_review_sample.csv` (`130` rows sampled from `652` with `seed=42`, blank reviewer columns, zero auto-approvals)
