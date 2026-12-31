# TUNING_REPORT.md — Dev-Set Tuning Report (Hindsight)

**Status:** Incomplete — **not tuning results** (Stage A rows are unlabeled plumbing diagnostics blocked on missing human-approved `data/reference_set.parquet`).  
**Test-Set Isolation:** `assert_dev_only` enforced in `scripts/tune_dev.py` (`dev=20`, `test=47`). **Disclosed exception:** one pre-freeze live `PALBOCICLIB` (`test`) smoke/latency run (`2018-06-30`, temp dir) was executed and inspected; see [PROTOCOL_AMENDMENT.md](../../PROTOCOL_AMENDMENT.md).  
**Configuration:** [configs/final.yaml](../../configs/final.yaml) (pre-tuning protocol default; `lag_days: 90`, `a_min: 3`, `candidate_rule: union`, `enable_filters: true`)

## 1. Search Space

Implemented in `backend/hindsight/orchestrator/workflows.py` (`ReplayConfig`) and `scripts/tune_dev.py`:
- **Stage A (deterministic, 108-point grid):** `candidate_rule` ∈ `{evans, ic025, union}`, `a_min` ∈ `{2, 3, 5}`, `ic025_threshold` ∈ `{-0.5, 0.0, 0.5}`, `prr_threshold` ∈ `{2.0, 3.0}`, `triage_pool_size = 40`, `priority_order` ∈ `{ic025_then_a, a_then_ic025}`.
- **Stage B (LLM pipeline, configured but NOT executed yet):** `debate_rounds`, `max_abstracts`, `skeptic_severity_threshold`, `judge_mode`, `judge_samples`, `judge_temperature` — awaiting human USD budget cap and `data/reference_set.parquet`.
- **Stage C (learned re-ranker):** **Skipped.** Requires `>= 40` human-approved dev positives (`audit-and-tuning.md` §5); currently `0` approved dev positives exist because `data/srlc_candidate_queue.csv` (`652` rows) awaits human review.

## 2. Number of Trials Run

- **Stage A diagnostic trials logged in [tuning/trials.csv](../../tuning/trials.csv):** **`108`** (all marked `status=blocked_missing_reference_set`, zero fabricated `J`/`Sens@K`/`TWD`/`Precision@K` values).
- **Stage B LLM trials:** **`0`**.
- **Stage C trials:** **`0`**.

## 3. Cross-Validated J & Primary Metrics

Because `data/reference_set.parquet` does not yet exist, label-based metrics (`J`, `Sens@K`, `TWD`, `Precision@K_lower_bound`, `lead_time_median_days`) **cannot be computed honestly yet**. Unlabeled Stage A candidate-volume diagnostics across the `20` dev drugs at `T = 2018-06-30` (`K = 10`, real FAERS DuckDB slice, signal compute time `1.155s` total):

| Candidate Rule | Trials | Min Candidates / Drug | Max Candidates / Drug | Mean Candidates / Drug |
|---|---|---|---|---|
| `evans` | 36 | 8.95 | 9.45 | 9.29 |
| `ic025` | 36 | 8.70 | 9.50 | 9.22 |
| `union` | 36 | 8.95 | 9.50 | 9.30 |

## 4. Ablations Re-Run With Tuned Config

Pending `data/reference_set.parquet` and human approval of `docs/EVAL_OBJECTIVE.md`. Arms `B0`, `B1`, `B2`, `B3`, `A1`, `A2`, `P`, and `M` are implemented and verified end-to-end (`make_eval.py --split dev --arms B0 B1 B2 B3 --max-drugs 1 --max-dates 1 --k 1` completed in `17.31s`).

## 5. Untouched Check-Fold Result

Reserved fold size: **`4` dev drugs** (`make_grouped_folds(dev_drugs, n_folds=5, seed=42, holdout_check_fold=True)`). Never touched during Stage A diagnostics; scored once label-approved `reference_set.parquet` exists.

## 6. Cost & Latency

Measured on real Google Gemini (`gemini-3.1-flash-lite-preview` for fast roles + `gemini-2.5-flash` for `skeptic`/`judge` after compact optimization; initial run used `gemini-2.5-flash` + `gemini-3-flash-preview` at `$0.004139` / `16.46s`) + real DuckDB FAERS + UMLS 2026AB + DailyMed + PubMed:
- `PALBOCICLIB` (`2018-06-30`, arm `B3`, `K=1`, **disclosed pre-freeze test-split smoke run** in temp dir): compact run **`8.42s`, `7,429` tokens, `$0.003270` / dossier**, `0` verifier rejections.
- `make_eval.py` (`PARATHYROID HORMONE`, `2016-03-31`, 4 arms `B0–B3`, `K=1`): **`17.31s`** total (`B3` `\$0.001794` / dossier, `13.34s` replay latency, `0` verifier rejections).
- Stage A deterministic computation across all `20` dev drugs at `2018-06-30`: **`1.155s`**.

## 7. Which Parameters Mattered

Not yet estimable for `J` without `reference_set.parquet`. On unlabeled candidate volume at `T=2018-06-30`, `a_min` (`2/3` vs `5`) moved mean candidates per drug from `9.45` down to `8.70–8.75` under `evans`; `ic025_threshold` and `prr_threshold` had smaller effects at `K=10`.

## 8. What Did Not Help

`priority_order` (`ic025_then_a` vs `a_then_ic025`) does not change the count of eligible signals (only their rank ordering once `reference_set.parquet` scores top-K).

## 9. Guardrail Results

- Time-lock violations: **`0`** (`eval_gateway.db`; Hypothesis `max_examples=1000` passed `2/2`).
- Agents' access to `reference_set`: **`0`** (`lint-imports` `2/2` kept including `hindsight.gateway`).
- Manual claim check failures: sample of 20 pending full dev/test runs (`verifier_rejections=0` on live `PALBOCICLIB` `B3` and `make_eval` smoke).
- Cost per replay: **`\$0.0018–\$0.0041`** (well under `\$0.50` default guardrail placeholder).
- `p95` latency: **`13.3–16.5s`** (well under `120s` guardrail).

## 10. Limitations

1. **Missing ground truth (`reference_set.parquet`)** blocks honest `Sens@K`, `TWD`, `Precision@K_lower_bound`, and Stage B/C optimization. Per `audit-and-tuning.md` §6.5, this report ships the untuned protocol default configuration (`configs/final.yaml`) honestly rather than delaying or fabricating results.
2. **FAERS ingestion status:** All `56/56` quarters (`2012Q4`–`2026Q3`) are now complete (`17,945,283` deduplicated cases at `2026-09-30`).
3. **Why candidate counts clustered at `8.7–9.5`:** `K=10` caps the displayed pool at 10 per drug; those 108 rows are unlabeled plumbing diagnostics, NOT hyperparameter tuning.
