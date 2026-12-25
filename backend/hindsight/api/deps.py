"""API dependencies: shared StepJournal, TimeLockGateway, rate limiter, and data paths."""

from __future__ import annotations

import pathlib
import threading
import time
from collections import defaultdict, deque

from sqlalchemy import create_engine

from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.orchestrator.journal import StepJournal
from hindsight.settings import settings

_ROOT = pathlib.Path(__file__).resolve().parents[3]


def resolve_path(rel_or_abs: str) -> pathlib.Path:
    p = pathlib.Path(rel_or_abs)
    return p if p.is_absolute() else (_ROOT / p)


_LOCK = threading.Lock()
_JOURNAL: StepJournal | None = None
_GATEWAY: TimeLockGateway | None = None


def get_journal() -> StepJournal:
    global _JOURNAL
    with _LOCK:
        if _JOURNAL is None:
            db_url = settings.database_url
            if db_url.startswith("sqlite:///"):
                rel = db_url.removeprefix("sqlite:///")
                if rel != ":memory:":
                    full = resolve_path(rel)
                    full.parent.mkdir(parents=True, exist_ok=True)
                    db_url = f"sqlite:///{full.as_posix()}"
                engine = create_engine(db_url, connect_args={"check_same_thread": False})
            else:
                engine = create_engine(db_url)
            _JOURNAL = StepJournal(engine)
        return _JOURNAL


def get_gateway() -> TimeLockGateway:
    global _GATEWAY
    with _LOCK:
        if _GATEWAY is None:
            gw_db = resolve_path(settings.data_dir) / "gateway.db"
            _GATEWAY = TimeLockGateway(str(gw_db))
        return _GATEWAY


class SlidingWindowRateLimiter:
    """Thread-safe per-client sliding-window rate limiter."""

    def __init__(self, max_requests: int = 120, window_seconds: float = 60.0):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            q = self._hits[key]
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= self.max_requests:
                return False
            q.append(now)
            return True


__all__ = ["get_journal", "get_gateway", "resolve_path", "SlidingWindowRateLimiter"]
