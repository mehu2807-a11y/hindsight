# Models

Exact served `modelVersion` verified live against Google AI Studio (`2026-12-25`). `ModelGateway` enforces `served_model == model_id` and fails immediately on mismatch (catching e.g. `gemini-2.5-flash` silently routing to `modelVersion='gemini-3.5-flash-lite'`).

| Role | Provider | Pinned Model ID | Verified `modelVersion` | Paid Rate (In/Out per 1M) | Documented Cutoff |
|------|----------|-----------------|-------------------------|---------------------------|-------------------|
| Triage | google | `gemini-3.1-flash-lite` | `gemini-3.1-flash-lite` (`1.07s`) | $0.25 / $1.50 | `2025-01-31` |
| Label | google | `gemini-3.1-flash-lite` | `gemini-3.1-flash-lite` (`1.07s`) | $0.25 / $1.50 | `2025-01-31` |
| Literature | google | `gemini-3.1-flash-lite` | `gemini-3.1-flash-lite` (`1.07s`) | $0.25 / $1.50 | `2025-01-31` |
| Skeptic | google | `gemini-4-hydrogen` | `gemini-4-hydrogen` (`1.50s`) | $1.50 / $7.50 | `2026-03-31` |
| Mechanism | google | `gemini-3.1-flash-lite` | `gemini-3.1-flash-lite` (`1.07s`) | $0.25 / $1.50 | `2025-01-31` |
| Advocate | google | `gemini-3.1-flash-lite` | `gemini-3.1-flash-lite` (`1.07s`) | $0.25 / $1.50 | `2025-01-31` |
| Judge (primary) | google | `gemini-4-hydrogen` | `gemini-4-hydrogen` (`1.50s`) | $1.50 / $7.50 | `2026-03-31` |
| Judge (secondary / abstention) | google | `gemini-3.5-flash-lite` | `gemini-3.5-flash-lite` (`4.33s`) | $0.30 / $2.50 | `2026-03-31` |
| Dossier Writer | google | `gemini-3.1-flash-lite` | `gemini-3.1-flash-lite` (`1.07s`) | $0.25 / $1.50 | `2025-01-31` |

Documented Judge cutoff for pre/post-cutoff split: **`2026-03-31`** (`29` of `652` pending SrLC candidate rows are dated strictly after `2026-03-31`; `67` are dated after `2025-01-31`).

**Why `gemini-2.5-flash` was removed:** live probing on `2026-12-25` showed Google returning `modelVersion='gemini-3.5-flash-lite'` when called with `gemini-2.5-flash` (silent aliasing across a cutoff shift from `2025-01-31` to `2026-03-31`). `gemini-3.1-flash-lite-preview` similarly resolved to `gemini-3.1-flash-lite`. Pinning exact served IDs (`gemini-3.1-flash-lite`, `gemini-4-hydrogen`, `gemini-3.5-flash-lite`) closes that integrity gap.
