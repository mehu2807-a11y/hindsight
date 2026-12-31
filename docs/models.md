# Models

Exact served `modelVersion` verified live against Google AI Studio (`2026-12-25`). `ModelGateway` enforces `served_model == model_id` and fails immediately on mismatch (catching e.g. `gemini-2.5-flash` silently routing to `modelVersion='gemini-3.5-flash-lite'`).

| Role | Provider | Pinned Model ID | Verified `modelVersion` | Paid Rate (In/Out per 1M) | Documented Cutoff |
|------|----------|-----------------|-------------------------|---------------------------|-------------------|
| Triage | google | `gemini-3.1-flash-lite` | `gemini-3.1-flash-lite` (`0.59s`) | $0.25 / $1.50 | `2025-01-31` |
| Label | google | `gemini-3.1-flash-lite` | `gemini-3.1-flash-lite` (`0.59s`) | $0.25 / $1.50 | `2025-01-31` |
| Literature | google | `gemini-3.1-flash-lite` | `gemini-3.1-flash-lite` (`0.59s`) | $0.25 / $1.50 | `2025-01-31` |
| Skeptic | google | `gemini-3.1-flash-lite` | `gemini-3.1-flash-lite` (`0.59s`) | $0.25 / $1.50 | `2025-01-31` |
| Mechanism | google | `gemini-3.1-flash-lite` | `gemini-3.1-flash-lite` (`0.59s`) | $0.25 / $1.50 | `2025-01-31` |
| Advocate | google | `gemini-3.1-flash-lite` | `gemini-3.1-flash-lite` (`0.59s`) | $0.25 / $1.50 | `2025-01-31` |
| Judge (primary) | google | `gemini-3.1-flash-lite` | `gemini-3.1-flash-lite` (`0.59s`) | $0.25 / $1.50 | `2025-01-31` |
| Judge (secondary / abstention) | google | `gemini-3.5-flash-lite` | `gemini-3.5-flash-lite` (`0.75s`) | $0.30 / $2.50 | `2026-03-31` |
| Judge (comparison) | google | `gemini-4-hydrogen` | `gemini-4-hydrogen` (`1.50s`; Free Tier capped at `20 RPD`) | $1.50 / $7.50 | `2026-03-31` |
| Dossier Writer | google | `gemini-3.1-flash-lite` | `gemini-3.1-flash-lite` (`0.59s`) | $0.25 / $1.50 | `2025-01-31` |

Documented Judge cutoff (descriptive metadata only): **`2025-01-31`** (`67` of `652` legacy pending SrLC candidate rows are dated strictly after `2025-01-31`, vs `29` after `2026-03-31`). Note: confirm `gemini-3.1-flash-lite`'s official cutoff directly with Google before freezing `PROTOCOL_FROZEN_COMMIT`. Pre/post-cutoff splits do **not** prove absence of leakage ([arXiv:2608.02985](https://arxiv.org/html/2608.02985)); memorization is probed via the `NAMES_ONLY` arm and masked-name (`M`) arm as a secondary check. **We tested for memorization and cannot rule it out.**

**Why `gemini-4-hydrogen` was moved from primary to comparison:** during the live 3-drug dev `B3` pilot (`2026-12-25`), `gemini-4-hydrogen` hit Google AI Studio's Free Tier cap (`generativelanguage.googleapis.com/generate_content_free_tier_requests`, limit `20`/day, HTTP `429`), triggering `JUDGE_FAILED` cleanly (zero silent fallback). Switching primary `skeptic`/`judge` to `gemini-3.1-flash-lite` avoids the 20-RPD cap.

**Why `gemini-2.5-flash` was removed:** live probing on `2026-12-25` showed Google returning `modelVersion='gemini-3.5-flash-lite'` when called with `gemini-2.5-flash` (silent aliasing across a cutoff shift from `2025-01-31` to `2026-03-31`). `gemini-3.1-flash-lite-preview` similarly resolved to `gemini-3.1-flash-lite`.
