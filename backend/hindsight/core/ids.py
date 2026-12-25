"""Stable identifiers and evidence ids."""

from __future__ import annotations

import hashlib
import uuid


def evidence_id(content: str) -> str:
    """SHA-256 of content -> stable evidence id."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def run_id() -> str:
    return uuid.uuid4().hex


def step_id() -> str:
    return uuid.uuid4().hex


def input_hash(*parts: str | bytes | int | float) -> str:
    h = hashlib.sha256()
    for p in parts:
        if isinstance(p, str):
            h.update(p.encode("utf-8"))
        elif isinstance(p, bytes):
            h.update(p)
        else:
            h.update(str(p).encode("utf-8"))
    return h.hexdigest()
