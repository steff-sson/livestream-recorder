"""Nach einem Neustart steht keine Aufnahme mehr auf "nimmt auf"."""

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import app as webapp
import models
from models import Base, Recording


def test_interrupted_recordings_become_errors_at_startup(tmp_path, monkeypatch):
    db = tmp_path / "neustart.db"
    url = f"sqlite:///{db}"
    monkeypatch.setattr(webapp, "DATABASE_URL", url)
    monkeypatch.setattr(models, "DATABASE_URL", f"sqlite+aiosqlite:///{db}")
    partial = tmp_path / "livestream_1_20300101_200000.ts"
    partial.write_bytes(b"teil")
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    states = ("recording", "scheduled", "done", "transcribed", "error")
    with Session(engine) as s:
        s.add_all(Recording(name=st, url="https://example.invalid/a.m3u8", status=st) for st in states)
        s.commit()

    with TestClient(webapp.app):  # "with" durchläuft den App-Start
        with Session(engine) as s:
            rows = {r.name: r for r in s.query(Recording)}
    engine.dispose()

    assert rows["recording"].status == "error"
    assert "Neustart" in rows["recording"].error_message
    assert f"livestream_{rows['recording'].id}_*.ts" in rows["recording"].error_message
    for st in states[1:]:
        assert (rows[st].status, rows[st].error_message) == (st, None)
    assert partial.read_bytes() == b"teil"
