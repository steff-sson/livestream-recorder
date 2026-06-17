import os
import sys
import time
from pathlib import Path

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from models import SYNC_DATABASE_URL as DATABASE_URL, Recording, Segment

CONFIG_PATH = Path(os.environ.get("CONFIG_PATH", str(Path.home() / ".config" / "automation" / "config.env")))


def load_config() -> dict:
    defaults = {
        "language": "de",
        "provider": "cortecs",
        "api_base": "https://api.cortecs.ai/v1",
        "transcription_model": "voxtral-mini-transcribe-2602",
        "clipfinder_model": "deepseek-v4-flash",
    }

    config = dict(defaults)

    if CONFIG_PATH.exists():
        for line in CONFIG_PATH.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                key, value = line.split("=", 1)
                config[key.strip()] = value.strip().strip('"').strip("'")

    api_key = config.get("LIVESTREAM_API_KEY", "")
    if not api_key:
        raise ValueError("LIVESTREAM_API_KEY not set in config")

    return {
        "api_key": api_key,
        "provider": config.get("LIVESTREAM_PROVIDER", defaults["provider"]),
        "api_base": config.get("LIVESTREAM_API_BASE", defaults["api_base"]),
        "transcription_model": config.get("LIVESTREAM_TRANSCRIPTION_MODEL", defaults["transcription_model"]),
        "clipfinder_model": config.get("LIVESTREAM_CLIPFINDER_MODEL", defaults["clipfinder_model"]),
        "language": config.get("LIVESTREAM_LANGUAGE", defaults["language"]),
    }


def _get_session() -> Session:
    engine = create_engine(DATABASE_URL)
    return Session(engine)


def transcribe(recording_id: int) -> list[dict]:
    from services.recording import extract_audio

    cfg = load_config()
    session = _get_session()

    try:
        recording = session.get(Recording, recording_id)
        if recording is None:
            print(f"[ERROR] Recording {recording_id} not found", flush=True)
            return []

        if not recording.file_path:
            print(f"[ERROR] Recording {recording_id} has no file_path", flush=True)
            return []

        # Audio-Datei finden: .mp3 direkt nutzen, .ts → .aac extrahieren
        file_path = Path(recording.file_path)
        if file_path.suffix == ".mp3":
            audio_path = file_path
        elif file_path.suffix == ".aac":
            audio_path = file_path
        else:
            audio_path = file_path.with_suffix(".aac")
            if not audio_path.exists():
                print(f"[INFO] Extracting audio from {recording.file_path}", flush=True)
                extract_audio(recording.file_path)

        print(f"[INFO] Uploading {audio_path} for transcription", flush=True)

        with open(audio_path, "rb") as f:
            response = httpx.post(
                f"{cfg['api_base']}/audio/transcriptions",
                headers={"Authorization": f"Bearer {cfg['api_key']}"},
                files={"file": (audio_path.name, f, "audio/aac")},
                data={
                    "model": cfg["transcription_model"],
                    "language": cfg["language"],
                    "response_format": "verbose_json",
                    "timestamp_granularities": "word",
                },
                timeout=1800,
            )

        response.raise_for_status()
        data = response.json()
        raw_segments = data.get("segments", [])

        # Voxtral liefert Word-Level Segmente mit start/end/text
        # Filtere Full-Text-Segmente heraus (Dauer > 10s = kein Word-Level)
        word_segments = []
        for seg in raw_segments:
            if seg.get("start") is not None and seg.get("text"):
                start = float(seg["start"])
                end = float(seg["end"])
                duration = end - start
                # Nur Word-Level Segmente (< 10s Dauer) behalten
                if duration < 10.0:
                    word_segments.append({
                        "start": start,
                        "end": end,
                        "text": seg["text"].strip(),
                    })

        # Subtitle-Style Gruppierung: 10 Wörter pro Segment
        WORDS_PER_SEGMENT = 10
        segments = []
        for i in range(0, len(word_segments), WORDS_PER_SEGMENT):
            chunk = word_segments[i:i + WORDS_PER_SEGMENT]
            segments.append({
                "start": chunk[0]["start"],
                "end": chunk[-1]["end"],
                "text": " ".join(s["text"] for s in chunk),
            })

        # Fallback: Wenn keine Segmente aber Text vorhanden
        if not segments and data.get("text"):
            full_text = data["text"].strip()
            if full_text:
                segments = [{"start": 0.0, "end": 0.0, "text": full_text}]

        for seg in segments:
            db_seg = Segment(
                recording_id=recording_id,
                start_sec=seg["start"],
                end_sec=seg["end"],
                text=seg.get("text", ""),
            )
            session.add(db_seg)

        recording.status = "transcribed"
        session.commit()

        print(f"[INFO] Recording {recording_id}: {len(segments)} segments saved", flush=True)
        return segments

    except Exception as e:
        session.rollback()
        try:
            recording.status = "error"
            recording.error_message = str(e)
            session.commit()
        except Exception:
            session.rollback()
        print(f"[ERROR] Transcription failed for recording {recording_id}: {e}", flush=True)
        return []

    finally:
        session.close()


def search_triggerwords(recording_id: int, trigger_words: list[str]) -> list[dict]:
    session = _get_session()

    try:
        rows = (
            session.query(Segment)
            .filter(Segment.recording_id == recording_id)
            .order_by(Segment.start_sec)
            .all()
        )

        if not rows:
            print(f"[INFO] No segments found for recording {recording_id}", flush=True)
            return []

        segments = [
            {"start_sec": r.start_sec, "end_sec": r.end_sec, "text": r.text or ""}
            for r in rows
        ]

        groups = []
        for word in trigger_words:
            word_lower = word.lower()
            matches = [s for s in segments if word_lower in s["text"].lower()]

            if not matches:
                continue

            current_group = [matches[0]]
            for m in matches[1:]:
                if m["start_sec"] - current_group[-1]["end_sec"] < 300:
                    current_group.append(m)
                else:
                    groups.append(_build_group(word, current_group))
                    current_group = [m]
            groups.append(_build_group(word, current_group))

        print(f"[INFO] Found {len(groups)} trigger word groups for recording {recording_id}", flush=True)
        return groups

    except Exception as e:
        print(f"[ERROR] Triggerword search failed for recording {recording_id}: {e}", flush=True)
        return []

    finally:
        session.close()


def _build_group(word: str, segs: list[dict]) -> dict:
    return {
        "trigger_word": word,
        "segments": segs,
        "suggested_start": segs[0]["start_sec"],
        "suggested_end": segs[-1]["end_sec"],
    }


def auto_search_and_clips(recording_id: int) -> list[dict]:
    """LLM-gestützte Suche nach Triggerwörtern. Erstellt Clip-Vorschläge."""
    from models import Clip
    from services.boundary import format_timestamp

    session = _get_session()
    try:
        recording = session.get(Recording, recording_id)
        if not recording or not recording.trigger_words:
            return []

        trigger_words = [w.strip() for w in recording.trigger_words.split(",") if w.strip()]
        if not trigger_words:
            return []

        clips = []

        for word in trigger_words:
            results = search_with_llm(recording_id, word)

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
                    clips.append(clip)
            else:
                groups = search_triggerwords(recording_id, [word])
                for group in groups:
                    from services.boundary import find_clip_boundary, parse_timestamp
                    segments = [{"start_sec": s["start_sec"], "end_sec": s["end_sec"], "text": s["text"]} for s in group["segments"]]
                    boundary = find_clip_boundary(segments, word)
                    clip = Clip(
                        recording_id=recording_id,
                        trigger_word=word,
                        start_sec=max(0, parse_timestamp(boundary.start) - 5),
                        end_sec=parse_timestamp(boundary.end) + 5,
                        start_display=format_timestamp(max(0, parse_timestamp(boundary.start) - 5)),
                        end_display=format_timestamp(parse_timestamp(boundary.end) + 5),
                        status="proposed",
                        llm_reason=boundary.reason,
                    )
                    session.add(clip)
                    clips.append(clip)

        session.commit()
        print(f"[INFO] Created {len(clips)} clip proposals for recording {recording_id}", flush=True)
        return clips

    except Exception as e:
        session.rollback()
        print(f"[ERROR] auto_search_and_clips failed for recording {recording_id}: {e}", flush=True)
        return []

    finally:
        session.close()


def search_with_llm(recording_id: int, query: str) -> list[dict]:
    """LLM-gestützte Suche: Findet ALLE Treffer, gruppieren, LLM pro Gruppe."""
    import re
    import httpx
    from services.boundary import format_timestamp, parse_timestamp, ClipBoundary

    session = _get_session()
    try:
        rows = (
            session.query(Segment)
            .filter(Segment.recording_id == recording_id)
            .order_by(Segment.start_sec)
            .all()
        )

        if not rows:
            print(f"[INFO] No segments found for recording {recording_id}", flush=True)
            return []

        # 1. ALLE Treffer finden (nicht nur ersten)
        query_lower = query.lower()
        match_indices = []
        for i, seg in enumerate(rows):
            if query_lower in (seg.text or "").lower():
                match_indices.append(i)

        if not match_indices:
            print(f"[INFO] Trigger '{query}' not found in transcript", flush=True)
            return []

        print(f"[INFO] Found {len(match_indices)} matches for '{query}'", flush=True)

        # 2. Gruppieren: Treffer < 300s (5 Min) = ein Clip
        GROUP_GAP = 300
        groups = []
        current_group = [match_indices[0]]
        for m in match_indices[1:]:
            if rows[m].start_sec - rows[current_group[-1]].start_sec < GROUP_GAP:
                current_group.append(m)
            else:
                groups.append(current_group)
                current_group = [m]
        groups.append(current_group)

        print(f"[INFO] Grouped into {len(groups)} clips", flush=True)

        # 3. Pro Gruppe: Kontext extrahieren + LLM
        cfg = load_config()
        clips = []

        for group_idx, group in enumerate(groups):
            CONTEXT = 50
            start = max(0, group[0] - CONTEXT)
            end = min(len(rows), group[-1] + CONTEXT + 1)
            context_segs = rows[start:end]

            segments = []
            for seg in context_segs:
                ts = format_timestamp(seg.start_sec)
                segments.append(f"[{ts}] {seg.text or ''}")
            transcript_text = "\n".join(segments)

            prompt = (
                f'Du hast folgendes Transkript einer deutschen TV-Sendung:\n\n'
                f"{transcript_text}\n\n"
                f'Finde die genaue Szene zum Suchbegriff: "{query}"\n\n'
                f'Prüfe ob der Anfang (Anmoderation, erster Satz, Themeneinführung) '
                f'und das Ende (Verabschiedung, Themenwechsel, nächster Beitrag) '
                f'komplett enthalten sind. Schneide NICHT mitten in einer Szene ab.\n\n'
                f"Antworte NUR mit einem JSON-Objekt:\n"
                f'{{"start": "HH:MM:SS", "end": "HH:MM:SS", "reason": "Kurze Begründung"}}'
            )

            try:
                resp = httpx.post(
                    f"{cfg['api_base']}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {cfg['api_key']}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": cfg["clipfinder_model"],
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0.1,
                    },
                    timeout=120,
                )
                resp.raise_for_status()

                raw = resp.json()["choices"][0]["message"]["content"]
                json_match = re.search(r"\{.*\}", raw, re.DOTALL)
                if not json_match:
                    print(f"[WARN] LLM: no JSON in response for group {group_idx}", flush=True)
                    continue

                parsed = ClipBoundary.model_validate_json(json_match.group())
                clips.append({
                    "trigger_word": query,
                    "start_sec": parse_timestamp(parsed.start),
                    "end_sec": parse_timestamp(parsed.end),
                    "start_display": parsed.start,
                    "end_display": parsed.end,
                    "reason": parsed.reason,
                })

            except Exception as e:
                print(f"[WARN] LLM failed for group {group_idx}: {e}", flush=True)
                continue

        print(f"[INFO] Created {len(clips)} clip proposals for '{query}'", flush=True)
        return clips

    except Exception as e:
        print(f"[ERROR] LLM search failed for recording {recording_id}: {e}", flush=True)
        return []

    finally:
        session.close()
