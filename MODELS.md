# Models

Record each model's exact ID, provider, parameters, and stated training cutoff here. The leak controls (leak probe, post-cutoff cohort) depend on the stated training cutoff.

| Role | Provider | Model ID | Parameters | Paid Rate (In/Out per 1M) | Stated training cutoff |
|------|----------|----------|------------|---------------------------|------------------------|
| Triage | google | gemini-3.1-flash-lite-preview | temperature 0, max_tokens 1024 | $0.25 / $1.50 | 2025-01-31 |
| Label | google | gemini-3.1-flash-lite-preview | temperature 0, max_tokens 1024 | $0.25 / $1.50 | 2025-01-31 |
| Literature | google | gemini-3.1-flash-lite-preview | temperature 0, max_tokens 1024 | $0.25 / $1.50 | 2025-01-31 |
| Skeptic | google | gemini-2.5-flash | temperature 0, thinkingBudget 0 | $0.30 / $2.50 | 2025-01-31 |
| Mechanism | google | gemini-3.1-flash-lite-preview | temperature 0, max_tokens 1024 | $0.25 / $1.50 | 2025-01-31 |
| Advocate | google | gemini-3.1-flash-lite-preview | temperature 0, max_tokens 1024 | $0.25 / $1.50 | 2025-01-31 |
| Judge | google | gemini-2.5-flash | temperature 0, thinkingBudget 0 | $0.30 / $2.50 | 2025-01-31 |
| Dossier Writer | google | gemini-3.1-flash-lite-preview | temperature 0, max_tokens 1024 | $0.25 / $1.50 | 2025-01-31 |

Latest stated training cutoff across active Google Gemini roles: `2025-01-31` (`MODEL_CUTOFF_GOOGLE`). (Also supports `anthropic` `2025-03-31` and `openai` `2023-10-31` via env overrides.)
Post-cutoff evaluation cohort selects FDA SrLC label changes dated strictly after the latest configured cutoff (`2025-01-31` / `2025-03-31`).

Set via env vars `MODEL_PROVIDER_*`, `MODEL_ID_*`, `MODEL_CUTOFF_GOOGLE`, `MODEL_CUTOFF_ANTHROPIC`, and `MODEL_CUTOFF_OPENAI` (and `GOOGLE_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`).
Spending cap: set in `.env` via `BUDGET_TOKENS` and `BUDGET_COST_USD` (never commit keys).
