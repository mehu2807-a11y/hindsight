# PROTOCOL_AMENDMENT.md (DRAFT — Pending Human Review & Commit)

**Status:** DRAFT (not yet committed or frozen; test set remains sealed).  
**Base Protocol:** [PROTOCOL.md](PROTOCOL.md)  
**Objective Spec:** [docs/EVAL_OBJECTIVE.md](docs/EVAL_OBJECTIVE.md)

## 1. Frozen Configuration Reference

- **File:** [configs/final.yaml](configs/final.yaml) (`protocol_default_untuned`)
- **Lag / Stage A defaults:** `lag_days: 90` (FAERS public quarterly release delay; `PROTOCOL.md` updated 2026-12-26 from default `0` days to `90` days with `0`-day sensitivity check to match `configs/final.yaml`), `candidate_rule: union`, `a_min: 3`, `enable_filters: true` (`indication_overlap_max: 0.35`, product-issue/recall/medication-error filter, disease-progression/inefficacy filter).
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
- Stage A diagnostic trials logged in [tuning/trials.csv](tuning/trials.csv) (`108` rows, single date `2018-06-30`) and [tuning/trials_multidate.csv](tuning/trials_multidate.csv) (`108` rows, all `16` dev replay dates `2016-03-31`..`2019-12-31`, `259` replays, `lag_days=90`, `signal_compute_s=874.464`): all unlabeled plumbing diagnostics (`status=blocked_missing_reference_set`, because human approval of `data/srlc_candidate_queue_v3.csv` -> `data/reference_set.parquet` has not occurred yet). **These are not tuning results.**
- Pre-freeze `RUN 4` parallel pilot ([results/pilot_v2/manifest.json](results/pilot_v2/manifest.json), `3` dev drugs × `2` dates × `B1`/`B3`/`B3F`/`B3F_RAND`, Postgres 15.20, `--parallel-replays 4 --max-rpm 14`, `0` 429s, `arm_valid=true` on all 4 arms, `$0.249221` total): revealed `p95 > 120s` under free-tier `14 RPM` (`422–952 s`) and elevated verifier rejection rates (`0.2471–0.725`, prompting alias-pinning & verbatim-quote prompt fixes afterward). Stage B LLM tuning trials: **`0`**. Stage C learned re-ranker: **skipped** (`0 < 40` dev positives).

## 3a. Known Time-Lock & Coverage Limitations

1. **Metadata vintage (`drug_metadata()`):** RxNorm, MED-RT mechanisms, and EPC drug classes come from `UMLS 2026AB` (current release, not historically frozen to `T`); stored metadata records carry `metadata_vintage: "umls_2026ab_current"` and `vintage_note`.
2. **Deleted-case list:** FAERS deleted-case exclusions use the cumulative `2026` deleted-case file (`241,245` IDs), which is not quarter-stamped back to `T`.
3. **Missing DailyMed `setid`s:** `8 / 67` cohort drugs (primarily withdrawn products: `PARATHYROID HORMONE`, `DACLATASVIR DIHYDROCHLORIDE`, `NECITUMUMAB`, `LESINURAD`, `DACLIZUMAB`, `OBETICHOLIC ACID`, `LIXISENATIDE`, `OLARATUMAB`) have no single-product active DailyMed `setid`; `LabelAgent` returns `UNKNOWN` when no label is retrievable.
4. **LLM training cutoff vs replay window:** Historical replay dates (`2015–2019`) precede Gemini's stated `2025-01-31` cutoff. Pre/post-cutoff splits do **not** prove absence of leakage ([arXiv:2608.02985](https://arxiv.org/html/2608.02985)); memorization is checked via the `NAMES_ONLY` arm alongside masked-name (`M`) and placebo (`P`) arms. **We tested for memorization and cannot rule it out.**

## 4. Before Running `--split test` (Human Sign-Off Required)

1. Approve/reject `data/srlc_candidate_queue_v3.csv` at `/review` to create `data/reference_set.parquet` (plus 20% double-review with Reviewer 1 & Reviewer 2 slots).
2. Optionally approve `docs/EVAL_OBJECTIVE.md` + Stage B budget and run `scripts/tune_dev.py` on dev split only, updating `configs/final.yaml` and its SHA-256 above.
3. Commit `PROTOCOL.md`, `PROTOCOL_AMENDMENT.md`, `configs/final.yaml`, and `configs/commitments.yaml`, then set `PROTOCOL_FROZEN_COMMIT=<commit_hash>`.
4. Run `--split test` **exactly once** using `configs/final.yaml` unchanged.

## 5. Binding Predictions, Fair Comparison & Memorization Amendment (2026-12-25)

- **Commitments menu file:** [configs/commitments.yaml](configs/commitments.yaml)
- **Commitments menu SHA-256:** `9f8133c7cd4d3de22565b99ccdafa4cfe6918a45d859c78d56c96e26b50f7f1e`
- **Allowed caps:** `MONITOR`, `DISMISS` (enforcement may **only lower** `verdict_raw`; never raises a verdict; uses the strictest cap if multiple commitments fail).
- **Fixed menu summary:**
  - `indication_matched_prr`, `exclude_cosuspect`, `duplicate_robust`: default `prr < 2.0` (`cap: MONITOR`); allowed `prr < / <= [1.5, 2.0]`, `ic025 < / <= [0.0]`, `survived == [false]`.
  - `reporter_stratified`: default `hp_prr < 2.0` (`cap: MONITOR`); allowed `hp_prr < / <= [1.5, 2.0]`, `hp_share < [0.2, 0.25]`, `survived_in_hp == [false]`.
  - `dechallenge_rechallenge`: default `dechal_positive_share < 0.25` (`cap: MONITOR`); allowed `dechal_positive_share < [0.2, 0.25, 0.3]`, `dechal_positive_share == [0.0]`, `rechal_positive_share == [0.0]`.
  - `time_to_onset`: default `weibull_shape < 0.5` (`cap: MONITOR`); allowed `weibull_shape < [0.5, 0.85]`, `weibull_shape > [2.0, 3.0]`, `median_days < [1.0]`.
  - `stimulated_reporting`: default `post_to_pre_ratio >= 2.0` (`cap: MONITOR`); allowed `post_to_pre_ratio >= / > [2.0, 3.0]`, `stimulated_flag == [true]`.
- **Execution invariant:** Each Skeptic commitment is validated against the YAML menu and journaled with its SHA-256 and UTC timestamp **strictly before** its corresponding falsification test runs. Tests with insufficient cases, null PRR, or missing dates return `status = NOT_EVALUABLE` (never `FAILED`). Failed `SKEPTIC`, `ADVOCATE`, or `JUDGE` calls are stored as `status = failed`, retried on resume, counted (`SKEPTIC_FAILED`, `ADVOCATE_FAILED`, `JUDGE_FAILED`), and excluded from paired comparisons.
- **Fair test-selection comparison (`AGENT` vs `RANDOM` × 5 seeds vs `ALL`):** Skeptic runs once per dossier and is frozen; `test_request` is stripped from objections shown to Advocate and Judge; Advocate counter-tests are disabled; all arms use default parameters (`params={}`) and default failure rules so test choice is the sole difference; `RANDOM` seeds are averaged within each drug prior to 2,000-resample paired drug bootstrap.
- **Required metrics in `results/manifest.json` (with counts, denominators, 95% drug-level bootstrap CIs):**
  - Label-free: `commitment_failure_rate`, `override_rate`, `verdicts_changed_by_enforcement`.
  - Reference-set-dependent (`null` until human-approved `data/reference_set.parquet` exists): `false_alarms_removed`, `true_signals_lost`, `agent_minus_random_sensitivity`, `agent_minus_random_false_alarms`.
- **Decision rule (pre-registered before full dev run):** **Enforcement becomes the default only if it removes more false alarms than the true signals it loses on dev.**
- **Memorization check:** `NAMES_ONLY` arm passes only drug and event names to the Judge with zero evidence. Any claim of "leak-free" or "first ever" is prohibited.

Human sign-off: `<to be filled by humans>`  
Approved commit hash: `<to be filled by humans>`
