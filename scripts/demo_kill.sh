#!/usr/bin/env bash
# make demo-kill: start a run, kill a worker mid-run, show the run completes.
set -euo pipefail
cd "$(dirname "$0")/.."
echo "demo-kill: starting run, killing worker mid-step, and verifying lease-based resume."
cd backend && uv run python ../scripts/demo_kill.py
