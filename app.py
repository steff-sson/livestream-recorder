from pathlib import Path
from contextlib import asynccontextmanager
import asyncio
import datetime
import os

import httpx
from fastapi import FastAPI, Form, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader, select_autoescape
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from models import Clip, Recording, Segment, init_db, SYNC_DATABASE_URL as DATABASE_URL

BASE_DIR = Path(__file__).parent
STATIC_DIR = BASE_DIR / "static"
TEMPLATE_DIR = BASE_DIR / "templates"


@asynccontextmanager
async def lifespan(app):
    Path(DATABASE_URL.split("///", 1)[1]).parent.mkdir(parents=True, exist_ok=True)
    await init_db()
    _mark_interrupted_recordings()  # vor dem Scheduler, der selbst neue Aufnahmen startet
    asyncio.create_task(schedule_checker())
    yield


app = FastAPI(title="Livestream Recorder", lifespan=lifespan)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
THEME_DIR = BASE_DIR / "theme"  # weitzelnet-ui Templates (make theme)
jinja_env = Environment(
    loader=FileSystemLoader([str(TEMPLATE_DIR), str(THEME_DIR)]),
    autoescape=select_autoescape(["html"]),  # Namen, Fehlertexte usw. sind Fremdtext
)
# Theme-Basis überschreibbar (CI-Smoke-Test lädt Theme vom Runner); ohne WN_BASE gilt der Default im base.html
if os.environ.get("WN_BASE"):
    jinja_env.globals["wn_base"] = os.environ["WN_BASE"]


def render(name: str, context: dict = None) -> HTMLResponse:
    t = jinja_env.get_template(name)
    html = t.render(**(context or {}))
    return HTMLResponse(html)


def get_session() -> Session:
    engine = create_engine(DATABASE_URL)
    return Session(engine)


def _mark_interrupted_recordings():
    """Aufnahmen laufen nur als Thread dieses Prozesses: "recording" beim Start heißt abgebrochen.

    Dateien bleiben unangetastet.
    """
    session = get_session()
    try:
        for r in session.query(Recording).filter(Recording.status == "recording").all():
            r.status = "error"
            r.error_message = (
                "Die Aufnahme wurde durch einen Neustart der App unterbrochen. "
                f"Eine unvollständige Datei kann im Datenordner liegen (livestream_{r.id}_*.ts)."
            )
            print(f"[WARN] Recording {r.id}: durch Neustart unterbrochen", flush=True)
        session.commit()
    finally:
        session.close()


async def schedule_checker():
    """Prüft alle 30s ob eine scheduled Recording gestartet werden soll."""
    while True:
        await asyncio.sleep(30)
        try:
            await asyncio.to_thread(_check_scheduled_recordings)
        except Exception as e:
            print(f"[ERROR] schedule_checker: {e}", flush=True)


def _check_scheduled_recordings():
    """Sync-Check: Scheduled Recordings mit abgelaufener Startzeit starten."""
    engine = create_engine(DATABASE_URL)
    session = Session(engine)
    try:
        now = datetime.datetime.now()
        recordings = session.query(Recording).filter(Recording.status == "scheduled").all()
        for r in recordings:
            if not r.start_time:
                continue
            try:
                # Startzeit kann "HH:MM" oder "YYYY-MM-DD HH:MM" sein
                if " " in r.start_time:
                    scheduled = datetime.datetime.strptime(r.start_time, "%Y-%m-%d %H:%M")
                else:
                    today = now.strftime("%Y-%m-%d")
                    scheduled = datetime.datetime.strptime(f"{today} {r.start_time}", "%Y-%m-%d %H:%M")
            except (ValueError, AttributeError):
                continue
            if scheduled <= now:
                r.status = "recording"
                session.commit()
                from services.recording import record
                import threading
                t = threading.Thread(target=record, args=(r.id,), daemon=True)
                t.start()
    finally:
        session.close()


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    session = get_session()
    try:
        recordings = session.query(Recording).order_by(Recording.created_at.desc()).all()
        data = []
        for r in recordings:
            duration_min = (r.duration or 0) // 60
            data.append({
                "id": r.id,
                "name": r.name,
                "url": r.url,
                "start_time": r.start_time or "",
                "duration_minutes": duration_min,
                "trigger_words": r.trigger_words or "",
                "status": r.status,
                "file_path": r.file_path,
                "created_at": r.created_at or "",
                "error_message": r.error_message,
            })
        return render("index.html", {"request": request, "recordings": data})
    finally:
        session.close()


@app.post("/recordings")
async def create_recording(
    request: Request,
    name: str = Form(...),
    url: str = Form(...),
    start_date: str = Form(...),
    start_time: str = Form(...),
    duration_minutes: int = Form(...),
    trigger_words: str = Form(...),
):
    error = validate_stream_url(url)
    if error:
        session = get_session()
        try:
            recordings = session.query(Recording).order_by(Recording.created_at.desc()).all()
            data = []
            for r in recordings:
                duration_min = (r.duration or 0) // 60
                data.append({
                    "id": r.id, "name": r.name, "url": r.url,
                    "start_time": r.start_time or "", "duration_minutes": duration_min,
                    "trigger_words": r.trigger_words or "", "status": r.status,
                    "file_path": r.file_path, "created_at": r.created_at or "",
                    "error_message": r.error_message,
                })
            return render("index.html", {"request": request, "recordings": data, "url_error": error})
        finally:
            session.close()

    session = get_session()
    try:
        duration_sec = duration_minutes * 60
        recording = Recording(
            name=name,
            url=url,
            start_time=f"{start_date} {start_time}",
            duration=duration_sec,
            trigger_words=trigger_words,
            status="scheduled",
        )
        session.add(recording)
        session.commit()
        recording_id = recording.id

        return RedirectResponse(url=f"/recordings/{recording_id}", status_code=303)
    finally:
        session.close()


def validate_stream_url(url: str) -> str | None:
    """Prüft ob die URL ein gültiger HLS-Stream ist. Gibt Fehlermeldung zurück oder None."""
    if not url.startswith(("http://", "https://")):
        return "URL muss mit http:// oder https:// beginnen."
    try:
        resp = httpx.head(url, timeout=10, follow_redirects=True)
        ct = resp.headers.get("content-type", "")
        if resp.status_code >= 400:
            return f"URL nicht erreichbar (HTTP {resp.status_code})."
        if "mpegurl" not in ct and "m3u8" not in ct and "octet-stream" not in ct:
            return f"URL ist kein HLS-Stream (Content-Type: {ct}). Erwartet: application/vnd.apple.mpegurl oder application/x-mpegurl."
    except httpx.ConnectError:
        return "Verbindung zur URL fehlgeschlagen."
    except httpx.TimeoutException:
        return "URL antwortet nicht (Timeout)."
    except Exception as e:
        return f"URL-Prüfung fehlgeschlagen: {e}"
    return None


@app.get("/recordings/{recording_id}", response_class=HTMLResponse)
async def detail(request: Request, recording_id: int):
    session = get_session()
    try:
        recording = session.get(Recording, recording_id)
        if recording is None:
            return render("index.html", {"request": request, "recordings": [], "error": "Recording not found"})

        duration_min = (recording.duration or 0) // 60
        r_data = {
            "id": recording.id,
            "name": recording.name,
            "url": recording.url,
            "start_time": recording.start_time or "",
            "duration_minutes": duration_min,
            "trigger_words": recording.trigger_words or "",
            "status": recording.status,
            "file_path": recording.file_path,
            "created_at": recording.created_at or "",
            "error_message": recording.error_message,
        }

        segments = session.query(Segment).filter(Segment.recording_id == recording_id).order_by(Segment.start_sec).all()
        seg_data = []
        for s in segments:
            seg_data.append({
                "start_sec": s.start_sec,
                "end_sec": s.end_sec,
                "start_display": _format_ts(s.start_sec),
                "text": s.text or "",
            })

        clips = session.query(Clip).filter(Clip.recording_id == recording_id).all()
        clip_data = []
        for c in clips:
            clip_data.append({
                "id": c.id,
                "trigger_word": c.trigger_word or "",
                "start_sec": c.start_sec,
                "end_sec": c.end_sec,
                "start_display": c.start_display or _format_ts(c.start_sec),
                "end_display": c.end_display or _format_ts(c.end_sec),
                "status": c.status,
                "llm_reason": c.llm_reason or "",
            })

        return render("detail.html", {
            "request": request,
            "recording": r_data,
            "segments": seg_data,
            "clips": clip_data,
        })
    finally:
        session.close()


@app.post("/recordings/{recording_id}/start")
async def start_recording(recording_id: int):
    from services.recording import record
    record(recording_id)
    return RedirectResponse(url=f"/recordings/{recording_id}", status_code=303)


@app.get("/api/find-station")
async def find_station(name: str):
    """Sucht Sender-URL in Free-TV/IPTV Repo."""
    from services.recording import find_station
    import json

    url = find_station(name)
    if url:
        return {"url": url}
    return {"url": None, "error": f"Sender '{name}' nicht gefunden"}


@app.post("/recordings/{recording_id}/retranscribe")
async def retranscribe(recording_id: int):
    from services.transcription import transcribe, auto_search_and_clips

    session = get_session()
    try:
        recording = session.get(Recording, recording_id)
        if recording:
            recording.status = "done"
            session.commit()
    finally:
        session.close()

    transcribe(recording_id)
    auto_search_and_clips(recording_id)
    return RedirectResponse(url=f"/recordings/{recording_id}", status_code=303)


@app.post("/recordings/{recording_id}/search")
async def search_recording(recording_id: int, trigger_word: str = Form(...)):
    from services.transcription import search_with_llm, search_triggerwords
    from services.boundary import find_clip_boundary, format_timestamp, parse_timestamp

    session = get_session()
    try:
        results = search_with_llm(recording_id, trigger_word)

        if results:
            for result in results:
                clip = Clip(
                    recording_id=recording_id,
                    trigger_word=result["trigger_word"],
                    start_sec=max(0, result["start_sec"] - 5),
                    end_sec=result["end_sec"] + 5,
                    start_display=format_timestamp(max(0, result["start_sec"] - 5)),
                    end_display=format_timestamp(result["end_sec"] + 5),
                    status="proposed",
                    llm_reason=result["reason"],
                )
                session.add(clip)
        else:
            groups = search_triggerwords(recording_id, [trigger_word])
            for group in groups:
                segments = [{"start_sec": s["start_sec"], "end_sec": s["end_sec"], "text": s["text"]} for s in group["segments"]]
                boundary = find_clip_boundary(segments, trigger_word)
                clip = Clip(
                    recording_id=recording_id,
                    trigger_word=trigger_word,
                    start_sec=max(0, parse_timestamp(boundary.start) - 5),
                    end_sec=parse_timestamp(boundary.end) + 5,
                    start_display=format_timestamp(max(0, parse_timestamp(boundary.start) - 5)),
                    end_display=format_timestamp(parse_timestamp(boundary.end) + 5),
                    status="proposed",
                    llm_reason=boundary.reason,
                )
                session.add(clip)

        session.commit()
        return RedirectResponse(url=f"/recordings/{recording_id}", status_code=303)
    finally:
        session.close()


@app.post("/clips/{clip_id}/update")
async def update_clip(clip_id: int, start_display: str = Form(...), end_display: str = Form(...)):
    from services.clip import cut_clip

    session = get_session()
    try:
        clip = session.get(Clip, clip_id)
        if clip is None or clip.status not in ['proposed', 'cut']:
            return RedirectResponse(url="/", status_code=303)

        clip.start_sec = _parse_ts(start_display)
        clip.end_sec = _parse_ts(end_display)
        clip.start_display = start_display
        clip.end_display = end_display
        clip.status = "proposed"
        session.commit()

        cut_clip(clip_id)
        return RedirectResponse(url=f"/recordings/{clip.recording_id}", status_code=303)
    finally:
        session.close()


@app.get("/clips/{clip_id}/download")
async def download_clip(clip_id: int):
    from services.clip import get_clip_path
    path = get_clip_path(clip_id)
    if path and Path(path).exists():
        return FileResponse(path, media_type="video/mp4", filename=f"clip_{clip_id}.mp4")
    return RedirectResponse(url="/", status_code=303)


@app.post("/clips/{clip_id}/delete")
async def delete_clip(clip_id: int):
    from services.clip import delete_clip
    session = get_session()
    try:
        clip = session.get(Clip, clip_id)
        recording_id = clip.recording_id if clip else None
        delete_clip(clip_id)
        if recording_id:
            return RedirectResponse(url=f"/recordings/{recording_id}", status_code=303)
        return RedirectResponse(url="/", status_code=303)
    finally:
        session.close()


@app.get("/recordings/{recording_id}/download")
async def download_recording(recording_id: int):
    session = get_session()
    try:
        recording = session.get(Recording, recording_id)
        if recording and recording.file_path and Path(recording.file_path).exists():
            return FileResponse(recording.file_path, media_type="video/mp2t", filename=f"recording_{recording_id}.ts")
        return RedirectResponse(url="/", status_code=303)
    finally:
        session.close()


@app.post("/recordings/{recording_id}/delete")
async def delete_recording(recording_id: int):
    session = get_session()
    try:
        recording = session.get(Recording, recording_id)
        if recording:
            if recording.file_path:
                p = Path(recording.file_path)
                if p.exists():
                    p.unlink()
                aac = p.with_suffix(".aac")
                if aac.exists():
                    aac.unlink()
            for clip in session.query(Clip).filter(Clip.recording_id == recording_id).all():
                if clip.file_path:
                    cp = Path(clip.file_path)
                    if cp.exists():
                        cp.unlink()
                session.delete(clip)
            session.delete(recording)
            session.commit()
        return RedirectResponse(url="/", status_code=303)
    finally:
        session.close()


@app.get("/config", response_class=HTMLResponse)
async def config_page(request: Request, success: bool = False, error: str = ""):
    from services.transcription import CONFIG_PATH, load_config
    cfg = load_config()
    return render("config.html", {"request": request, "config": cfg, "config_path": CONFIG_PATH, "success": success, "error": error})


@app.post("/config")
async def save_config(
    request: Request,
    api_base: str = Form(""),
    api_key: str = Form(""),
    transcription_api_base: str = Form(""),
    transcription_api_key: str = Form(""),
    transcription_model: str = Form(""),
    clipfinder_api_base: str = Form(""),
    clipfinder_api_key: str = Form(""),
    clipfinder_model: str = Form(""),
    language: str = Form("de"),
):
    from services.transcription import CONFIG_KEYS, CONFIG_PATH, load_config
    config_path = CONFIG_PATH

    # Leere Felder werden nicht geschrieben: der Fallback greift dann
    values = {
        "LIVESTREAM_API_BASE": api_base.strip(),
        "LIVESTREAM_API_KEY": api_key.strip(),
        "LIVESTREAM_TRANSCRIPTION_API_BASE": transcription_api_base.strip(),
        "LIVESTREAM_TRANSCRIPTION_API_KEY": transcription_api_key.strip(),
        "LIVESTREAM_TRANSCRIPTION_MODEL": transcription_model.strip(),
        "LIVESTREAM_CLIPFINDER_API_BASE": clipfinder_api_base.strip(),
        "LIVESTREAM_CLIPFINDER_API_KEY": clipfinder_api_key.strip(),
        "LIVESTREAM_CLIPFINDER_MODEL": clipfinder_model.strip(),
        "LIVESTREAM_LANGUAGE": language.strip() or "de",
    }
    lines = [f"{key}={value}" for key, value in values.items() if value]

    existing = config_path.read_text() if config_path.exists() else ""
    for key in (*CONFIG_KEYS, "LIVESTREAM_PROVIDER"):  # PROVIDER: Altlast aus Cortecs-Zeit
        existing = "\n".join(l for l in existing.splitlines() if not l.startswith(key + "="))

    try:
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.touch(mode=0o600)
        config_path.write_text("\n".join([*existing.strip().splitlines(), *lines]) + "\n")
    except OSError as e:
        print(f"[ERROR] Config nicht schreibbar: {e}", flush=True)
        return render("config.html", {
            "request": request, "config": load_config(), "config_path": config_path, "success": False,
            "error": f"Nicht gespeichert: {config_path} ist nicht beschreibbar ({e.strerror}).",
        })

    return RedirectResponse(url="/config?success=true", status_code=303)


def _format_ts(seconds: float) -> str:
    total = int(seconds)
    h = total // 3600
    m = (total % 3600) // 60
    s = total % 60
    return f"{h:02d}:{m:02d}:{s:02d}"


def _parse_ts(ts: str) -> float:
    parts = ts.split(":")
    if len(parts) != 3:
        return 0.0
    return int(parts[0]) * 3600.0 + int(parts[1]) * 60.0 + int(parts[2])
