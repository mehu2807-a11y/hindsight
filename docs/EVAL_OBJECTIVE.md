# Evaluation Objective & Tuning Specification (`docs/EVAL_OBJECTIVE.md`)

**Status:** Drafted (`2026-12-25`), pending human approval and commit hash before any label-scored tuning starts.  
**Scope:** Dev split only (`results/split.json -> dev`, `20` drugs). The test split (`47` drugs) remains sealed behind `PROTOCOL_FROZEN_COMMIT`.

## 1. Unit of Evaluation and Positive-Unlabeled Labels

- **Item:** `(drug D, preferred term E)` evaluated at each quarterly replay date `T` from approval + 1 year through `2019-12-31`.
- **Positive:** Human-approved entry in `data/reference_set.parquet` with first FDA SrLC label date `L_DE`. A flag at `T` counts only when `T < L_DE`.
- **Unlabeled:** Every other `(D, E)` pair. Unlabeled pairs are **not** confirmed negatives; every precision-style metric is strictly a **lower bound**.
- **Alert budget:** `K = 10` signals per drug per replay date across every arm (sensitivity checks at `K = 5` and `K = 20`).

## 2. Primary Metrics (Three) & Guardrails

1. **Sens@K** — fraction of approved positives flagged (`INVESTIGATE` or top-K statistical signal) at any replay date `T < L_DE`.
2. **Median lead time (days, with IQR)** among caught positives (`L_DE - first_flag_date`), paired with **Time-Weighted Detection (TWD)**:
   \[
   \mathrm{TWD} = \frac{1}{|P|} \sum_{i \in P} \frac{\min(\mathrm{lead\_days}_i, 730)}{730}
   \]
   scoring missed positives as `0`.
3. **Precision@K (lower bound)** — fraction of flagged (`INVESTIGATE`) items matching a positive labeled strictly after `T`.

**Secondary metrics:** `auprc_lower_bound`, `cost_per_dossier_usd`, `cost_per_replay_usd`, `latency_p50_s`, `latency_p95_s`, `verifier_rejections`, and `verifier_rejection_rate`.

**Hard guardrails** (any violation disqualifies a configuration regardless of `J`):
- Time-lock violations = `0`
- Agents' access to `reference_set` / SrLC = `0`
- Manual spot-check failures among 20 accepted claims = `0`
- Mean cost per replay `<=` human-approved Stage B budget cap (default placeholder `\$0.50` / replay pending human sign-off)
- `p95` latency per replay `<= 120 s`

## 3. Tuning Objective `J`

Implemented in `backend/hindsight/eval/objective.py`:

```text
J = 0.50 * Sens@K + 0.30 * TWD + 0.20 * Precision@K_lower_bound
    - lambda_cost * max(0, cost_per_replay - cost_target) / cost_target
```

Defaults: `lambda_cost = 0.10`, `cost_target = \$0.05` / replay (editable pending human approval).

## 4. Cross-Validation, Selection Rule & Overfitting Controls

- **Hard dev-only guard:** `assert_dev_only(drugs, test_drugs)` runs at the top of `scripts/tune_dev.py` and raises `RuntimeError` if any test-split drug ID appears.
- **Grouped CV:** 5-fold grouped cross-validation over the 20 dev drugs (`seed = 42`), reserving 1 fold (`4` drugs) as the **untouched check fold** never used during hyperparameter selection.
- **One-SE selection rule:** Among guardrail-valid configurations with `mean(J) >= best_mean_J - best_SE`, pick the cheapest and simplest (`cost_per_replay_usd`, then `complexity`).
- **Bootstrap reporting:** 2,000-resample drug-level bootstrap 95% CIs (`bootstrap_ci`), plus paired bootstrap (`paired_bootstrap_diff`) for `B3` vs `B1`.

## 5. Stage C Learned Re-Ranker Gate

Per `audit-and-tuning.md` §5, a Stage C L2-regularized logistic regression / nnPU re-ranker is built **only if the dev set contains >= 40 human-approved positives**. Currently `data/reference_set.parquet` does not exist (`0` approved dev positives), so Stage C is deferred.
