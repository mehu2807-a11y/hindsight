"""Playwright UI smoke tests across Next.js pages in replay mode (skipped if server absent)."""

from __future__ import annotations

import os
import socket

import pytest


def _port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


def _launch_chromium(p: object) -> object:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import Playwright

    assert isinstance(p, Playwright)
    for channel in (None, "chrome", "msedge"):
        try:
            if channel is None:
                return p.chromium.launch(headless=True)
            return p.chromium.launch(headless=True, channel=channel)
        except PlaywrightError:
            continue
    return p.chromium.launch(headless=True)


@pytest.mark.skipif(
    not _port_open("127.0.0.1", 3000) and not os.environ.get("PLAYWRIGHT_BASE_URL"),
    reason="Next.js server not running on :3000",
)
def test_ui_pages_render_in_replay_mode() -> None:
    from playwright.sync_api import Browser, sync_playwright

    base = os.environ.get("PLAYWRIGHT_BASE_URL", "http://127.0.0.1:3000").rstrip("/")
    routes = [
        "/",
        "/time-machine",
        "/dossiers",
        "/agent-trace",
        "/evaluation",
        "/ledger",
        "/architecture",
        "/review",
    ]
    with sync_playwright() as p:
        browser = _launch_chromium(p)
        assert isinstance(browser, Browser)
        page = browser.new_page()
        for route in routes:
            resp = page.goto(f"{base}{route}", wait_until="domcontentloaded", timeout=20000)
            assert resp is not None and resp.status < 400, (
                f"route {route} returned {resp.status if resp else None}"
            )
            body = page.inner_text("body")
            assert "Not medical advice" in body, f"missing safety banner on {route}"
        browser.close()
