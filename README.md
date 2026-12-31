# Hindsight

[![CI](https://github.com/mehu2807-a11y/hindsight/actions/workflows/ci.yml/badge.svg)](https://github.com/mehu2807-a11y/hindsight/actions/workflows/ci.yml)
[![Nightly Fresh Clone](https://github.com/mehu2807-a11y/hindsight/actions/workflows/nightly-fresh-clone.yml/badge.svg)](https://github.com/mehu2807-a11y/hindsight/actions/workflows/nightly-fresh-clone.yml)

**181 backend tests** run in CI, including the time-lock property test.

Would our AI agents have caught this drug's side effect before the FDA did?

Hindsight replays pharmacovigilance history at any historical date under a strict **time lock**, investigates drug–event signals with a multi-agent team, and scores itself against FDA label changes that actually happened later.

Three guarantees:
- **Time-locked** — every tool call carries an `as_of` date; a gateway refuses any data dated after it, with an audit log.
- **Evidence-locked** — numbers come only from deterministic code; every claim cites a SHA-256 evidence ID and verbatim quote, checked mechanically by a Verifier.
- **Memorization-checked (not leak-free)** — names-only Judge probe (`NAMES_ONLY`), masked-name arm (`Drug-<id>`), and placebo arm (`P`). We tested for memorization and cannot rule it out; pre/post-cutoff splits are reported only as descriptive context, not proof of zero leakage ([arXiv:2608.02985](https://arxiv.org/html/2608.02985)).

## Frontends

- **`web/` (primary workbench):** Next.js 16.5.3 + React 19.3.1 + Recharts 3.11.3 (`http://127.0.0.1:3000/`).
- **`site/` (zero-build customer portal):** Standalone HTML/CSS/JS showcase & interactive workflow UI served directly by FastAPI at `http://127.0.0.1:8000/portal/`.

**Live demo:** https://hindsight-q9vv.onrender.com (no sign-in or API key; the first load can be slow if the free server was asleep)

## What has and has not been measured

| Setup | Investigate | Monitor | Dismiss | Already labeled | Cost |
|---|---|---|---|---|---|
| `B1` statistics only | 43 | 0 | 0 | 0 | $0.00 |
| `B3` multi-agent team | 20 | 19 | 1 | 4 | $0.109 |
| `B3F` agents + binding tests | 16 | 17 | 7 | 4 | $0.081 |
| `B3F_RAND` agents + random tests (control) | 16 | 24 | 0 | 4 | $0.059 |

This is a **development pilot** (3 drugs, 2 past dates, real FDA reports, `gemini-3.1-flash-lite`), read from `results/pilot_v2`. It shows how the setups behave, **not how accurate they are**. Sensitivity, precision and lead time are unmeasured because the FDA label-change reference set still needs human review. See [EVIDENCE.md](EVIDENCE.md).

## Deploy

One container serves the website and API with no API keys. On Render: **New > Blueprint**, then select this repo (`render.yaml`). Anywhere else: `docker build -t hindsight-demo . && docker run -p 3000:3000 hindsight-demo`.

## 2-minute quickstart (no keys, replay mode)

```bash
make demo            # build and start Docker Compose (creates a random local DB password in .env)
open http://localhost/
```

The Time Machine opens on a drug with real pilot decisions; **Pilot Results** compares all four setups. See `JUDGES.md` for 1-, 5-, and 15-minute paths.

## Full setup

```bash
make data            # download FAERS quarters (2012Q4+), build DuckDB/Parquet as-of views
make eval            # run the evaluation harness across arms (supports GOOGLE_API_KEY, ANTHROPIC_API_KEY, or OPENAI_API_KEY)
make reproduce-eval  # regenerate tables and EVIDENCE.md from cached results
make demo-kill       # start a durable run, SIGKILL a worker mid-step, verify resume
make verify-bundle BUNDLE=path/to/evidence_bundle.zip
```

Installable Python library (`hindsight-pv`) for standalone gateway & disproportionality stats:

```bash
pip install ./backend
```

See `ARCHITECTURE.md` for the repo map, `PROTOCOL.md` for the evaluation design, `docs/EVAL_OBJECTIVE.md` for the tuning objective, `docs/prior_work.md` for prior work positioning, `DATA.md` for verified data formats, `AUDIT_REPORT.md` for the audit report, and `EVIDENCE.md` for metric limitations.

## Prior Work (Summary)

Hindsight makes its AI state what would prove it wrong before it looks, then holds it to that. We found no prior system that combines code-enforced binding predictions with a time-locked drug-safety replay; see [docs/prior_work.md](docs/prior_work.md) for full details.

| Existing work | What it already does |
|---|---|
| [Pace University SARD 2026 (A-17)](https://csis.pace.edu/~scha/SARD2026/Abstract/a17.pdf) | Time-locked agents on FAERS, old labels, and PubMed |
| [Kansas State-led study (`arXiv:2612.41316`)](https://arxiv.org/html/2612.41316v1) | ~20.7M FAERS reports in Parquet/DuckDB with multi-agent tools |
| [Pre-confirmation detection (`arXiv:2612.11576`)](https://arxiv.org/pdf/2612.11576) | Trained emerging-signal detector reporting 27–33× recall |
| [POPPER (`arXiv:2502.09858`)](https://arxiv.org/html/2502.09858) | Agents designing falsification tests with error control |
| [EvoSCM (`arXiv:2609.01526`)](https://arxiv.org/pdf/2609.01526) | Pre-experiment agent predictions |
| [A/B test guard (`arXiv:2612.31884`)](https://arxiv.org/html/2612.31884v1) | Locked analysis plan comparing inform vs enforce |

---

**Research tool. Signals are hypotheses, not causal findings. Not medical advice.**  
See `SAFETY.md`.
