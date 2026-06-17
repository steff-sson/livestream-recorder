import subprocess
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from models import SYNC_DATABASE_URL as DATABASE_URL, Clip, Recording
OUTPUT_DIR = Path(__file__).resolve().parent.parent / "data"


def _get_session() -> Session:
    engine = create_engine(DATABASE_URL)
    return Session(engine)


def cut_clip(clip_id: int) -> str:
    session = _get_session()
    try:
        clip = session.get(Clip, clip_id)
        if clip is None:
            raise ValueError(f"Clip {clip_id} not found")

        recording = session.get(Recording, clip.recording_id)
        if recording is None:
            raise ValueError(f"Recording {clip.recording_id} not found")

        if recording.file_path is None:
            raise ValueError(f"Recording {clip.recording_id} has no file_path")

        # .ts-Datei für Clip-Schnitt suchen (hat Video)
        file_path = Path(recording.file_path)
        if file_path.suffix == ".mp3":
            ts_path = file_path.with_suffix(".ts")
            if ts_path.exists():
                video_path = ts_path
            else:
                video_path = file_path
        elif file_path.suffix == ".aac":
            ts_path = file_path.with_suffix(".ts")
            if ts_path.exists():
                video_path = ts_path
            else:
                video_path = file_path
        else:
            video_path = file_path

        output_path = OUTPUT_DIR / f"clip_{clip_id}_{recording.id}.mp4"

        cmd = [
            "ffmpeg",
            "-y",
            "-i", str(video_path),
            "-ss", str(clip.start_sec),
            "-to", str(clip.end_sec),
            "-c", "copy",
            str(output_path),
        ]

        print(f"[INFO] Cutting clip {clip_id}: {' '.join(cmd)}", flush=True)

        result = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=600,
        )

        if result.returncode != 0:
            raise RuntimeError(f"ffmpeg clip extraction failed (rc={result.returncode})")

        clip.status = "cut"
        clip.file_path = str(output_path)
        session.commit()

        print(f"[INFO] Clip {clip_id}: done → {output_path}", flush=True)
        return str(output_path)

    except Exception as e:
        session.rollback()
        print(f"[ERROR] Clip {clip_id}: {e}", flush=True)
        raise

    finally:
        session.close()


def get_clip_path(clip_id: int) -> str | None:
    session = _get_session()
    try:
        clip = session.get(Clip, clip_id)
        if clip is None:
            return None
        return clip.file_path
    finally:
        session.close()


def delete_clip(clip_id: int) -> bool:
    session = _get_session()
    try:
        clip = session.get(Clip, clip_id)
        if clip is None:
            return False

        if clip.file_path is not None:
            p = Path(clip.file_path)
            if p.exists():
                p.unlink()

        session.delete(clip)
        session.commit()

        print(f"[INFO] Clip {clip_id}: deleted", flush=True)
        return True

    except Exception as e:
        session.rollback()
        print(f"[ERROR] Clip {clip_id} delete: {e}", flush=True)
        return False

    finally:
        session.close()
