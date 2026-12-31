#!/usr/bin/env bash
# Run API and web together; if either exits, stop so the host restarts the container.
set -euo pipefail
(cd /app/backend && exec uvicorn hindsight.api.app:app --host 127.0.0.1 --port 8000) &
(cd /app/web && HOSTNAME=0.0.0.0 PORT="${PORT:-3000}" exec node server.js) &
wait -n
exit 1
