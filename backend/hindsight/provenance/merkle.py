"""Deterministic SHA-256 Merkle tree for step-receipt and sealed-ledger verification."""

from __future__ import annotations

import hashlib
from typing import Any

from hindsight.provenance.receipts import canonical_json


def _h_pair(left: str, right: str) -> str:
    return hashlib.sha256(f"node:{left}:{right}".encode("utf-8")).hexdigest()


def _h_leaf(raw_hex: str) -> str:
    return hashlib.sha256(f"leaf:{raw_hex}".encode("utf-8")).hexdigest()


def receipt_leaf_hash(obj: dict[str, Any]) -> str:
    """Return canonical leaf digest for a receipt or dossier object."""
    rh = obj.get("receipt_hash")
    if isinstance(rh, str) and rh.strip():
        return rh.strip()
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


def compute_merkle_root(leaf_hashes: list[str]) -> str:
    """Compute a domain-separated SHA-256 Merkle root over ordered leaf hashes."""
    if not leaf_hashes:
        return hashlib.sha256(b"empty_merkle_tree").hexdigest()
    level = [_h_leaf(h) for h in leaf_hashes]
    while len(level) > 1:
        if len(level) % 2 == 1:
            level.append(level[-1])
        nxt: list[str] = []
        for i in range(0, len(level), 2):
            nxt.append(_h_pair(level[i], level[i + 1]))
        level = nxt
    return level[0]


def merkle_proof(leaf_hashes: list[str], index: int) -> list[dict[str, str]]:
    """Build an inclusion proof for leaf at ``index`` against ``compute_merkle_root``."""
    if index < 0 or index >= len(leaf_hashes):
        raise IndexError(f"Leaf index {index} out of range for {len(leaf_hashes)} leaves")
    level = [_h_leaf(h) for h in leaf_hashes]
    idx = index
    proof: list[dict[str, str]] = []
    while len(level) > 1:
        if len(level) % 2 == 1:
            level.append(level[-1])
        if idx % 2 == 0:
            proof.append({"position": "right", "hash": level[idx + 1]})
        else:
            proof.append({"position": "left", "hash": level[idx - 1]})
        nxt: list[str] = []
        for i in range(0, len(level), 2):
            nxt.append(_h_pair(level[i], level[i + 1]))
        level = nxt
        idx //= 2
    return proof


def verify_merkle_proof(
    leaf_hash: str,
    proof: list[dict[str, str]],
    expected_root: str,
) -> bool:
    """Verify a leaf's Merkle inclusion proof against an expected root hash."""
    if not leaf_hash or not expected_root:
        return False
    cur = _h_leaf(leaf_hash)
    for step in proof:
        pos = str(step.get("position") or "")
        sib = str(step.get("hash") or "")
        if not sib:
            return False
        if pos == "left":
            cur = _h_pair(sib, cur)
        elif pos == "right":
            cur = _h_pair(cur, sib)
        else:
            return False
    return cur == expected_root


__all__ = [
    "compute_merkle_root",
    "merkle_proof",
    "receipt_leaf_hash",
    "verify_merkle_proof",
]
