# Prior Work & Positioning

Hindsight makes its AI state what would count against a signal before it runs a falsification test, then enforces that prediction in code inside a time-locked drug-safety replay.

**Positioning statement:** We found no prior system that combines code-enforced binding predictions with a time-locked pharmacovigilance replay and reports the override rate. Our search was not exhaustive; we do **not** claim to be the "first ever."

## Closely Related Work

| Existing work | Link | What it already does | Relation to Hindsight |
|---|---|---|---|
| Pace University study (SARD 2026, Abstract A-17) | [PDF](https://csis.pace.edu/~scha/SARD2026/Abstract/a17.pdf) | Agents locked to a past date using FAERS, historical labels, and PubMed, scored on 62 true warnings and 75 negative controls | Overlaps with "time-locked agents on FAERS" |
| Kansas State-led study (Dec 2026) | [arXiv:2612.41316](https://arxiv.org/html/2612.41316v1) | ~20.7M FAERS reports in Parquet/DuckDB with six evidence tools and two LLM agents | Overlaps with "multi-agent FAERS at scale" |
| Pre-confirmation signal detection (Dec 2026) | [arXiv:2612.11576](https://arxiv.org/pdf/2612.11576) | Trained model reporting 27–33× recall of standard statistics on emerging signals | Overlaps with "beating standard disproportionality" |
| POPPER (2025) | [arXiv:2502.09858](https://arxiv.org/html/2502.09858) | Agents that design and execute falsification tests with e-value error control | Overlaps with "agents that falsify"; Hindsight does not claim e-value error control |
| EvoSCM (2026) | [arXiv:2609.01526](https://arxiv.org/pdf/2609.01526) | Agents committing to predictions before running an experiment | Overlaps with "predictions made in advance" in general |
| A/B test guard (Dec 2026) | [arXiv:2612.31884](https://arxiv.org/html/2612.31884v1) | Locks an analysis plan and compares informing vs enforcing the plan | Overlaps with "inform vs enforce" in general |

## Supporting Methodology References

- **Evidence utilization gap:** [arXiv:2604.18805](https://arxiv.org/pdf/2604.18805) reports AI scientist agents gathering evidence and failing to use it in 68% of traces.
- **Limits of pre/post-cutoff evaluation:** [arXiv:2608.02985](https://arxiv.org/html/2608.02985) shows pre/post-cutoff splits are uninformative on their own; Hindsight therefore adds the `NAMES_ONLY` memorization check alongside masked-name (`M`) and placebo (`P`) arms and states plainly: *"We tested for memorization and cannot rule it out."*
