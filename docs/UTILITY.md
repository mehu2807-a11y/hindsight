# Hindsight Utility, Cost, and Governance

> **Status:** Draft utility assessment (Dec 2026). **No accuracy claims are made yet** —
> `data/reference_set.parquet` does not exist because human dual-review of FDA SrLC candidates
> has not been completed. Unmeasured metrics remain `null` in `results/manifest.json`.
> Hindsight is a research tool and does **not** claim GVP Module IX or 21 CFR Part 11 compliance.

## 1. Target Buyer

**Drug-safety lead at a small biotech** managing post-marketing surveillance for a focused
portfolio of newly approved drugs, who must decide which quarterly spontaneous-report
statistical alerts merit a full clinical investigation rather than wasting analyst hours on
already-labeled events, indications, or reporting artefacts.

## 2. Why the Problem Matters (Other Tools' Published Results)

- At one large company, a signal-management platform produced roughly 27,000 alerts in 2023 and
  99.9% were closed ([MLIT study, PMC13759603](https://pmc.ncbi.nlm.nih.gov/articles/PMC13759603/)).
- Uppsala Monitoring Centre dismissed 85% of 12,676 reviewed alerts at first inspection; where
  a single reason was recorded, 65% were already known
  ([UMC poster](https://edit.who-umc.org/media/2bzbgbfh/reasons-for-dismissal_poster.pdf)).
- Reviewers using the MLIT triage tool reported 24% less time spent on triage
  ([MLIT study, PMC13759603](https://pmc.ncbi.nlm.nih.gov/articles/PMC13759603/)).
  **Note:** This figure is another tool's published result, not Hindsight's.

## 3. Workflow: Before vs After Hindsight

| Step | Without Hindsight (Raw Statistical Alerts) | With Hindsight (Time-Locked Dossier Pipeline) |
|---|---|---|
| 1. Statistical alert intake | Analyst opens raw PRR / IC025 spreadsheet across hundreds of PTs per drug | Stage A filters drop known indication/product/progression artefacts with explicit audit reasons; remaining alerts enter a tracked workload funnel (`/funnel`, `/runs/{id}/funnel`) |
| 2. Known-label check | Analyst manually searches historical FDA labels valid at date `T` | Time-locked Label agent checks only the 4 safety sections (`Boxed Warning`, `Contraindications`, `Warnings and Precautions`, `Adverse Reactions`) and routes matches to `ALREADY_LABELED` |
| 3. Evidence gathering | Analyst pulls FAERS case profiles, PubMed abstracts, and co-suspect counts separately | Case profiler + Literature + Mechanism agents query exclusively through `TimeLockGateway` (`<= as_of`), storing immutable evidence hashes |
| 4. Confounding stress test | Ad-hoc manual subgroup checks, easy to overlook or rationalize | Skeptic locks falsifiable commitments *before* running the 7 statistical falsification tests (`indication_matched_prr`, `exclude_cosuspect`, `reporter_stratified`, `dechallenge_rechallenge`, `time_to_onset`, `duplicate_robust`, `stimulated_reporting`); failed commitments cap verdicts downward only |
| 5. Review & documentation | Free-text email/spreadsheet notes; hard to reconstruct exact data cutoff later | Dossier UI shows evidence citations, override attempts, append-only human decision log (`POST /dossiers/{id}/decisions`), and one-click JSON/Markdown Signal Record export marked `DRAFT, not reviewed` until a human signs off |
| 6. Workload honesty | Often reports "alerts removed" without counting unreviewed items | Workload funnel enforces exact sum invariant (`already_labeled + dismissed + monitored + sent_to_human + failed + not_reviewed_budget_cap == alerts_found`); `failed` and `not_reviewed_budget_cap` are never counted as work saved |

## 4. Model Cost per Replay (Recorded Local Pilot Runs)

Costs below are strictly API token charges recorded in saved pilot JSON files using
`gemini-3.1-flash-lite` (`configs/final.yaml` SHA-256:
`9c39484fe511752712e7236b8ab156bcd0c2f0f586d2bfb887f7a6700bd5dd3e`).

| Source File | Arm | Validity | Replays | Dossiers | Total Cost (USD) | Cost / Replay | Cost / Dossier | Implied Model Cost / Drug / Year (4 quarters) |
|---|---|---|---|---|---|---|---|---|
| `results/pilot_b3_3drugs_summary_v2.json` | `B3` | `arm_valid: true` (`0.0` role failure rate) | 3 | 21 | `$0.034607` | `$0.011536` | `$0.001648` | `$0.046143` |
| `results/pilot_b3f_commitments_3drugs.json` | `B3F` | `0` errors across 7 roles (`65` live, `32` cache hits) | 3 | 21 | `$0.049175` | `$0.016392` | `$0.002342` | `$0.065567` |
| `results/pilot_v2/hindsight_v1/B3/metrics.json` | `B3` (Postgres `parallel=4`) | `arm_valid: true` (`0.0` role failure rate, `0` 429s) | 6 | 40 | `$0.109108` | `$0.018185` | `$0.002728` | `$0.072740` |
| `results/pilot_v2/hindsight_v1/B3F/metrics.json` | `B3F` (Postgres `parallel=4`) | `arm_valid: true` (`0.0` role failure rate, `0` 429s) | 6 | 40 | `$0.080728` | `$0.013455` | `$0.002018` | `$0.053820` |
| `results/pilot_v2/hindsight_v1/B3F_RAND/metrics.json` | `B3F_RAND` (Postgres `parallel=4`) | `arm_valid: true` (`0.0` role failure rate, `0` 429s) | 6 | 40 | `$0.059385` | `$0.009898` | `$0.001485` | `$0.039592` |

**Important cost and latency caveats:**
- `pilot_v2` (`RUN 4`, `--max-rpm 14` on local PostgreSQL 15.20) showed `p95` latency of `952.32 s` (`B3`), `440.17 s` (`B3F`), and `422.07 s` (`B3F_RAND`) — exceeding `docs/EVAL_OBJECTIVE.md`'s `120 s` guardrail due to free-tier `14 RPM` throttling. High verifier rejection rates (`24.7%`–`72.5%`) were also observed and traced to ungrounded `E#` aliases and paraphrased quotes (prompt alias pinning fixed afterward; re-measurement pending).
- Earlier pilot `results/pilot_b3_3drugs_summary.json` (v1, `$0.034176` gateway / `$0.032701`
  journal) was marked **invalid** due to HTTP 429 failures and is excluded from clean estimates.
- These numbers cover **LLM API token costs only**. They exclude cloud hosting, Postgres
  operation, engineering/pharmacovigilance staff review time, validation studies, regulatory
  consulting, and data licensing.
- Market context: one commercial literature-monitoring vendor lists
  [`$25K` per drug per year](https://pv.insilicom.com/). That is a **different product**
  (continuous commercial literature monitoring), cited solely to indicate buyers budget for
  pharmacovigilance software — **not** as a claimed saving from Hindsight.

## 5. Governance Mapping: Seven CIOMS AI Principles

Mapped to the seven guiding principles in the CIOMS Working Group XIV report,
*Artificial Intelligence in Pharmacovigilance* (Dec 2025):

| # | CIOMS Principle | Hindsight Feature | Automated Test(s) | Known Gap (Honest) |
|---|---|---|---|---|
| 1 | **Risk-Based Approach** | Fixed alert budget (`K=10`), arm-specific depth (`B0`/`B1` stats vs `B3`/`B3F` debate + falsification), downward-only commitment verdict capping (`override_attempt`), and explicit `NEEDS_HUMAN` / `JUDGE_FAILED` non-fallback routing | `test_commitments.py`, `test_no_silent_judge_fallback.py`, `test_arch_task9_funnel.py` | No clinical severity stratification (e.g., IME/DME weighting) or prospective regulatory risk classification yet |
| 2 | **Human Oversight** | Append-only human decision table (`human_decisions`) authenticated with per-reviewer hashed tokens (`reviewer_id` derived strictly from token); `DRAFT, not reviewed` banner on signal records until human sign-off; human-only SrLC reference-set review (`/review`) | `test_arch_task7_human_decisions.py`, `test_arch_task8_signal_record.py`, `test_review_queue.py` | Zero real pharmacovigilance specialist / QPPV reviews collected so far; human-approved `reference_set.parquet` does not exist yet |
| 3 | **Validity and Robustness** | Time-locked gateway + property tests, 7 deterministic falsification tests, `Verifier` numeric/quote checks, retry with backoff + `Retry-After`, failed-step recovery worker, `arm_valid` invalidation if any role failure rate `> 0.02`, `NAMES_ONLY` memorization check, characterization snapshot | `test_time_lock_property.py`, `test_falsification.py`, `test_verifier.py`, `test_retry_and_failed_steps.py`, `test_invalid_manifest.py`, `test_arch_task3_worker.py`, `test_characterization_replay.py` | Live multi-replay (`N=4`) Postgres benchmark and full sealed dev/test evaluations have not yet been executed on an approved answer key |
| 4 | **Transparency** | Full step trace (`/runs/{id}/trace`), evidence bundle zip with Merkle proof, per-step receipts + Merkle root on runs, served model version logging (`ModelMismatchError`), signal record export (JSON & Markdown), `WhatThisDoesNotShow` UI disclosures, `claims_check.py` | `test_provenance.py`, `test_merkle.py`, `test_arch_task6_receipts.py`, `test_arch_task8_signal_record.py`, `test_model_integrity.py` | Underlying proprietary Gemini weights and pretraining corpus composition are closed-source; pretraining cutoff alone cannot rule out memorization (mitigated via `NAMES_ONLY`) |
| 5 | **Data Privacy** | Publicly released de-identified FDA FAERS aggregate/case tables only; no PHI/PII ingested; reviewer tokens stored strictly as SHA-256 hashes; secrets kept in untracked `.env`; Compose requires env DB password and does not publish port `5432` | `test_arch_task7_human_decisions.py`, `test_arch_task5_queued_runs.py` | No enterprise SSO, KMS rotation, encryption-at-rest verification, or formal HIPAA/GDPR privacy impact assessment for private sponsor ICSR data |
| 6 | **Fairness and Equity** | Deterministic disproportionality and stratification tools (`reporter_stratified`, `indication_matched_prr`, `exclude_cosuspect`); negative-control empirical null calibration scaffold; drug-level paired bootstrap CIs | `test_negative_controls.py`, `test_fair_comparison.py`, `test_stats.py` | No demographic subgroup equity evaluation (age, sex, race/ethnicity, country reporting disparity) on real outcomes yet; FAERS itself under-represents non-US and low-resource populations |
| 7 | **Governance and Accountability** | Pinned `configs/final.yaml` SHA-256 + `configs/commitments.yaml` SHA-256 checked before evaluation/API runs; `PROTOCOL.md` / `PROTOCOL_AMENDMENT.md` freeze rule; idempotent queued `POST /runs`; append-only human audit log; `claims_check.py` gate | `test_config_wiring.py`, `test_arch_task5_queued_runs.py`, `test_arch_task7_human_decisions.py`, `test_reveal_guard.py` | Formal QMS/SOPs, validation IQ/OQ/PQ, regulatory submission readiness, and GVP / 21 CFR Part 11 controls are **not** implemented |

## 6. Data & Licensing Cautions

- **UMLS / MedDRA:** The local UMLS index (`umls_pv.sqlite`) includes Category 3 MedDRA terms
  whose license limits use to internal research (requiring faculty supervision for students) and
  prohibits redistribution or publicly accessible systems. Keep UMLS files, indexes, and MedDRA
  text out of Git, evaluation results, and any public web demo.
- **No fabricated metrics:** Until two human reviewers approve `data/reference_set.parquet` and
  the sealed evaluation runs complete, Hindsight reports **zero** accuracy/sensitivity claims.
