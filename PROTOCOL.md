# Hindsight Evaluation Protocol

Frozen at commit: see `results/manifest.json` and the "frozen at" line below.

## Cohort

Novel drugs approved by the FDA in 2015–2016. The list is built from FDA's published novel drug approval lists and recorded in `docs/data.md`. The baseline paper used 69 such drugs: https://arxiv.org/html/2504.12052v3.

Split by drug into dev (30%) and test (70%) with a fixed seed. Written to `results/split.json`.

## Ground truth

FDA Drug Safety-related Labeling Changes (SrLC) database, covering January 2016 onward. Each positive is a human-verified `(drug, PT set, section, label date D)` entry, stored in `reference_set.parquet` (eval package only).

## Replay dates

Quarter ends from approval + 1 year through 2019-12-31 (configurable). Data in force at `T`: FAERS case versions with FDA receipt date `<= T - lag` (default lag 90 days to reflect FAERS quarterly public release delay; 0-day sensitivity check).

## Arms

| Arm | Description |
|-----|-------------|
| B0 | Evans PRR (PRR ≥ 2, chi-square ≥ 4, a ≥ 3) |
| B1 | IC025 > 0 |
| B2 | single LLM call triaging B1's signals, same inputs as Triage |
| B3 | full Hindsight |
| A1 | no Skeptic (ablation) |
| A2 | no Literature (ablation) |
| P | placebo: Literature and Mechanism evidence swapped with another drug's |
| M | masked names: drug name/synonyms → "Drug-<id>" in agent-visible text, class kept |

Alert budget: same `K` per drug per replay date across all arms. Default `K = 10`; sensitivity checks at `K = 5` and `K = 20`.

## Metrics

- Sensitivity: share of positives flagged (INVESTIGATE, or top K for statistical arms) at any replay date before `D`.
- Lead time: `D` minus first flag date, median with IQR.
- Precision@K: reported as a lower bound (unlabeled signals aren't proven false).
- Cost and latency: cost per dossier, wall-clock per replay.
- Bootstrap 95% CI over drugs (2,000 resamples) for every metric; paired bootstrap for B3 vs B1.

## Leak controls

- Leak probe: before each drug's replay, ask the model (no tools, no context) whether it knows of FDA label changes for this drug, and which. Mark a positive as "probe-known" if the model names the event. Report metrics for probe-known and probe-unknown positives separately.
- Post-cutoff cohort (descriptive only; does **not** prove zero leakage, see [arXiv:2608.02985](https://arxiv.org/html/2608.02985)): SrLC changes dated after the latest stated training cutoff among models used, reported alongside the `NAMES_ONLY` memorization check and masked-name (`M`) arm. We tested for memorization and cannot rule it out.

## Test-set rule

The test set must not be run until the humans commit the frozen protocol. Enforced with the `PROTOCOL_FROZEN_COMMIT` env check.

## Outputs

- `results/<protocol_id>/<arm>/metrics.json` and per-item CSVs.
- `results/manifest.json` with hashes, git commit, model IDs, timestamps.
- `make reproduce-eval` regenerates every table from the cache.

## EVIDENCE.md

Generated from the results with a template. For each metric it states what it shows, what it doesn't show, and its known biases (reporting biases in FAERS, ground-truth incompleteness, small samples).

---

**Wording rules** (see `docs/claims-style.md`):
- "Dev set" and "test set" are never mixed.
- Precision is always called a lower bound.
- "One outside reviewer is not clinical validation."
- "Sealed predictions cannot be evaluated yet."

Frozen at commit: `<to be filled by humans>` — commit hash posted to team chat as timestamp.
