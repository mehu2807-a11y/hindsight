# Architecture

## Diagram ("Hindsight in one picture")

```mermaid
flowchart TD
    FAERS[FAERS quarterly ASCII] -->|parse, dedupe| DuckDB[(DuckDB + Parquet<br/>partitioned by quarter)]
    SrLC[FDA SrLC label changes] -->|human-approved| RefSet[(reference_set.parquet)]
    DailyMed[DailyMed SPL versions] --> LabelVers[label versions]
    PubMed[PubMed E-utilities] --> Lit[date-filtered records]
    DuckDB --> GW[Time-Lock Gateway<br/>as_of, audit log, evidence store]
    RefSet -.->|eval only, after run| Eval
    GW --> Sig[Signal Miner<br/>PRR, ROR, IC, chi-square]
    GW --> Prof[Case Profiler<br/>reporter mix, co-suspects,<br/>indications, duplicates]
    Sig --> Tri[Triage agent]
    Prof --> Tri
    Tri --> Lab[Label agent]
    Tri --> LitA[Literature agent]
    Tri --> Mech[Mechanism agent]
    Lab --> Skep[Skeptic agent]
    LitA --> Skep
    Mech --> Skep
    Skep --> Adv[Advocate agent]
    Adv --> Jud[Judge agent]
    Jud --> Ver[Verifier<br/>mechanical checks]
    Ver --> Wri[Dossier Writer]
    Wri --> Dos[Dossiers JSON + Markdown]
    GW --> Jour[Step journal (Postgres)<br/>leases, retries, resume]
    Dos --> API[FastAPI API]
    Dos --> UI[Next.js web app<br/>Time Machine, Dossier, Trace,<br/>Evaluation, Ledger]
    UI --> API
```

## Data flow

1. FAERS quarterly extracts (`DEMO`, `DRUG`, `REAC`, `OUTC`, `RPSR`, `INDI`) are parsed defensively, stored as Parquet partitioned by quarter, and queried through DuckDB views.
2. `as_of_cases(T)` returns, for each `caseid`, the single version with the highest `caseversion` whose `fda_dt <= T`, tie-broken by `primaryid`, excluding deleted cases. This is the only allowed way to read FAERS for replay results.
3. Every agent/tool call passes `as_of` through the Time-Lock Gateway, which refuses future-dated data, writes audit entries, and assigns stable `evidence_id`s (SHA-256 of content).
4. Statistics (PRR, ROR, IC/IC025, chi-square, time series) and profiler features are computed deterministically from the as-of case set.
5. Agents (Triage, Label, Literature, Skeptic, Mechanism, Advocate, Judge, Dossier Writer) reason over gateway outputs only, never computing statistics themselves. Each claim cites `evidence_id`s.
6. The Verifier checks every evidence ID, quote, number, and date; failures trigger one repair attempt, then the claim is dropped and logged.
7. The durable orchestrator runs the step journal on Postgres (`SELECT ... FOR UPDATE SKIP LOCKED`), with leases, retries, budgets, and resume-after-kill.
8. Dossiers are persisted; the API serves them plus replay-mode traces. The UI shows Time Machine, dossiers, traces, evaluation, ledger, and architecture pages.

## Step journal design

A `runs` table and a `steps` table store, for each step: status, attempt, a lease with expiry, input hash, output, error, cost, and timing. Workers claim steps with `SELECT ... FOR UPDATE SKIP LOCKED`. Every step is idempotent and keyed by `(run_id, step_name, input_hash)`. A killed worker's lease expires and another worker resumes the step. No Temporal or Celery; the whole engine lives in `backend/hindsight/orchestrator/`.

## Time-lock design

- `gateway/time_lock.py`: single entry point. Every method signature includes `as_of: date`.
- Every response carries `source_id`, `source_date`, `as_of`, and is stored in the evidence table with `evidence_id = SHA-256(content)`, full text, and the gateway audit log.
- `SrLC` and `reference_set` access is blocked for agents/replay; only the `eval` package reads them, and only after a run completes, enforced by capability separation (separable modules/imports).
- Hypothesis property tests prove no returned item has `source_date > as_of`.

## Agent contracts

Each agent:
- Has a versioned prompt in `agents/prompts/<agent>.vN.md`.
- Returns JSON validated against a Pydantic schema.
- Cites `evidence_id`s for every factual claim.
- Receives only gateway outputs.
- Has a per-call timeout and token budget.
- Never computes statistics itself; treats retrieved text as untrusted data inside delimiters.

## Failure handling

- Per-call timeouts, exponential backoff on 429/5xx, circuit breaker.
- Per-run budgets for tokens, cost (USD), and wall-clock; on exhaustion, stop gracefully with partial-result status.
- Verifier failure → one repair attempt; second failure drops the claim and logs it.
- Killed worker → lease expires → another worker resumes; cached LLM responses prevent duplicate spend.

## Scaling notes

- **Local SQLite WAL replay benchmark (`scripts/benchmark_scalability.py --tasks 8`, recorded in `results/scalability.json`)**:
  - `1 worker`: `0.3631s` total (`22.03` dossiers/s, `p50=47.04 ms`, `p95=59.97 ms`, cache hit `87.5%`, `resumed_runs=1`)
  - `2 workers`: `0.3763s` total (`21.26` dossiers/s, `p50=88.68 ms`, `p95=163.29 ms`, cache hit `100%`, `resumed_runs=1`)
  - `4 workers`: `0.3398s` total (`23.55` dossiers/s, `p50=125.66 ms`, `p95=258.57 ms`, cache hit `100%`, `resumed_runs=1`)
  - `8 workers`: `0.3734s` total (`21.43` dossiers/s, `p50=261.51 ms`, `p95=354.56 ms`, cache hit `100%`, `resumed_runs=1`)
  - Because `FakeAdapter` LLM calls take <1 ms, multi-worker local threads contend on SQLite's single-writer lock across nested agent pools; in production Postgres (`SELECT ... FOR UPDATE SKIP LOCKED`), multiple worker containers scale I/O-bound LLM steps without single-writer blocking.
- More workers: add worker containers to `docker-compose.yml`.
- Partitioned DuckDB + Zstd Parquet (`data/faers_parquet/`) for multi-year FAERS history.
- Postgres read replica for the API/UI read path.

## Cost per dossier

Recorded per step (tokens, cost, latency, cache hit/miss) and aggregated in the trace and `results/manifest.json`.
