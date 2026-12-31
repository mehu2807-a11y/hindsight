# Hindsight

**Test drug-safety AI on the past before you trust it with patients.**

[![CI](https://github.com/mehu2807-a11y/hindsight/actions/workflows/ci.yml/badge.svg)](https://github.com/mehu2807-a11y/hindsight/actions/workflows/ci.yml)
[![Nightly Fresh Clone](https://github.com/mehu2807-a11y/hindsight/actions/workflows/nightly-fresh-clone.yml/badge.svg)](https://github.com/mehu2807-a11y/hindsight/actions/workflows/nightly-fresh-clone.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

[**Live demo**](https://hindsight-q9vv.onrender.com) · [Architecture](ARCHITECTURE.md) · [Evidence](EVIDENCE.md) · [Guide for judges](JUDGES.md)

Hindsight takes a drug back to a past date and gives a team of AI agents only the FDA reports, labels and papers available then. The agents debate each possible side effect and decide whether to investigate, monitor or dismiss it. Every decision comes with a case file you can inspect and download.

The demo needs no sign-in or API key. The first load can be slow if the free server was asleep.

![Time Machine showing agent decisions for panobinostat on 31 March 2016](docs/images/time-machine.png)

## Why it exists

Drug side effects often surface in public reports before the label changes. AI agents could help safety teams find them sooner, but testing those agents on past cases is easy to get wrong:

| Problem | What Hindsight does |
|---|---|
| Today's data contains the answer | A gateway refuses any record dated after the replay date and logs every request |
| Models make up numbers and quotes | Statistics come from code, and a verifier checks agents' quotes and numbers against stored evidence |
| Agents explain away bad results | Agents say what would prove them wrong before they test it, and code enforces the outcome |
| Models may remember the answer | Name-only, masked-name and placebo setups test for memorisation, but cannot rule it out |

## What you can do

- **Time Machine:** move through past quarters and see how decisions change as reports arrive.
- **Pilot Results:** compare four setups signal by signal, from statistics alone to the full agent team.
- **Dossiers:** read the Skeptic, Advocate and Judge debate, then download the evidence.
- **Agent Trace:** follow each step with its cost, timing, retries and checks.

![Case file for a thrombocytopenia signal](docs/images/case-file.png)

## How it works

```mermaid
flowchart LR
  D[FDA reports, labels, papers] --> G[Time-lock gateway]
  G --> S[Statistics]
  S --> A[Agents debate]
  A --> T[Binding tests]
  T --> J[Judge]
  J --> V[Verifier]
  V --> C[Case file]
```

Each step is saved to a journal, so a crashed run resumes without repeating finished work. See [ARCHITECTURE.md](ARCHITECTURE.md) for the full design.

**Stack:** Python, FastAPI, DuckDB, PostgreSQL, Next.js, React and Gemini.

## Results so far

A development pilot covered 3 drugs at 2 past dates, using real FDA reports:

| Setup | Investigate | Monitor | Dismiss | Already labeled | Model cost |
|---|---|---|---|---|---|
| Statistics only (`B1`) | 43 | 0 | 0 | 0 | $0.00 |
| Agent team (`B3`) | 20 | 19 | 1 | 4 | $0.109 |
| **Agents with binding tests (`B3F`)** | **16** | **17** | **7** | **4** | **$0.081** |
| Agents with random tests, as a control (`B3F_RAND`) | 16 | 24 | 0 | 4 | $0.059 |

The time lock blocked 50 of 50 attempts to read future data in our own attack suite, and the system handled 6 of 6 injected faults.

**Accuracy has not been measured yet.** These results show how the setups behave, not whether their decisions were right. In a separate live run, only 5 of 10 decisions matched the pilot. [EVIDENCE.md](EVIDENCE.md) lists the source and limits of every number.

## Run it locally

You need Docker with Compose, and `make`. No API key is required.

```bash
git clone https://github.com/mehu2807-a11y/hindsight.git
cd hindsight
make demo
```

Then open `http://localhost/`.

<details>
<summary><strong>Run without Compose, or deploy it</strong></summary>

One container serves both the website and the API:

```bash
docker build -t hindsight-demo .
docker run -p 3000:3000 hindsight-demo
```

On Render, choose **New > Blueprint** and select this repository. The settings are in `render.yaml`.
</details>

<details>
<summary><strong>Work with the full FDA dataset</strong></summary>

| Command | What it does |
|---|---|
| `make data` | Downloads the FDA quarterly files and builds the database |
| `make eval` | Runs the evaluation; needs a Google, Anthropic or OpenAI key |
| `make reproduce-eval` | Rebuilds the results tables from cached results |
| `make demo-kill` | Kills a worker mid-run and checks that the run resumes |
| `make verify-bundle BUNDLE=path/to/evidence_bundle.zip` | Checks a downloaded evidence file |
| `make ci` | Runs linting, type checks, tests and the published-number check |

The gateway and statistics also install as a Python library: `pip install ./backend`.
</details>

## Repository layout

| Path | Contents |
|---|---|
| `backend/` | API, agents, time-lock gateway, statistics, verifier and tests |
| `web/` | Next.js website |
| `site/` | Static portal served by the API |
| `configs/` | Agent setups and evaluation settings |
| `data/`, `results/`, `ledger/` | Demo data, recorded results and sealed predictions |
| `scripts/` | Data, evaluation and verification commands |
| `docs/` | Reference documents and reports |

## Documentation

- **Method:** [evaluation protocol](PROTOCOL.md), [amendments](PROTOCOL_AMENDMENT.md), [data sources](docs/data.md), [models](docs/models.md), [glossary](docs/glossary.md)
- **Review:** [evidence](EVIDENCE.md), [audit report](docs/reports/audit-report.md), [related work](docs/prior_work.md)
- **Policies:** [safety and intended use](docs/safety.md), [third-party credits](docs/third-party.md), [AI-assisted development](docs/ai-usage.md)

## Roadmap

1. Review the 547 candidate FDA label changes by hand.
2. Freeze the protocol and run one sealed test to measure accuracy.
3. Ask an outside drug-safety professional to review case files blind.

## License

[MIT](LICENSE)

**Research tool. Signals are hypotheses, not causal findings. Not medical advice.**
