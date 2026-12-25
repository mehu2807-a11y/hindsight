# Safety and intended use

## Intended use

Hindsight is a research tool for pharmacovigilance signal investigation. It replays FAERS data at historical dates under a time lock and produces ranked signal dossiers for review by qualified safety professionals.

## What we do not claim

- We do not claim causality. FAERS-based disproportionality generates hypotheses only (FDA data-mining white paper: https://www.fda.gov/science-research/data-mining/data-mining-fda-white-paper).
- We do not claim clinical validity or medical advice.
- We do not claim real-world adoption.
- We do not claim certainty about "false positives." An unlabeled signal may still be real.
- Precision is reported as a lower bound because an unlabeled signal may still be real.
- Sealed predictions cannot be evaluated until future label changes occur.

## Not medical advice

A permanent banner appears in the UI and in the README: "Research tool. Signals are hypotheses, not causal findings. Not medical advice."

## PII

FAERS public data is de-identified. We never show free-text narratives (not in the quarterly files anyway) and never enrich the data with outside identifiers.

## Prompt-injection defence

Abstracts and label text are treated as data, never as instructions. Untrusted text is wrapped in clear delimiters; instruction-like content is stripped or neutralised and logged; tools are never executed based on retrieved text.
