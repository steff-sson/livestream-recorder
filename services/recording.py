import subprocess
import os
import datetime
from pathlib import Path

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from models import SYNC_DATABASE_URL as DATABASE_URL, Recording
BASE_DIR = Path.home() / "github" / "livestream-recorder"
LOG_DIR = BASE_DIR / "logs"
OUTPUT_DIR = Path.home() / "tmp"

STATION_URL = "https://raw.githubusercontent.com/Free-TV/IPTV/master/playlists/playlist_germany.m3u8"


def format_duration(seconds: int) -> str:
    hours = seconds // 3600
    minutes = (seconds % 3600) // 60
    if hours > 0:
        return f"{hours}h {minutes}min"
    return f"{minutes}min"


def _get_session() -> Session:
    engine = create_engine(DATABASE_URL)
    return Session(engine)


def record(recording_id: int) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    session = _get_session()
    try:
        recording = session.get(Recording, recording_id)
        if recording is None:
            print(f"[ERROR] Recording {recording_id} not found", flush=True)
            return

        recording.status = "recording"
        session.commit()

        date_str = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        output_path = OUTPUT_DIR / f"livestream_{recording_id}_{date_str}.ts"
        log_path = LOG_DIR / f"{recording_id}.log"

        duration = recording.duration or 3600
        timeout = duration + 300

        cmd = [
            "ffmpeg",
            "-i", recording.url,
            "-t", str(duration),
            "-c", "copy",
            "-f", "mpegts",
            str(output_path),
        ]

        print(f"[INFO] Recording {recording_id}: {' '.join(cmd)}", flush=True)

        with open(log_path, "w") as log_file:
            result = subprocess.run(
                cmd,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                timeout=timeout,
            )

        if result.returncode != 0:
            recording.status = "error"
            recording.error_message = f"ffmpeg exited with code {result.returncode}"
            session.commit()
            print(f"[ERROR] Recording {recording_id}: ffmpeg failed (rc={result.returncode})", flush=True)
            return

        recording.status = "done"
        recording.file_path = str(output_path)
        session.commit()
        print(f"[INFO] Recording {recording_id}: done → {output_path}", flush=True)

        # Auto-Transkription + Clip-Suche
        try:
            from services.transcription import transcribe, auto_search_and_clips
            print(f"[INFO] Recording {recording_id}: starting auto-transcription", flush=True)
            transcribe(recording_id)
            print(f"[INFO] Recording {recording_id}: starting auto clip search", flush=True)
            auto_search_and_clips(recording_id)
            print(f"[INFO] Recording {recording_id}: auto-processing complete", flush=True)
        except Exception as e:
            print(f"[ERROR] Recording {recording_id}: auto-processing failed: {e}", flush=True)

    except subprocess.TimeoutExpired:
        recording.status = "error"
        recording.error_message = f"ffmpeg timeout after {timeout}s"
        session.commit()
        print(f"[ERROR] Recording {recording_id}: timeout after {timeout}s", flush=True)

    except Exception as e:
        recording.status = "error"
        recording.error_message = str(e)
        session.commit()
        print(f"[ERROR] Recording {recording_id}: {e}", flush=True)

    finally:
        session.close()


def extract_audio(ts_path: str) -> str:
    ts = Path(ts_path)
    aac_path = ts.with_suffix(".aac")

    cmd = [
        "ffmpeg",
        "-i", str(ts),
        "-vn",
        "-acodec", "copy",
        str(aac_path),
    ]

    print(f"[INFO] Extracting audio: {' '.join(cmd)}", flush=True)

    result = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=300,
    )

    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg audio extraction failed (rc={result.returncode})")

    return str(aac_path)


def find_station(name: str) -> str | None:
    """Sucht Sender-URL in Free-TV/IPTV Repo. Gibt URL zurück oder None."""
    try:
        resp = httpx.get(STATION_URL, timeout=10, follow_redirects=True)
        resp.raise_for_status()

        lines = resp.text.split('\n')
        name_lower = name.lower().strip()

        for i, line in enumerate(lines):
            if 'tvg-name="' in line.lower():
                # Extrahiere tvg-name
                start = line.lower().find('tvg-name="') + 10
                end = line.find('"', start)
                if start > 9 and end > start:
                    tvg_name = line[start:end].lower().strip()
                    # Prüfe ob Name übereinstimmt
                    if name_lower in tvg_name or tvg_name in name_lower:
                        # Nächste Zeile ist die URL
                        if i + 1 < len(lines):
                            url = lines[i + 1].strip()
                            if url.startswith('http'):
                                return url

        return None

    except Exception as e:
        print(f"[ERROR] find_station failed: {e}", flush=True)
        return None
