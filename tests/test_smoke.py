"""Smoke-Tests: alle Seiten rendern (HTTP 200) und Browser-Check gegen das Theme.

- test_pages_render: TestClient, kein Netzwerk nötig außer Theme-Templates (make theme).
- test_browser_smoke: startet uvicorn auf SMOKE_PORT (Default 5103), prüft mit Playwright
  Konsolenfehler, Theme-Stylesheet (ui.weitzelnet.com) und horizontales Scrollen bei
  1440px und 390px. Screenshots nach SMOKE_SCREENSHOT_DIR.
  Übersprungen, wenn playwright fehlt oder kein Chromium startet.
  THEME_BASE (Default https://ui.weitzelnet.com/v1) setzt die Theme-Basis für die Prüfungen;
  WN_BASE muss im selben Prozess-Env für die App gesetzt sein.
"""

import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Eigene Test-DB, vor dem App-Import gesetzt: die echte data/livestream.db wird nie beschrieben.
SMOKE_DB = Path(os.environ.get("SMOKE_DB_PATH", os.path.expanduser("~/tmp/livestream-recorder-smoke/smoke.db"))).resolve()
assert SMOKE_DB != (ROOT / "data" / "livestream.db").resolve(), "Smoke-Test darf nicht auf die echte DB zeigen"
SMOKE_DB.parent.mkdir(parents=True, exist_ok=True)
os.environ["LIVESTREAM_DB_PATH"] = str(SMOKE_DB)

import app as app_module  # noqa: E402
from models import Recording, SYNC_DATABASE_URL  # noqa: E402

THEME_CSS_PREFIX = os.environ.get("THEME_BASE", "https://ui.weitzelnet.com/v1").rstrip("/") + "/"
SMOKE_PORT = int(os.environ.get("SMOKE_PORT", "5103"))
SCREENSHOT_DIR = Path(os.environ.get("SMOKE_SCREENSHOT_DIR", os.path.expanduser("~/tmp/phase2/livestream-recorder")))
VIEWPORTS = {"desktop": (1440, 900), "mobile": (390, 844)}


def _seed_recordings() -> list[int]:
    engine = create_engine(SYNC_DATABASE_URL)
    ids = []
    with Session(engine) as session:
        for status in ("scheduled", "done"):
            r = Recording(
                name=f"Smoke {status}",
                url="https://example.invalid/master.m3u8",
                start_time="2030-01-01 20:00",
                duration=3600,
                trigger_words="Bildung, Schule, Tarifrunde",
                status=status,
            )
            session.add(r)
            session.commit()
            ids.append(r.id)
    engine.dispose()
    return ids


def _delete_recordings(ids: list[int]) -> None:
    engine = create_engine(SYNC_DATABASE_URL)
    with Session(engine) as session:
        session.query(Recording).filter(Recording.id.in_(ids)).delete(synchronize_session=False)
        session.commit()
    engine.dispose()


def _page_paths(ids: list[int]) -> list[str]:
    return ["/", "/config"] + [f"/recordings/{i}" for i in ids]


def test_pages_render():
    ids = []
    with TestClient(app_module.app) as client:
        ids = _seed_recordings()
        try:
            for path in _page_paths(ids):
                resp = client.get(path)
                assert resp.status_code == 200, f"{path} -> HTTP {resp.status_code}"
                assert "weitzelnet" in resp.text, f"{path}: Theme-Base nicht gerendert"
                assert "/static/css/style.css" in resp.text, f"{path}: App-CSS fehlt"
                assert THEME_CSS_PREFIX + "weitzelnet.css" in resp.text, f"{path}: Theme-CSS fehlt"
        finally:
            _delete_recordings(ids)


def _wait_for_http(url: str, timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2):
                return
        except Exception:
            time.sleep(0.5)
    raise RuntimeError(f"Server antwortet nicht: {url}")


def _launch_chromium(p):
    try:
        return p.chromium.launch()
    except Exception:
        fallback = os.environ.get("CHROMIUM_PATH", "/usr/bin/chromium")
        if not Path(fallback).exists():
            raise
        return p.chromium.launch(executable_path=fallback)


@pytest.fixture
def live_server():
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", str(SMOKE_PORT)],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{SMOKE_PORT}"
    try:
        _wait_for_http(base + "/config")
        yield base
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def test_browser_smoke(live_server):
    sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright
    ids = _seed_recordings()
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    failures: list[str] = []
    try:
        with sync_playwright() as p:
            try:
                browser = _launch_chromium(p)
            except Exception as e:  # kein Browser verfügbar
                pytest.skip(f"Chromium nicht startbar: {e}")
            try:
                for vp_name, (w, h) in VIEWPORTS.items():
                    for path in _page_paths(ids):
                        page = browser.new_page(viewport={"width": w, "height": h})
                        console_errors: list[str] = []
                        theme_css_status: list[int] = []

                        page.on("console", lambda msg: console_errors.append(msg.text)
                                if msg.type == "error" and "favicon" not in msg.location.get("url", "")
                                else None)
                        page.on("pageerror", lambda exc: console_errors.append(str(exc)))
                        page.on("response", lambda resp: theme_css_status.append(resp.status)
                                if resp.url == THEME_CSS_PREFIX + "weitzelnet.css" else None)

                        resp = page.goto(live_server + path, wait_until="networkidle")
                        status = resp.status if resp else None
                        label = f"{path} [{vp_name} {w}px]"
                        if status != 200:
                            failures.append(f"{label}: HTTP {status}")
                        if not theme_css_status or theme_css_status[-1] != 200:
                            failures.append(f"{label}: Theme-CSS nicht geladen ({theme_css_status})")
                        if console_errors:
                            failures.append(f"{label}: Konsolenfehler {console_errors}")

                        overflow = page.evaluate(
                            "() => document.documentElement.scrollWidth - document.documentElement.clientWidth"
                        )
                        if overflow > 0:
                            failures.append(f"{label}: horizontales Scrollen um {overflow}px")

                        slug = path.strip("/").replace("/", "-") or "dashboard"
                        page.screenshot(path=str(SCREENSHOT_DIR / f"{slug}-{vp_name}.png"), full_page=True)
                        page.close()
            finally:
                browser.close()
    finally:
        _delete_recordings(ids)

    assert not failures, "\n".join(failures)


def test_station_search_fills_url(live_server):
    """Regression: Suchen-Button muss /api/find-station aufrufen und das URL-Feld füllen.

    Externe Radio-API wird per page.route gemockt, damit kein Netzwerkzugriff nötig ist.
    """
    sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright
    stream_url = "https://example.invalid/test-station/master.m3u8"
    requested: list[str] = []

    def fake_find_station(route):
        requested.append(route.request.url)
        route.fulfill(status=200, content_type="application/json", body=f'{{"url": "{stream_url}"}}')

    with sync_playwright() as p:
        try:
            browser = _launch_chromium(p)
        except Exception as e:  # kein Browser verfügbar
            pytest.skip(f"Chromium nicht startbar: {e}")
        try:
            page = browser.new_page()
            page.route("**/api/find-station*", fake_find_station)
            page.goto(live_server + "/", wait_until="networkidle")
            page.fill("#station-name", "Das Erste")
            page.get_by_role("button", name="Suchen").click()
            page.wait_for_function(
                "() => document.querySelector('input[name=\"url\"]').value !== ''", timeout=5000
            )
            assert requested, "Suchen-Button hat keine Anfrage an /api/find-station ausgelöst"
            assert "name=Das%20Erste" in requested[0], requested[0]
            assert page.input_value('input[name="url"]') == stream_url
        finally:
            browser.close()
