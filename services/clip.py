import json
import subprocess
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from models import SYNC_DATABASE_URL as DATABASE_URL, Clip, Recording
OUTPUT_DIR = Path(__file__).resolve().parent.parent / "data"


def _get_session() -> Session:
    engine = create_engine(DATABASE_URL)
    return Session(engine)


def _keyframe_before(path: Path, start_sec: float) -> float:
    """Letztes Schlüsselbild vor start_sec. Ohne Neukodierung kann das Bild nur dort beginnen, sonst startet es nach dem Ton."""
    def probe(*args: str) -> dict:
        out = subprocess.run(["ffprobe", "-v", "error", "-of", "json", *args, str(path)],
                             capture_output=True, text=True, timeout=120).stdout
        return json.loads(out or "{}")

    # Zeiten in .ts beginnen nicht bei 0; ffmpeg -ss rechnet ab Dateibeginn
    offset = float(probe("-show_entries", "format=start_time").get("format", {}).get("start_time") or 0)
    target = start_sec + offset
    packets = probe("-select_streams", "v:0", "-show_entries", "packet=pts_time,dts_time,flags",
                    "-read_intervals", f"{max(0.0, target - 20)}%{target + 1}").get("packets", [])
    # ffmpeg vergleicht -ss mit der dts, die bei B-Frames vor der pts liegt; 10 ms Luft gegen Rundung
    earlier = [float(k.get("dts_time", k["pts_time"])) for k in packets
               if "K" in k.get("flags", "") and "pts_time" in k and float(k["pts_time"]) <= target]
    return max(earlier) - offset - 0.01 if earlier else start_sec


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

        start = _keyframe_before(video_path, clip.start_sec)
        cmd = [
            "ffmpeg",
            "-y",
            "-i", str(video_path),
            # Am Dateibeginn ohne -ss, sonst fällt das erste Schlüsselbild weg
            *(["-ss", f"{start:.3f}"] if start > 0 else []),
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
