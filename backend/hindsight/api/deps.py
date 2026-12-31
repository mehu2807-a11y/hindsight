"""API dependencies: shared StepJournal, TimeLockGateway, rate limiter, and data paths."""

from __future__ import annotations

import pathlib
import shutil
import tempfile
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
_DEMO_DIR: pathlib.Path | None = None


def _copy_demo_snapshot() -> pathlib.Path | None:
    """Copy the committed run to a temp dir so serving it never modifies tracked files."""
    src = resolve_path(settings.data_dir) / "demo"
    if not (src / "journal.db").exists() or not (src / "gateway.db").exists():
        return None
    dest = pathlib.Path(tempfile.mkdtemp(prefix="hindsight_demo_"))
    for name in ("journal.db", "gateway.db"):
        shutil.copyfile(src / name, dest / name)
    return dest


def demo_snapshot_active() -> bool:
    """True when the API serves the committed run because the real journal is empty."""
    get_journal()
    return _DEMO_DIR is not None


def get_journal() -> StepJournal:
    global _JOURNAL, _DEMO_DIR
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
            if settings.replay_mode and _JOURNAL.list_runs(limit=1, offset=0)[1] == 0:
                _DEMO_DIR = _copy_demo_snapshot()
                if _DEMO_DIR is not None:
                    _JOURNAL = StepJournal(
                        create_engine(
                            f"sqlite:///{(_DEMO_DIR / 'journal.db').as_posix()}",
                            connect_args={"check_same_thread": False},
                        )
                    )
        return _JOURNAL


def get_gateway() -> TimeLockGateway:
    global _GATEWAY
    get_journal()  # decides whether the demo snapshot is in use
    with _LOCK:
        if _GATEWAY is None:
            gw_dir = _DEMO_DIR if _DEMO_DIR is not None else resolve_path(settings.data_dir)
            gw_db = gw_dir / "gateway.db"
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


__all__ = [
    "SlidingWindowRateLimiter",
    "demo_snapshot_active",
    "get_gateway",
    "get_journal",
    "resolve_path",
]
