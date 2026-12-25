"""Download FAERS quarterly ASCII extracts with checksums and manifest tracking.

Raw zips stay out of git. File names, sizes, and SHA-256 hashes are recorded
in ``data_manifest.json``.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import pathlib
import re
import time
from dataclasses import dataclass

import httpx

from hindsight.core.http import build_http_client, request_with_retry

FAERS_BASE = "https://fis.fda.gov/extensions/FPD-QDE-FAERS/FPD-QDE-FAERS.html"


@dataclass(frozen=True)
class QuarterFile:
    quarter: str  # e.g. "2012Q4"
    url: str
    filename: str


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def discover_faers_quarters(
    html: str | None = None,
    min_quarter: str = "2012Q4",
) -> list[QuarterFile]:
    """Discover FAERS ASCII quarterly zip URLs from the FDA index page."""
    if html is None:
        with build_http_client(timeout=30.0) as client:
            html = request_with_retry(client, "GET", FAERS_BASE).text
    matches = re.findall(r'href=["\']([^"\']*faers_ascii_(\d{4})([qQ][1-4])\.zip)["\']', html)
    by_quarter: dict[str, QuarterFile] = {}
    for url, year, qtr in matches:
        quarter = f"{year}{qtr.upper()}"
        if quarter < min_quarter:
            continue
        if url.startswith("/"):
            url = f"https://fis.fda.gov{url}"
        filename = f"faers_ascii_{quarter}.zip"
        by_quarter.setdefault(quarter, QuarterFile(quarter=quarter, url=url, filename=filename))
    return sorted(by_quarter.values(), key=lambda q: q.quarter)


def download_quarter(
    url: str,
    dest: pathlib.Path,
    overwrite: bool = False,
    max_attempts: int = 6,
) -> int:
    """Download a single FAERS zip atomically using streaming, retries, and zip validation."""
    import zipfile

    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and not overwrite and dest.stat().st_size > 0 and zipfile.is_zipfile(dest):
        return dest.stat().st_size
    tmp = dest.with_suffix(dest.suffix + ".part")

    last_exc: BaseException | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            tmp.unlink(missing_ok=True)
            timeout = httpx.Timeout(connect=30.0, read=60.0, write=30.0, pool=30.0)
            with build_http_client(timeout=timeout) as client, client.stream(
                "GET", url, headers={"Accept-Encoding": "identity"}
            ) as resp:
                resp.raise_for_status()
                with tmp.open("wb") as f:
                    for chunk in resp.iter_bytes(chunk_size=1 << 19):
                        if chunk:
                            f.write(chunk)
            if not zipfile.is_zipfile(tmp):
                tmp.unlink(missing_ok=True)
                raise httpx.TransportError(f"Downloaded file is not a valid zip: {tmp.name}")
            tmp.replace(dest)
            return dest.stat().st_size
        except (httpx.HTTPError, OSError) as exc:
            last_exc = exc
            tmp.unlink(missing_ok=True)
            if attempt >= max_attempts:
                break
            sleep_s = min(30.0, 2.0 * attempt)
            print(
                f"  Retry {attempt}/{max_attempts - 1} for {dest.name} "
                f"after {type(exc).__name__}: {exc} (waiting {sleep_s:.0f}s)...",
                flush=True,
            )
            time.sleep(sleep_s)
    assert last_exc is not None
    raise last_exc


def write_manifest(dest_dir: pathlib.Path, entries: list[dict[str, object]]) -> pathlib.Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    path = dest_dir / "data_manifest.json"
    manifest = {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
        "source_url": FAERS_BASE,
        "earliest_quarter": "2012Q4",
        "files": entries,
    }
    path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return path


def load_manifest(dest_dir: pathlib.Path) -> dict[str, object]:
    path = dest_dir / "data_manifest.json"
    if not path.exists():
        return {"files": []}
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {"files": []}


def file_entry(quarter: str, filename: str, path: pathlib.Path, url: str = "") -> dict[str, object]:
    return {
        "quarter": quarter,
        "filename": filename,
        "url": url,
        "size": path.stat().st_size,
        "sha256": sha256_file(path),
    }


def verify_manifest(dest_dir: pathlib.Path) -> list[str]:
    """Verify every file recorded in data_manifest.json matches its SHA-256."""
    manifest = load_manifest(dest_dir)
    failures: list[str] = []
    files = manifest.get("files", [])
    if not isinstance(files, list):
        return ["manifest files entry is not a list"]
    for entry in files:
        if not isinstance(entry, dict):
            continue
        fname = str(entry.get("filename", ""))
        expected = str(entry.get("sha256", ""))
        fpath = dest_dir / fname
        if not fpath.exists():
            failures.append(f"missing file {fname}")
            continue
        actual = sha256_file(fpath)
        if expected and actual != expected:
            failures.append(f"sha256 mismatch for {fname}: expected {expected}, got {actual}")
    return failures


# Verified FAERS ASCII quarters from 2012Q4 (earliest FAERS-format release) onward.
KNOWN_QUARTERS: list[QuarterFile] = [
    QuarterFile(
        quarter=f"{y}Q{q}",
        url=f"https://fis.fda.gov/content/Exports/faers_ascii_{y}q{q}.zip",
        filename=f"faers_ascii_{y}Q{q}.zip",
    )
    for y in range(2012, 2027)
    for q in range(1, 5)
    if (y > 2012 or q == 4) and (y < 2026 or q <= 3)
]


__all__ = [
    "FAERS_BASE",
    "KNOWN_QUARTERS",
    "QuarterFile",
    "discover_faers_quarters",
    "download_quarter",
    "file_entry",
    "load_manifest",
    "sha256_file",
    "verify_manifest",
    "write_manifest",
]
