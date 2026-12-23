"""Jetzt aufnehmen: Antwort kommt sofort, die Aufnahme läuft im Thread, Doppelstart ist ausgeschlossen."""

import threading
import time

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import app as webapp
from models import Base, Recording
from services import recording as rec_module


class FakeRecord:
    """Ersetzt record(): läuft erst, wenn der Test freigibt; zählt die Aufrufe."""

    def __init__(self):
        self.calls = []
        self.started = threading.Event()
        self.finished = threading.Event()
        self.release = threading.Event()

    def __call__(self, recording_id):
        self.calls.append(recording_id)
        self.started.set()
        self.release.wait(5)
        self.finished.set()


def _setup(tmp_path, monkeypatch, status="scheduled", start_time="2030-01-01 20:00"):
    url = f"sqlite:///{tmp_path / 'start.db'}"
    monkeypatch.setattr(webapp, "DATABASE_URL", url)
    monkeypatch.setattr(rec_module, "DATABASE_URL", url)
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        r = Recording(name="Test", url="https://example.invalid/a.m3u8", status=status,
                      start_time=start_time, duration=60)
        s.add(r)
        s.commit()
        rid = r.id
    return engine, rid


def _status(engine, rid):
    with Session(engine) as s:
        return s.get(Recording, rid).status


def _warte_auf_status(engine, rid, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        with Session(engine) as s:
            r = s.get(Recording, rid)
            if r.status != "recording":
                return r.status, r.error_message
        time.sleep(0.05)
    raise AssertionError("Status blieb bei 'recording' hängen")


def test_antwort_kommt_vor_dem_ende_der_aufnahme(tmp_path, monkeypatch):
    engine, rid = _setup(tmp_path, monkeypatch)
    fake = FakeRecord()
    monkeypatch.setattr(rec_module, "record", fake)
    client = TestClient(webapp.app)

    resp = client.post(f"/recordings/{rid}/start", follow_redirects=False)

    try:
        assert resp.status_code == 303
        assert resp.headers["location"] == f"/recordings/{rid}"
        assert not fake.finished.is_set(), "Antwort kam erst nach Ende der Aufnahme"
        assert _status(engine, rid) == "recording"
        assert client.get("/").status_code == 200, "Seite antwortet während der Aufnahme nicht"
        assert not fake.finished.is_set()
    finally:
        fake.release.set()
        fake.finished.wait(5)


def test_doppelklick_und_scheduler_starten_nur_einmal(tmp_path, monkeypatch):
    engine, rid = _setup(tmp_path, monkeypatch)
    fake = FakeRecord()
    monkeypatch.setattr(rec_module, "record", fake)
    client = TestClient(webapp.app)

    try:
        for _ in range(2):
            assert client.post(f"/recordings/{rid}/start", follow_redirects=False).status_code == 303
        fake.started.wait(5)
        assert rec_module.start_recording_thread(rid) is False
        assert fake.calls == [rid]
    finally:
        fake.release.set()
        fake.finished.wait(5)


def test_gleichzeitige_starts_claimen_genau_einmal(tmp_path, monkeypatch):
    engine, rid = _setup(tmp_path, monkeypatch)
    fake = FakeRecord()
    monkeypatch.setattr(rec_module, "record", fake)
    results = []
    barrier = threading.Barrier(4)

    def start():
        barrier.wait()
        results.append(rec_module.start_recording_thread(rid))

    workers = [threading.Thread(target=start) for _ in range(4)]
    try:
        for w in workers:
            w.start()
        for w in workers:
            w.join(5)
        assert sorted(results) == [False, False, False, True]
        fake.started.wait(5)
        assert fake.calls == [rid]
    finally:
        fake.release.set()
        fake.finished.wait(5)


def test_scheduler_startet_ueber_denselben_pfad(tmp_path, monkeypatch):
    engine, rid = _setup(tmp_path, monkeypatch, start_time="2000-01-01 00:00")
    fake = FakeRecord()
    monkeypatch.setattr(rec_module, "record", fake)

    try:
        webapp._check_scheduled_recordings()
        fake.started.wait(5)
        assert _status(engine, rid) == "recording"
        assert fake.calls == [rid]
    finally:
        fake.release.set()
        fake.finished.wait(5)


def test_fehler_im_thread_setzt_error_status(tmp_path, monkeypatch):
    engine, rid = _setup(tmp_path, monkeypatch)

    def kaputt(recording_id):
        raise RuntimeError("ffmpeg kaputt")

    monkeypatch.setattr(rec_module, "record", kaputt)

    resp = TestClient(webapp.app).post(f"/recordings/{rid}/start", follow_redirects=False)

    assert resp.status_code == 303
    assert _warte_auf_status(engine, rid) == ("error", "ffmpeg kaputt")
