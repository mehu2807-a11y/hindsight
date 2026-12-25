# PROTOCOL_AMENDMENT.md (DRAFT — Pending Human Review & Commit)

**Status:** DRAFT (not yet committed or frozen; test set remains sealed).  
**Base Protocol:** [PROTOCOL.md](PROTOCOL.md)  
**Objective Spec:** [docs/EVAL_OBJECTIVE.md](docs/EVAL_OBJECTIVE.md)

## 1. Frozen Configuration Reference

- **File:** [configs/final.yaml](configs/final.yaml) (`protocol_default_untuned`)
- **Lag / Stage A defaults:** `lag_days: 90` (FAERS public quarterly release delay), `candidate_rule: union`, `a_min: 3`, `enable_filters: true` (`indication_overlap_max: 0.35`, product-issue/recall/medication-error filter, disease-progression/inefficacy filter).
- **Model roles:** Google Gemini `gemini-3.1-flash-lite` (`triage`, `label`, `literature`, `skeptic`, `mechanism`, `advocate`, `judge` primary, `writer`, documented cutoff `2025-01-31` — confirm directly against Google's official model card before freezing), `gemini-3.5-flash-lite` (`judge_secondary` abstention, documented cutoff `2026-03-31`), and `gemini-4-hydrogen` retained as `judge_comparison` (documented cutoff `2026-03-31`). Live pilot on `2026-12-25` showed `gemini-4-hydrogen` hit the Free Tier `20 requests/day` limit (`HTTP 429`), whereas `gemini-3.1-flash-lite` returned `HTTP 200` (`0.59s`, exact `modelVersion='gemini-3.1-flash-lite'`) and raises raw post-cutoff SrLC candidate rows from `29` to `67`. `gemini-2.5-flash` remains removed because Google silently routed it to `gemini-3.5-flash-lite`.
- **SHA-256:** `9c39484fe511752712e7236b8ab156bcd0c2f0f586d2bfb887f7a6700bd5dd3e`

## 2. Final Evaluation Metrics (From `docs/EVAL_OBJECTIVE.md`)

Primary metrics (evaluated per arm at fixed `K = 10`, with sensitivity checks at `K = 5` and `K = 20`):
1. `Sens@K` (sensitivity strictly before label date `L_DE`, with 2,000-resample drug bootstrap 95% CI).
2. Median lead time (days, IQR) paired with Time-Weighted Detection `TWD = mean(min(lead_days, 730) / 730)` (missed positives = `0`).
3. `Precision@K` (**lower bound**, positive-unlabeled framing).

Secondary metrics: `auprc_lower_bound`, `cost_per_dossier_usd`, `cost_per_replay_usd`, `latency_p50_s`, `latency_p95_s`, `verifier_rejections`, `verifier_rejection_rate`.

Composite selection objective (dev-only tuning, one-SE rule):
```text
J = 0.50 * Sens@K + 0.30 * TWD + 0.20 * Precision@K_lower_bound
    - 0.10 * max(0, cost_per_replay - cost_target) / cost_target
```

## 3. Dev-Only Tuning Attestation & Pre-Freeze Test-Split Disclosure

- **Pre-freeze test-split smoke run disclosure (`PALBOCICLIB`):** Prior to protocol freeze, **one** live B3 latency/cost benchmark replay was run on **`PALBOCICLIB`** (`2018-06-30`, `K=1`, temporary output directory, NOT written to `data/hindsight.db` or `data/eval_journal.db`). `PALBOCICLIB` is currently in `results/split.json -> test`. The team inspected its output (`DISMISS (high)` on `neoplasm progression`). **Required human decision before freeze:** either move `PALBOCICLIB` from `test` to `dev` in `results/split.json`, OR keep the split unchanged and report final test metrics **both with and without `PALBOCICLIB`**.
- All tuning diagnostics ran strictly on `results/split.json -> dev` (`20` drugs), guarded in code by `assert_dev_only`.
- Stage A diagnostic trials logged in [tuning/trials.csv](tuning/trials.csv): **`108` unlabeled plumbing diagnostic rows** (`status=blocked_missing_reference_set`, because human approval of `data/srlc_candidate_queue.csv` -> `data/reference_set.parquet` has not occurred yet). **These are not tuning results.**
- Stage B LLM trials: **`0`**. Stage C learned re-ranker: **skipped** (`0 < 40` dev positives).

## 3a. Known Time-Lock & Coverage Limitations

1. **Metadata vintage (`drug_metadata()`):** RxNorm, MED-RT mechanisms, and EPC drug classes come from `UMLS 2026AB` (current release, not historically frozen to `T`); stored metadata records carry `metadata_vintage: "umls_2026ab_current"` and `vintage_note`.
2. **Deleted-case list:** FAERS deleted-case exclusions use the cumulative `2026` deleted-case file (`241,245` IDs), which is not quarter-stamped back to `T`.
3. **Missing DailyMed `setid`s:** `8 / 67` cohort drugs (primarily withdrawn products: `PARATHYROID HORMONE`, `DACLATASVIR DIHYDROCHLORIDE`, `NECITUMUMAB`, `LESINURAD`, `DACLIZUMAB`, `OBETICHOLIC ACID`, `LIXISENATIDE`, `OLARATUMAB`) have no single-product active DailyMed `setid`; `LabelAgent` returns `UNKNOWN` when no label is retrievable.
4. **LLM training cutoff vs replay window:** Historical replay dates (`2015–2019`) precede Gemini's stated `2025-01-31` cutoff; leak probe, masked-name (`M`), and placebo (`P`) arms must be run once `reference_set.parquet` exists to quantify recall risk. Adding replay dates through `2025` is recommended in a future signed amendment before opening `--split test`.

## 4. Before Running `--split test` (Human Sign-Off Required)

1. Approve/reject `data/srlc_candidate_queue.csv` at `/review` to create `data/reference_set.parquet` (plus 20% double-review).
2. Optionally approve `docs/EVAL_OBJECTIVE.md` + Stage B budget and run `scripts/tune_dev.py` on dev split only, updating `configs/final.yaml` and its SHA-256 above.
3. Commit `PROTOCOL.md`, `PROTOCOL_AMENDMENT.md`, and `configs/final.yaml`, then set `PROTOCOL_FROZEN_COMMIT=<commit_hash>`.
4. Run `--split test` **exactly once** using `configs/final.yaml` unchanged.

Human sign-off: `<to be filled by humans>`  
Approved commit hash: `<to be filled by humans>`
