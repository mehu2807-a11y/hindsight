# Architecture

Generated directly from the declared pipeline DAGs (`configs/pipelines/*.yaml`) and verified
against the live codebase. See `/architecture/pipelines` on the FastAPI server for the JSON
representation used by the UI.

## Diagram ("Hindsight in one picture")

```mermaid
flowchart LR
  subgraph Offline["Offline ingest (make data)"]
    SRC[FAERS / DailyMed / PubMed / SrLC] --> ING[Parsers + dedupe] --> STORE[(DuckDB + Parquet<br/>56Q DEMO..RPSR + THER)]
  end

  subgraph Replay["Production replay path (Workflow.replay + shared @step functions)"]
    GW["TimeLockGateway (gateway/time_lock.py)<br/>as_of wall + evidence SHA-256 + audit"]
    SHARED["Shared @step handlers (migrated):<br/>case_view, miner"]
    INLINE["Workflow.replay inline stages (remaining):<br/>stage_a_filter, profiler, triage, label, lit,<br/>mechanism, skeptic, commitments, falsify,<br/>advocate, judge, enforce, write"]
    ENG["Durable StepJournal + real worker<br/>(orchestrator/journal.py, worker.py)"]
    STORE --> GW --> SHARED --> INLINE
    ENG --> SHARED
    INLINE --> ENG
  end

  subgraph Eval["Eval process (separate capability)"]
    GT["GroundTruthReader (eval/ground_truth.py)<br/>no shared base class with replay"] --> SCORE["Metrics, CIs, Empirical Null"]
  end

  INLINE --> LEDGER[(Sealed ledger + Merkle root)]
  LEDGER --> SCORE
  LEDGER --> API[Read-only FastAPI + reveal guard] --> UI[Next.js UI]
  SCORE --> API
```

## Module Layout

| Package | Responsibility |
|---|---|
| `hindsight/timelock/view.py` | SQL-enforced DuckDB `AsOfView` locking `cases`, `drug`, `reac`, `outc`, `indi`, `rpsr`, `ther`, `labels`, and `pubmed` to `T - lag_days`, plus a `dropped_future_second_line` counter. |
| `hindsight/timelock/evidence.py` | Standalone content-addressed `EvidenceStore` (`SHA-256` IDs + multi-date `evidence_seen` visibility wall). |
| `hindsight/timelock/audit.py` | Standalone append-only `AuditLog` and time-lock receipt builder. |
| `hindsight/tests_stat/falsification/*.py` | 7 individual falsification test modules (`indication_matched_prr`, `exclude_cosuspect`, `reporter_stratified`, `dechallenge_rechallenge`, `time_to_onset`, `duplicate_robust`, `stimulated_reporting`). |
| `hindsight/pipeline/{registry,context,dag,runner,case_file}.py` | `@step(name, version)` registry, typed `StepContext`, YAML DAG loader with cycle checks, `<100`-line `replay_dag(view=...)`, and shared `CaseFile`. |
| `hindsight/pipeline/steps/*.py` | 15 typed, registered steps (`case_view`, `miner`, `stage_a_filter`, `triage`, `rank`, `label`, `literature`, `mechanism`, `lessons`, `skeptic`, `falsify`, `advocate`, `judge`, `verify`, `write`). |
| `hindsight/provenance/{receipts,merkle}.py` | Signed per-step receipts with `model_served` mismatch enforcement and domain-separated SHA-256 Merkle proofs; `step_content_key` excludes `run_id` for cross-run cache keys while production `StepJournal` keys include `run_id`. |
| `hindsight/ledger/sealed.py` | Sealed `predictions.json` + `.sha256` + `merkle_root`, verified offline via `scripts/verify_bundle.py --ledger-merkle-root`. |
| `hindsight/eval/ground_truth.py` | Isolated `GroundTruthReader` (no inheritance from `TimeLockGateway` or `AsOfView`, blocked outside `open_for_eval()`). |
| `hindsight/eval/reveal.py` | Single reveal guard allowing ground-truth reveal **only** for sealed runs with `T + 24 months <= data_end_date`. |
| `hindsight/orchestrator/worker.py` | Claims pending or expired-lease steps from the journal, looks up the handler in the registry, rebuilds typed input from `input_json`, executes it, and completes (or fails) the step. Zero placeholder completions. |

## Declared Pipeline DAGs (`configs/pipelines/*.yaml`)

| Arm | Uses LLM | Topological Steps |
|---|---|---|
| `B0` | No | `case_view` → `miner` → `rank (evans_signal)` |
| `B1` | No | `case_view` → `miner` → `stage_a_filter (ic025)` → `rank (ic_signal)` |
| `B2` | Yes | `case_view` → `miner` → `stage_a_filter (ic025)` → `triage` → `write` |
| `B3` | Yes | `case_view` → `miner` → `stage_a_filter` → `triage` → `[label, literature, mechanism]` → `skeptic` → `advocate` → `judge` → `verify` → `write` |
| `B3F` | Yes | `B3` + `falsify (mode: agent)` between `skeptic` and `advocate` |
| `B3F_ALL` | Yes | `B3` + `falsify (mode: all)` (all 7 tests) |
| `B3F_RAND` | Yes | `B3` + `falsify (mode: rand)` (seeded `k` random tests) |
| `B3F_ABSTAIN` | Yes | `B3F` + dual pinned Judge (`enable_dual_judge: true` → `NEEDS_HUMAN` on disagreement) |
| `B3FM` | Yes | `B3F` + `lessons` (time-locked `source_date <= T`) before `skeptic` |
| `A1` | Yes | `B3` with `skeptic` disabled |
| `A2` | Yes | `B3` with `literature` disabled |
| `P` | Yes | `B3` with placebo `literature`/`mechanism` |
| `M` | Yes | `B3` with masked drug names in `label`/`literature`/`mechanism` |

Live DAG JSON endpoint: `GET /architecture/pipelines`.

## Step Journal & Real Worker Recovery

- `steps` table stores `(run_id, step_name, step_version, input_hash, input_json, status, attempt, lease_expiry, output, error, model_id, served_model, tokens, cost, timing_ms, queue_ms, model_ms, tool_ms, receipt_hash, cache_hit, verifier_passed, verifier_failures)`.
- **Production step keys DO include `run_id`** (`input_hash(run_id, ...)` in `Workflow.replay`), isolating each run's journal rows and replay audit trail. Separate LLM response cache keys (`ModelGateway._cache_key`) and experimental `provenance/receipts.py:step_content_key` exclude `run_id` so identical prompts share cache hits across runs.
- Postgres uses `SELECT ... FOR UPDATE SKIP LOCKED`.
- `scripts/demo_kill.py` supports:
  - `--backend postgres-direct`: **verified live on PostgreSQL 15.20** (`127.0.0.1:5432`, 2 concurrent real OS worker processes using `SELECT ... FOR UPDATE SKIP LOCKED`, killing the holder mid-step, reclaiming at `attempt=2`, executing real `case_view`, `baseline_merkle_root == resumed_merkle_root == e44350289315403ddbc8ee1290f046ea42e220990a75b54d322fc6c31f3f6dac`, `upstream_llm_calls: 1`, `cache_hits: 1`).
  - `--backend postgres`: 2-worker `docker compose` + `docker kill` proof (requires a host with Docker/WSL2; WSL2/Docker Desktop requires admin elevation and a reboot on Windows).
  - `--backend sqlite`: local multi-process subprocess fallback.

## Capability Separation & Static Checks

- `import-linter` (`backend/pyproject.toml`): blocks `agents`, `gateway`, `ledger`, `memory`, `orchestrator`, `pipeline`, `profiler`, `provenance`, `stats`, `tests_stat`, `timelock`, and `verifier` from importing `hindsight.data.srlc` or `hindsight.eval`; blocks `api` from importing `hindsight.data.srlc`, `hindsight.eval.reference`, or `hindsight.eval.ground_truth`.
- Ruff `C901` (`max-complexity = 15`) and `PLR0915` (`max-statements = 60`) are enabled in `backend/pyproject.toml` and enforced strictly with zero ignores on all refactored architecture packages in CI (`.github/workflows/ci.yml`).
- Static & runtime leak verification: `scripts/run_leak_hunter.py` (a **fixed 50-case attack suite**, NOT an autonomous adversarial agent; `50/50` post-`T` attempts blocked, `results/leak_hunter.json`) and `test_timelock_wall.py` (planted future rows in every table, `dropped_future_second_line == 0`).

## Scaling Notes (Verified on Real PostgreSQL 15.20)

- Installed official EnterpriseDB **PostgreSQL 15.20** (`postgres:15` parity with `docker-compose.yml` and CI; SHA-256 verified) outside the repo at `D:\Claude\Hackathon-hindsight\postgres` and ran against `127.0.0.1:5432`. (Docker Desktop/WSL2 requires Administrator elevation and a Windows reboot, unavailable in this non-elevated shell.)
- Latency-simulating **PostgreSQL 15.20** benchmark (`scripts/benchmark_scalability.py --simulate-latency --tasks 8`, `1–3 s` simulated LLM latency + `5%` HTTP `429`s, saved in `results/scalability.json`):
  - `1 worker`: `112.74s` (`0.071` dossiers/s, `p50=14,176 ms`, `p95=16,934 ms`, `54` attempts, `6` injected 429s)
  - `2 workers`: `55.93s` (`0.143` dossiers/s, `2.02x`, `p50=13,845 ms`, `p95=14,570 ms`, `50` attempts, `2` injected 429s)
  - `4 workers`: `28.34s` (`0.282` dossiers/s, `3.98x`, `p50=12,305 ms`, `p95=16,439 ms`, `50` attempts, `2` injected 429s)
  - `8 workers`: `13.14s` (`0.609` dossiers/s, `8.58x`, `p50=10,998 ms`, `p95=12,831 ms`, `49` attempts, `1` injected 429s)
  - Note: the `8.58x` ratio vs `1` worker reflects fewer random 429 retries at `8w` (`1` vs `6` at `1w`); scaling is effectively linear with worker count for I/O-bound LLM calls.
  - Note: in that benchmark's `FakeAdapter` fixture, the `"Abstracts"` key matched the Judge prompt ahead of `"decision (INVESTIGATE"`, triggering 2 schema repair calls and deterministic fallback (without affecting Postgres locking/concurrency); `demo_kill.py --backend postgres-direct` is the dedicated lease-reclaim proof.

## Migration Status (Honest Disclosure)

- **`Workflow.replay` (`backend/hindsight/orchestrator/workflows.py`) is the production path** used by `make_eval.py`, `make_ledger.py`, `api/app.py`, and `benchmark_scalability.py`.
- **Migrated to shared `@step` handlers (called by both `Workflow.replay` and `worker.py`):** `case_view` and `miner` (verified byte-identical against `test_characterization_replay.py`).
- **Remaining inline stages in `Workflow.replay`:** `stage_a_filter`, `profiler`, `triage`, `label`, `literature`, `mechanism`, `skeptic`, `commitments`, `falsify`, `advocate`, `judge`, `enforce`, `write`.
- **`pipeline/runner.py:replay_dag` is experimental** — it runs `B0`/`B1` over the SQL-enforced `AsOfView` and YAML DAG loader, and the full evaluation harness has not yet been migrated onto it.
- All 15 `@step` modules, YAML DAG loader, SQL `AsOfView`, split `timelock/` + `tests_stat/falsification/`, isolated `GroundTruthReader`, provenance receipts, Merkle roots, reveal guard, and real worker execution are implemented and unit-tested.
- Agent ablation tables comparing `B3F` with/without `Advocate` and `Mechanism` on dev will be populated once human-approved `data/reference_set.parquet` exists.
