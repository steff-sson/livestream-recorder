import subprocess
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

import app as webapp
from services import clip, transcription


def test_config_is_saved_and_overwritten(tmp_path, monkeypatch):
    path = tmp_path / "neu" / "config.env"
    monkeypatch.setattr(transcription, "CONFIG_PATH", path)
    client = TestClient(webapp.app)

    for model in ("m1", "m2"):
        resp = client.post("/config", data={"api_base": "https://x.example/v1", "api_key": "geheim", "transcription_model": model})
        assert resp.status_code == 200
        assert "Config gespeichert" in resp.text

    assert path.read_text().splitlines() == [
        "LIVESTREAM_API_BASE=https://x.example/v1",
        "LIVESTREAM_API_KEY=geheim",
        "LIVESTREAM_TRANSCRIPTION_MODEL=m2",
        "LIVESTREAM_LANGUAGE=de",
    ]
    assert path.stat().st_mode & 0o777 == 0o600


def test_config_not_writable_shows_message(tmp_path, monkeypatch):
    blocker = tmp_path / "datei"
    blocker.write_text("")
    monkeypatch.setattr(transcription, "CONFIG_PATH", blocker / "config.env")

    resp = TestClient(webapp.app).post("/config", data={"api_key": "x"})

    assert resp.status_code == 200
    assert "Nicht gespeichert" in resp.text


def _starts(path: Path) -> list[float]:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=start_time", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return [float(x) for x in out.split()]


def test_clip_video_and_audio_start_together(tmp_path, monkeypatch):
    """Schnitt zwischen zwei Keyframes (Abstand 2 s): das Bild darf nicht erst nach dem Ton beginnen."""
    src = tmp_path / "rec.ts"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=d=12:r=25:s=160x120",
                    "-f", "lavfi", "-i", "sine=d=12", "-c:v", "libx264", "-g", "50", "-keyint_min", "50",
                    "-sc_threshold", "0", "-c:a", "aac", str(src)], check=True)
    c = SimpleNamespace(id=1, recording_id=1, start_sec=5.0, end_sec=9.0, status="proposed", file_path=None)
    rec = SimpleNamespace(id=1, file_path=str(src))
    session = SimpleNamespace(get=lambda model, pk: c if model is clip.Clip else rec,
                              commit=lambda: None, rollback=lambda: None, close=lambda: None)
    monkeypatch.setattr(clip, "_get_session", lambda: session)
    monkeypatch.setattr(clip, "OUTPUT_DIR", tmp_path)

    starts = _starts(Path(clip.cut_clip(1)))

    assert max(starts) - min(starts) < 0.1
