"""HTTP client utilities with system trust-store SSL and retry backoff."""

from __future__ import annotations

import ssl
from typing import Any

import httpx
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential


def system_ssl_context() -> ssl.SSLContext:
    """Return an SSLContext backed by the OS trust store when truststore is installed."""
    try:
        import truststore

        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except Exception:
        return ssl.create_default_context()


def build_http_client(
    timeout: float | httpx.Timeout = 30.0, **kwargs: Any
) -> httpx.Client:
    """Build an httpx.Client using OS trust store certificates and clean defaults."""
    hdrs = {"User-Agent": "Hindsight-PV/0.1 (pharmacovigilance-research)"}
    extra_hdrs = kwargs.pop("headers", None)
    if isinstance(extra_hdrs, dict):
        hdrs.update(extra_hdrs)
    return httpx.Client(
        timeout=timeout,
        verify=system_ssl_context(),
        follow_redirects=True,
        headers=hdrs,
        **kwargs,
    )


def _is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in (429, 500, 502, 503, 504)
    return isinstance(exc, (httpx.TimeoutException, httpx.TransportError))


@retry(
    retry=retry_if_exception(_is_retryable),
    wait=wait_exponential(multiplier=0.5, min=0.5, max=16.0),
    stop=stop_after_attempt(4),
    reraise=True,
)
def request_with_retry(
    client: httpx.Client, method: str, url: str, **kwargs: Any
) -> httpx.Response:
    """Execute an HTTP request with exponential backoff on 429, 5xx, and transport errors."""
    resp = client.request(method, url, **kwargs)
    resp.raise_for_status()
    return resp


__all__ = ["system_ssl_context", "build_http_client", "request_with_retry"]
