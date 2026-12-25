# For judges: 1-, 5-, and 15-minute paths

Run locally right now (public cloud `LIVE_URL` is **pending deployment**). No API key is needed in replay mode (`REPLAY_MODE=true`).

- **Next.js 16.5.3 Workbench:** `http://127.0.0.1:3000/`
- **Customer Portal (HTML/CSS/JS, served by FastAPI):** `http://127.0.0.1:8000/portal/`

## 1 minute
Open the Time Machine, pick a dev-split drug, and drag the date slider over quarter ends. Watch decision chips, the IC025 sparkline, and evidence counts update.

## 5 minutes
Open one of the 5 real dev-only dossiers persisted from the latest FAERS quarter (`2026-09-30`). Read the Skeptic's objections and the Advocate's rebuttals side by side, expand its Agent Trace and Time-Lock Audit Log, and download its verifiable zip bundle (`make verify-bundle` runs offline).

## 15 minutes
Inspect the repository, run `make demo-kill` (watch a worker die mid-run and resume from the step journal without repeating completed LLM calls), and read [ARCHITECTURE.md](ARCHITECTURE.md), [PROTOCOL.md](PROTOCOL.md), [PROTOCOL_AMENDMENT.md](PROTOCOL_AMENDMENT.md), and [AUDIT_REPORT.md](AUDIT_REPORT.md).

## Curated case files (status)

**Not yet selected.** Ten curated test-split cases (early catches, honest misses, Skeptic dismissals, already-labeled catches, Verifier rejections, and time-lock drops) will be selected **after** human SrLC review builds `data/reference_set.parquet`, `PROTOCOL_FROZEN_COMMIT` is frozen, and the sealed test evaluation runs once. Zero placeholder or fabricated cases are included.
