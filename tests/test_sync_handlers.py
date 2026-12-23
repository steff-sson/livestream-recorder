"""Langsame Handler (Netz, ffmpeg, LLM) blockieren nicht die übrige App."""

import threading

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import app as webapp
import models
from models import Base, Clip, Recording
from services import clip as clip_module
from services import recording as rec_module
from services import transcription


class Langsam:
    """Ersetzt eine langsame Funktion: meldet Start, wartet auf Freigabe, meldet Ende."""

    def __init__(self, result=None):
        self.result = result
        self.started = threading.Event()
        self.finished = threading.Event()
        self.release = threading.Event()

    def __call__(self, *args, **kwargs):
        self.started.set()
        self.release.wait(5)
        self.finished.set()
        return self.result


def _vorbereiten(fall, monkeypatch):
    """Ersetzt die langsame Funktion des Falls; gibt sie zurück."""
    langsam = Langsam(result=None)
    if fall == "create_recording":
        monkeypatch.setattr(webapp, "validate_stream_url", langsam)
    elif fall == "retranscribe":
        monkeypatch.setattr(transcription, "transcribe", langsam)
        monkeypatch.setattr(transcription, "auto_search_and_clips", lambda *a, **k: [])
    elif fall == "search_recording":
        langsam.result = []
        monkeypatch.setattr(transcription, "search_with_llm", langsam)
        monkeypatch.setattr(transcription, "search_triggerwords", lambda *a, **k: [])
    elif fall == "update_clip":
        monkeypatch.setattr(clip_module, "cut_clip", langsam)
    elif fall == "find_station":
        monkeypatch.setattr(rec_module, "find_station", langsam)
    return langsam


AUFRUFE = {
    "create_recording": lambda c, rid, cid: c.post("/recordings", data={
        "name": "n", "url": "https://example.invalid/a.m3u8", "start_date": "2030-01-01",
        "start_time": "20:00", "duration_minutes": "5", "trigger_words": "x"}, follow_redirects=False),
    "retranscribe": lambda c, rid, cid: c.post(f"/recordings/{rid}/retranscribe", follow_redirects=False),
    "search_recording": lambda c, rid, cid: c.post(f"/recordings/{rid}/search", data={"trigger_word": "x"},
                                                   follow_redirects=False),
    "update_clip": lambda c, rid, cid: c.post(f"/clips/{cid}/update", data={
        "start_display": "00:00:01", "end_display": "00:00:04"}, follow_redirects=False),
    "find_station": lambda c, rid, cid: c.get("/api/find-station", params={"name": "Test"}),
}


@pytest.mark.parametrize("fall", list(AUFRUFE))
def test_andere_seite_antwortet_waehrend_langsamer_handler(fall, tmp_path, monkeypatch):
    db = tmp_path / "sync.db"
    monkeypatch.setattr(webapp, "DATABASE_URL", f"sqlite:///{db}")
    monkeypatch.setattr(models, "DATABASE_URL", f"sqlite+aiosqlite:///{db}")
    monkeypatch.setattr(rec_module, "DATABASE_URL", f"sqlite:///{db}")
    engine = create_engine(f"sqlite:///{db}")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        r = Recording(name="t", url="https://example.invalid/a.m3u8", status="done")
        s.add(r)
        s.commit()
        c = Clip(recording_id=r.id, start_sec=0, end_sec=5, status="proposed",
                 start_display="00:00:00", end_display="00:00:05")
        s.add(c)
        s.commit()
        rid, cid = r.id, c.id
    engine.dispose()

    langsam = _vorbereiten(fall, monkeypatch)

    with TestClient(webapp.app) as client:
        slow = threading.Thread(target=AUFRUFE[fall], args=(client, rid, cid), daemon=True)
        slow.start()
        try:
            assert langsam.started.wait(5), "langsamer Teil wurde nicht aufgerufen"
            resp = client.get("/")
            assert resp.status_code == 200
            assert not langsam.finished.is_set(), "Seite antwortete erst nach Ende des langsamen Handlers"
        finally:
            langsam.release.set()
            slow.join(5)
