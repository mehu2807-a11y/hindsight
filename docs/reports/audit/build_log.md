# Build & Verification Log (Phase 1 Read-Only Audit)

Timestamp: `2026-12-25` (local IST `+05:30`)
Host: Windows (PowerShell 5.1), Python `3.14.10` (`uv` venv at `backend/.venv`), Node `v22.24.0`

> Note on clean-clone check: `master` currently has `0` commits (`git log` returns `fatal: your current branch 'master' does not have any commits yet`) and global `git config user.name` / `user.email` are unset, so a literal `git clone` into a temp directory could not be executed in read-only Phase 1 without creating a commit. `docker`, `gitleaks`, and `trufflehog` are not installed on this Windows host.

| # | Check / Command | Exit Code | Duration | Output Excerpt / Finding |
|---|-----------------|-----------|----------|--------------------------|
| 1 | `git log -n 5 --oneline` | 128 | <1s | `fatal: your current branch 'master' does not have any commits yet` |
| 2 | Tools check (`docker`, `gitleaks`, `trufflehog`, `pip-audit`, `uv`, `git`, `npm`, `node`) | 0 | <1s | `docker=MISSING`, `gitleaks=MISSING`, `trufflehog=MISSING`, `pip-audit=backend\.venv\Scripts\pip-audit.exe`, `uv/git/npm/node` present |
| 3 | `uv run ruff check hindsight ../scripts` | 0 | ~1s | `All checks passed!` |
| 4 | `uv run lint-imports` | 0 | ~1s | `Analyzed 88 files, 143 dependencies. Contracts: 2 kept, 0 broken.` |
| 5 | `uv run mypy hindsight --strict` | 0 | ~2s | `Success: no issues found in 89 source files` |
| 6 | `uv run pytest -q` | 0 | 5.04s | `34 passed, 1 warning in 5.04s` (Starlette `httpx` deprecation warning) |
| 7 | Hypothesis `test_time_lock_property.py` (`max_examples=1000`, `deadline=None`) | 0 | 0.55s | `2 passed` (`test_pubmed_time_lock_no_future`, `test_as_of_cases_time_lock`) |
| 8 | `uv run python ../scripts/claims_check.py` | 0 | <1s | `claims-check: passed (zero synthetic_ leakage; all manifest claims match).` |
| 9 | `uv run python ../scripts/demo_kill.py` | 0 | ~1s | `step1_status=completed, step2_status=completed, step2_attempts=2, upstream_llm_calls=1, cache_hits=1` |
| 10 | `pip-audit.exe --format columns` | 0 | ~20s | `No known vulnerabilities found` (local editable `hindsight-pv 0.1.0` skipped) |
| 11 | `npm.cmd audit --omit=dev --json` | 1 (vulns) | ~3s | `{"info":0,"low":0,"moderate":0,"high":1,"critical":1,"total":2}` — `next` `14.2.15` (`<=16.3.0-preview.10`, critical), `postcss` (`<=8.5.22`, high); fixAvailable `next@16.5.3` (major upgrade) |
| 12 | `tsc.cmd --noEmit` | 0 | ~3s | `0` errors |
| 13 | `eslint.cmd . --max-warnings 0` | 0 | ~4s | `0` errors, `0` warnings |
| 14 | Playwright Edge sweep across 8 live pages (`http://localhost:3000`) | 0 | ~15s | All 8 pages (`/`, `/time-machine`, `/dossiers`, `/agent-trace`, `/evaluation`, `/ledger`, `/architecture`, `/review`): `status=200`, `errors=0`, `failed=[]`, `hasBanner=true`, `lowContrastCount=0` |
| 15 | Live `:8000` backend check | 0 | <1s | `GET /health` -> `200` (`replay_mode: true`, stale PID 28392 started before `.env`/`app.py` update); `GET /review/srlc` -> `200`, `652` candidates |
| 16 | Live `make_eval.py --split dev --arms B0 B1 B2 B3 --max-drugs 1 --max-dates 1 --k 1 --out-dir <temp>` | 0 | 17.31s | `B3`: `verifier_rejections=0`, `cost_per_dossier_usd=0.001794`, `latency_per_replay_s=13.3443` |
| 17 | Live `PALBOCICLIB` (`2018-06-30`, arm `B3`, `k=1`, real FAERS + UMLS + DailyMed + PubMed + Gemini) | 0 | 16.46s (replay) + 3.37s (FAERS) | `7,070` demo rows, `6` calls, `20,198` tokens, `\$0.004139`, `verifier_rejections=0`, `DISMISS (high)` on `neoplasm progression`, `verify_evidence_bundle` `valid: true` (`6` items, `0` errors) |
| 18 | Secret regex scan (non-binary repo files, excluding `.env`) | 0 | ~1s | `SECRET_FILES_SCANNED=179 HITS=0` |
| 19 | `docker compose up -d --build` | N/A | — | **NOT_VERIFIABLE**: `docker` binary not installed on host |
| 20 | `gitleaks detect` / `trufflehog` | N/A | — | **NOT_VERIFIABLE**: binaries not installed on host |
| 21 | External public `LIVE_URL` check | N/A | — | **NOT_VERIFIABLE**: `LIVE_URL=http://localhost:8000` (no public deployment provisioned yet) |
| 22 | `make reproduce-eval` against committed `results/` | N/A (placeholder) | — | `results/manifest.json` is still placeholder until `reference_set.parquet` exists and `make eval` commits real outputs |

## Post-Phase-2 Verification Update (`2026-12-25`)

- `uv run ruff check hindsight ../scripts` -> exit `0` (`All checks passed!`)
- `uv run lint-imports` -> exit `0` (`Analyzed 90 files, 146 dependencies. Contracts: 2 kept, 0 broken.` — now includes `hindsight.gateway`)
- `uv run mypy hindsight --strict` -> exit `0` (`Success: no issues found in 91 source files`)
- `uv run pytest -q` -> exit `0` (`38 passed, 1 warning in 6.52s`)
- Hypothesis `test_time_lock_property.py` (`max_examples=1000`, `deadline=None`) -> exit `0` (`2 passed in 0.53s`)
- `uv run python ../scripts/claims_check.py --report-untagged` -> exit `0` (`25` advisory untagged numeric lines printed)
- `uv run python ../scripts/demo_kill.py` -> exit `0` (`step2_attempts=2, upstream_llm_calls=1, cache_hits=1`)
- `uv run python ../scripts/tune_dev.py --as-of 2018-06-30 --k 10 --max-trials 108` -> exit `0` (`108` dev-only Stage A diagnostic trials logged, `signal_compute_s=1.155`, `47` test drugs sealed)
- `tsc.cmd --noEmit` -> exit `0`; `eslint.cmd . --max-warnings 0` -> exit `0`
- `configs/final.yaml` SHA-256: `e72428f37510e4588f3d0e78bc2e9f292324e1dce6c5f182e4bbc6cb65adcd78`
- Secret scan on all new/modified deliverable files -> `0` hits
