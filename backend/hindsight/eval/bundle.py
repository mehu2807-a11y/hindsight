"""Downloadable evidence bundle zip export and offline verification (Lesson 6 Item 8)."""

from __future__ import annotations

import datetime as dt
import io
import json
import pathlib
import zipfile
from typing import Any

from hindsight.core.hashing import sha256_bytes
from hindsight.gateway.evidence import get_evidence_bundle
from hindsight.verifier.check import normalize_ws


def export_evidence_bundle(
    dossier: dict[str, Any],
    gateway: Any,
    model_calls: list[dict[str, Any]] | None = None,
    out_path: str | pathlib.Path | None = None,
) -> bytes:
    """Package dossier, cited evidence, audit log, and model calls into a verifiable zip."""
    eids = list(dossier.get("evidence_ids") or [])
    evidence_items = get_evidence_bundle(gateway, eids)
    run_id = str(dossier.get("run_id") or "")
    audit = gateway.audit_for_run(run_id) if hasattr(gateway, "audit_for_run") and run_id else []
    calls = model_calls or []

    files: dict[str, bytes] = {
        "dossier.json": json.dumps(dossier, indent=2, sort_keys=True, default=str).encode("utf-8"),
        "evidence.json": json.dumps(evidence_items, indent=2, sort_keys=True, default=str).encode(
            "utf-8"
        ),
        "audit_log.json": json.dumps(audit, indent=2, sort_keys=True, default=str).encode("utf-8"),
        "model_calls.json": json.dumps(calls, indent=2, sort_keys=True, default=str).encode(
            "utf-8"
        ),
    }
    manifest = {
        "dossier_id": dossier.get("dossier_id", ""),
        "as_of": dossier.get("as_of", ""),
        "served_models": sorted(
            {
                str(c.get("served_model"))
                for c in calls
                if isinstance(c, dict) and c.get("served_model")
            }
        ),
        "file_sha256": {name: sha256_bytes(blob) for name, blob in files.items()},
    }
    files["bundle_manifest.json"] = json.dumps(manifest, indent=2, sort_keys=True).encode("utf-8")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, blob in files.items():
            zf.writestr(name, blob)
    data = buf.getvalue()
    if out_path is not None:
        p = pathlib.Path(out_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    return data


def verify_evidence_bundle(zip_path: str | pathlib.Path) -> dict[str, Any]:
    """Verify every file hash, evidence SHA-256, as_of date lock, and cited quote offline."""
    p = pathlib.Path(zip_path)
    errors: list[str] = []
    with zipfile.ZipFile(p, "r") as zf:
        manifest = json.loads(zf.read("bundle_manifest.json").decode("utf-8"))
        for fname, expected in manifest.get("file_sha256", {}).items():
            actual = sha256_bytes(zf.read(fname))
            if actual != expected:
                errors.append(f"file hash mismatch for {fname}: expected {expected}, got {actual}")

        dossier = json.loads(zf.read("dossier.json").decode("utf-8"))
        evidence_items = json.loads(zf.read("evidence.json").decode("utf-8"))
        as_of = str(dossier.get("as_of", ""))
        as_of_date = dt.date.fromisoformat(as_of) if as_of else None

        ev_by_id: dict[str, dict[str, Any]] = {}
        for ev in evidence_items:
            eid = str(ev.get("evidence_id", ""))
            content = str(ev.get("content", ""))
            expected_hash = sha256_bytes(content.encode("utf-8"))
            if ev.get("content_hash") and ev.get("content_hash") != expected_hash:
                errors.append(f"evidence {eid} content_hash mismatch")
            if as_of and ev.get("as_of") != as_of:
                errors.append(f"evidence {eid} as_of {ev.get('as_of')} != {as_of}")
            if as_of_date and ev.get("source_date"):
                sd = dt.date.fromisoformat(str(ev["source_date"])[:10])
                if sd > as_of_date:
                    errors.append(f"evidence {eid} future-dated source_date {sd} > {as_of_date}")
            ev_by_id[eid] = ev

        # Verify label quote if LABELED
        label = dossier.get("label") or dossier.get("sections", {}).get("label") or {}
        if label.get("status") == "LABELED" and label.get("quote"):
            q = normalize_ws(str(label["quote"]))
            eids = label.get("evidence_ids", [])
            if not any(
                q in normalize_ws(str(ev_by_id.get(eid, {}).get("content", ""))) for eid in eids
            ):
                errors.append("label quote not found verbatim in bundle evidence")

        # Verify literature quotes
        lit = dossier.get("literature") or dossier.get("sections", {}).get("literature") or {}
        for item in lit.get("evidence", []):
            q = normalize_ws(str(item.get("quote", "")))
            eid = str(item.get("evidence_id", ""))
            if q and eid in ev_by_id:
                if q not in normalize_ws(str(ev_by_id[eid].get("content", ""))):
                    errors.append(
                        f"literature quote for PMID {item.get('pmid')} not found in evidence {eid}"
                    )

        model_calls = json.loads(zf.read("model_calls.json").decode("utf-8"))
        for call in model_calls if isinstance(model_calls, list) else []:
            if not isinstance(call, dict):
                continue
            cfg_m = str(call.get("model_id") or "").removeprefix("models/").strip()
            srv_m = str(call.get("served_model") or "").removeprefix("models/").strip()
            if cfg_m and srv_m and cfg_m != srv_m:
                errors.append(
                    f"served model mismatch: configured={cfg_m!r}, served={srv_m!r}"
                )

    return {
        "valid": len(errors) == 0,
        "dossier_id": dossier.get("dossier_id", ""),
        "evidence_count": len(evidence_items),
        "errors": errors,
    }


__all__ = ["export_evidence_bundle", "verify_evidence_bundle"]
