"""GroundTruthReader: standalone eval-only reader with no shared base class with replay."""

from __future__ import annotations

import datetime as dt
import pathlib
from typing import Any

from hindsight.eval.reference import Positive, load_reference_set

_EVAL_CAP_SENTINEL = object()


class GroundTruthReader:
    """Isolated ground-truth reader strictly for evaluation; never inherits from replay gateway."""

    def __init__(self, _capability: object = None) -> None:
        if _capability is not _EVAL_CAP_SENTINEL:
            raise RuntimeError(
                "GroundTruthReader cannot be constructed outside the eval capability boundary; "
                "use GroundTruthReader.open_for_eval() from the eval package."
            )

    @classmethod
    def open_for_eval(cls) -> GroundTruthReader:
        """Factory callable solely by evaluation tooling."""
        return cls(_capability=_EVAL_CAP_SENTINEL)

    def read_reference_set(self, path: str | pathlib.Path) -> list[Positive]:
        return load_reference_set(path)

    def srlc_entries(
        self,
        as_of: str | dt.date,
        entries: list[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], int]:
        """Return SrLC entries dated <= as_of alongside the count dropped as future/undated."""
        cutoff = (
            as_of
            if isinstance(as_of, dt.date)
            else dt.date.fromisoformat(str(as_of).strip()[:10])
        )
        kept: list[dict[str, Any]] = []
        dropped = 0
        for it in entries:
            sd = it.get("source_date") or it.get("label_date")
            if not sd:
                dropped += 1
                continue
            try:
                sd_dt = dt.date.fromisoformat(str(sd)[:10])
            except ValueError:
                dropped += 1
                continue
            if sd_dt > cutoff:
                dropped += 1
            else:
                kept.append(dict(it))
        return kept, dropped


__all__ = ["GroundTruthReader"]
