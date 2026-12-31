# AUDIT_REPORT.md — Hindsight Audit & Remediation Status

**Date:** 2026-12-25 (post Phase 2 + Harsh Audit remediation)  
**Overall Readiness Verdict:** **ENGINEERING REMEDIATED — AWAITING EVIDENCE, COMMITS & DEPLOY** — core code defects (`F-01`..`F-09` including `F-06` Next.js `16.5.3` upgrade, plus harsh-audit fixes `C2` Stage A clinical filters, `H1`/`H2` Verifier hardening, `H3` multi-date `evidence_seen`, `H5` salt-stripped PubMed queries, `H6` 2 recovered DailyMed `setid`s, `H8` unified model config, `H10` 43-char rotated `ADMIN_TOKEN`) are fixed and verified (`49/49` pytest, `97` mypy strict files, `2/2` import-linter). **Remaining submission blockers are human-owned:** `reference_set.parquet` (652 pending SrLC rows), git commits/GitHub push + CI run, protocol freeze (`PROTOCOL_FROZEN_COMMIT`) + sealed test eval + leak arms, cloud deployment (`LIVE_URL`), 3-minute video, and Devpost `<=4` student team list.  
**Test-Set Seal:** **PARTIAL (1 pre-freeze smoke run disclosed)** — see `PROTOCOL_AMENDMENT.md` for `PALBOCICLIB` (`2018-06-30`, temp dir). Zero test-split drugs exist in `data/hindsight.db` or `data/eval_journal.db`.

## 1. Executive Summary

Counts from [requirements.csv](audit/requirements.csv) (`60` requirement rows):
- **Status**: `PASS = 44`, `PARTIAL = 9`, `FAIL = 0`, `NOT_VERIFIABLE = 7`
- **Priority**: `CRITICAL = 19`, `HIGH = 29`, `MEDIUM = 10`, `LOW = 2`

Core engineering is verified (`0` time-lock violations, `0` secret hits, FAERS `56/56` quarters ingested with `20.96M` DEMO rows / `17.95M` deduplicated cases, stats verified to `2.183e-11`, dedupe `60/60`, `49/49` pytest, `mypy --strict` clean across `97` files, `npm audit --omit=dev: 0` on Next.js `16.5.3`, `pip-audit: 0`). The critical remaining gaps are **evidence and submission gates** (`reference_set.parquet`, real evaluation metrics, git history/CI, Docker/cloud deploy, video).

## 2. CRITICAL & HIGH Findings

| ID | Severity | Area | Evidence | Proposed Fix (Phase 2) |
|---|---|---|---|---|
| F-01 | CRITICAL | `workflows.py:854` + `eval/metrics.py:194` | `self.model_gateway.stats` is cumulative across all replays sharing a `ModelGateway`, causing `O(N^2)` cost/token double-counting across dates and arms | Snapshot `model_gateway.stats` at start of `Workflow.replay(...)` and return exact per-replay deltas in `model_stats` |
| F-02 | CRITICAL | `eval/runner.py:49` vs `eval/metrics.py:164` | `probe_status[(d, pts[0])]` lacks `.lower()` while lookup uses `.lower()`, silently misclassifying uppercase PTs as `probe_unknown` | Normalize `pt.lower()` and probe all PTs in `pos.pt_set` |
| F-03 | CRITICAL | `eval/runner.py`, `eval/metrics.py`, `make_eval.py:306` | Missing per-item CSVs, missing `TWD`/`AUPRC`/`p50`/`p95`/`verifier_rejection_rate`, hardcoded `injection_summary={"total":20,"neutralized":20}`, missing `cohort_scope` on `baseline_reproduction` | Add CSV export, full metrics (`TWD`, `AUPRC_lb`, `p50`/`p95`, `verifier_rejection_rate`), real sanitizer measurement against fixture, and explicit `cohort_scope` |
| F-04 | CRITICAL | `.github/workflows/ci.yml` & `nightly-fresh-clone.yml` | Wrong `working-directory: ./hindsight/backend` and `./hindsight/web` (`hindsight/` IS the repo root); uses `npm install` instead of `npm ci`; masks audit failures with `\|\| true`; misses Playwright browser install | Fix working directories to `./backend` and `./web`, use `npm ci`, install Chromium, run Hypothesis `max_examples=1000`, surface real audit exit codes |
| F-05 | CRITICAL | `docker-compose.yml`, `web/Dockerfile`, `backend/Dockerfile` | `web/Dockerfile` runs `npm run dev`; `docker-compose.yml` omits `env_file`, `REPLAY_MODE=true` on `worker`, `./data`/`./results`/`./ledger` mounts, and hardcodes `NEXT_PUBLIC_API_URL=http://localhost:8000` | Switch `web/Dockerfile` to multi-stage/production `build` + `start` with build-arg `NEXT_PUBLIC_API_URL=/api`, fix `docker-compose.yml` mounts/env/healthchecks |
| F-06 | CRITICAL | `web/package.json` (`npm audit --omit=dev`) | **FIXED & VERIFIED:** upgraded `next@14.2.15` → `next@16.5.3`, `react@19.3.1`, `recharts@3.11.3`, `eslint@9` (`0` vulnerabilities) | Closed — verified with `tsc=0`, `eslint=0`, `next build`, and `test_playwright_smoke.py` |
| F-07 | HIGH | `backend/pyproject.toml` | `import-linter` contract omits `hindsight.gateway` from `source_modules` | Add `hindsight.gateway` to forbidden contract |
| F-08 | HIGH | `orchestrator/workflows.py` & `eval/` | Missing configurable Stage A/B hyperparameters (`a_min`, `ic025_threshold`, `prr_threshold`, `candidate_rule`, `triage_pool_size`, `drug_roles`, `cusum_h`, `priority_order`, `debate_rounds`, `max_abstracts`, `skeptic_severity_threshold`, `judge_mode`, `judge_samples`) and no `tuning/` harness | Add backwards-compatible config fields (protocol defaults preserved) + dev-only grouped-CV objective & tuning scripts |
| F-09 | HIGH | `QUESTIONS.md`, `docs/devpost.md`, `README.md`, `scripts/claims_check.py` | Stale Anthropic/OpenAI note in `QUESTIONS.md`; stale status & untagged counts in `docs/devpost.md`; static green CI badge in `README.md` | Refresh docs accurately, add honest badges, add untagged-number warning/check in `claims_check.py` |

## 3. Build Verification Table

Full log in [build_log.md](audit/build_log.md). Current post-remediation state:
- `ruff check`, `lint-imports` (`2/2`, `96` files, `166` deps), `mypy --strict` (`97` files), `pytest` (`49/49`): **PASS (exit 0)**.
- `pip-audit`: **0 known vulnerabilities** (`hindsight-pv` local editable skipped).
- `npm audit --omit=dev` (Next.js `16.5.3` + React `19.3.1`): **0 known vulnerabilities**.
- `tsc --noEmit`, `eslint --max-warnings 0`, `next build` (`11/11` routes), `test_playwright_smoke.py` (`1/1`): **PASS**.
- **NOT_VERIFIABLE locally**: `docker compose up --build` (`docker` missing), `gitleaks`/`trufflehog` (binaries missing), external public `LIVE_URL`, literal temp `git clone` (`0` commits yet).

## 4. Integrity Results

Full details in [integrity.md](audit/integrity.md):
- Time-lock violations: **`0`** (`eval_gateway.db`, `17` audit rows, `6` evidence rows).
- Reference-set isolation: **`0`** agent/prompt/orchestrator imports or path reads.
- Test-set hygiene: **`0`** test-split drug runs (`dev=20`, `test=47`, `overlap=0`).
- Real FAERS (`56/56` quarters, `2012Q4`–`2026Q3`) de-duplication (`20` multi-version case IDs × `3` dates): **`60/60`, `0` mismatches**.
- Real FAERS statistics (`20` random pairs over `17,945,283` deduplicated cases at `2026-09-30`): **`MAX_ABS_DIFF = 2.183e-11`, `0` mismatches**.
- Ground truth: `srlc_candidate_queue.csv` has `652` pending rows; `reference_set.parquet` does **not** exist yet.

## 5. Requirements Matrix Summary

See full 60-row traceability matrix in [requirements.csv](audit/requirements.csv).

## 6. Rubric Self-Assessment (1–10)

| Criterion (Weight) | Score | Evidence | Top 3 Improvements |
|---|---|---|---|
| Architecture & Engineering Depth (35%) | **8/10** | Durable Postgres/SQLite step journal, `SKIP LOCKED`, `demo-kill` resume, `import-linter`, Verifier, Hypothesis 1000x, `mypy --strict` | 1. Fix CI & Dockerfiles (F-04/F-05); 2. Fix `model_stats` delta bug & `probe_status` casing (F-01/F-02); 3. Add Postgres Compose smoke test & Next.js upgrade plan (F-06) |
| Innovation (25%) | **8/10** | Time-locked replay + SHA-256 evidence locking + leak probe/masked/placebo + sealed prediction ledger | 1. Complete human-verified `reference_set.parquet`; 2. Execute frozen dev/test evaluation across all 8 arms; 3. Publish sealed ledger hash + signed tag |
| Utility & Scalability (25%) | **6.5/10** | Real 4.6M-case DuckDB FAERS slicing, UMLS 2026AB (`66/67` drugs), `$0.004`/dossier Gemini cost, `scalability.json` | 1. Complete full FAERS through `2026Q3`; 2. Deploy publicly (`LIVE_URL`); 3. Obtain outside clinical review of 10–15 dossiers |
| Execution & Demo Clarity (15%) | **6/10** | Clean 8-page WCAG AA UI, Time Machine, downloadable verified bundle, `JUDGES.md`, `GLOSSARY.md` | 1. Populate real evaluation arms table & 10 curated case files; 2. Restart `:8000` with latest `.env`/`app.py`; 3. Record 3-min walkthrough video |

## 7. Fix Plan Status (Phase 2 Completed)

1. `F-01` (`workflows.py` per-replay `model_stats` delta) — **FIXED & VERIFIED**.
2. `F-02` (`eval/runner.py` `probe_status` lowercase + all PTs) — **FIXED & VERIFIED** (`test_eval_objective.py`).
3. `F-03` (`eval/runner.py` `items.csv`, `eval/metrics.py` `TWD`/`AUPRC_lb`/`p50`/`p95`/`verifier_rejection_rate`, `make_eval.py` dynamic sanitizer measurement + `cohort_scope`, `reproduce_eval.py` manifest-driven injection summary) — **FIXED & VERIFIED**.
4. `F-04` (`.github/workflows/ci.yml` + `nightly-fresh-clone.yml` working dirs, `npm ci`, Playwright Chromium, Hypothesis 1000x, unmasked audit exit codes) — **FIXED** (execution pending GitHub push).
5. `F-05` (`docker-compose.yml` + `web/Dockerfile` prod build + `backend/Dockerfile` `uv.lock`) — **FIXED** (Docker runtime NOT_VERIFIABLE locally; `docker` missing).
6. `F-07` (`hindsight.gateway` added to `import-linter` forbidden contract in `backend/pyproject.toml`) — **FIXED & VERIFIED** (`90` files, `146` deps, `2 kept, 0 broken`).
7. `F-08` (`ReplayConfig` Stage A/B hyperparameters, `eval/objective.py`, `scripts/tune_dev.py`, `docs/EVAL_OBJECTIVE.md`, `tuning/trials.csv` with `108` dev-only diagnostic trials) — **FIXED & VERIFIED**.
8. `F-09` (`README.md`, `QUESTIONS.md`, `docs/devpost.md`, `scripts/claims_check.py --report-untagged`) — **FIXED & VERIFIED**.
9. `F-06` (`next@14.2.15` → `next@16.5.3` + React `19.3.1` + Recharts `3.11.3` + ESLint `9` flat config) — **FIXED & VERIFIED** (`npm audit --omit=dev`: `0` vulnerabilities, `tsc=0`, `eslint=0`, `next build` `10/10` routes in `794ms`).

## 8. Human Actions Required

1. **Approve `data/srlc_candidate_queue.csv` (`652` rows)** at `http://127.0.0.1:8000/portal/#review` (plus 20% independent double-review worksheet `data/srlc_double_review_sample.csv`) to create `data/reference_set.parquet`.
2. **Decide `PALBOCICLIB` handling** (move from `test` to `dev`, or report test metrics both with and without it).
3. **Configure git author (`user.name`, `user.email`)**, make logical commits, push to GitHub (verify CI green), freeze `PROTOCOL.md` + `PROTOCOL_AMENDMENT.md`, set `PROTOCOL_FROZEN_COMMIT`, run `--split dev`, then run sealed `--split test` once plus leak/masked/placebo arms.
4. **Provision public cloud hosting** (`LIVE_URL`), run Docker Compose + Postgres, disable `/review` publicly, and verify in incognito.
5. **Complete Devpost submission**: confirm `<=4` students, record 3-minute walkthrough video (including 1 honest miss and 1 time-lock drop), and obtain 10–15 blind clinical reviews.
