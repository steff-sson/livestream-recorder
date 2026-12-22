import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from models import SYNC_DATABASE_URL as DATABASE_URL, Recording, Segment

CONFIG_PATH = Path(os.environ.get("CONFIG_PATH", str(Path.home() / ".config" / "automation" / "config.env")))


# Config-Keys in config.env. Je Dienst (transcription | clipfinder):
#   API-Basis-URL: LIVESTREAM_<DIENST>_API_BASE, sonst LIVESTREAM_API_BASE
#   API-Key:       LIVESTREAM_<DIENST>_API_KEY,  sonst LIVESTREAM_API_KEY
#   Modell:        LIVESTREAM_<DIENST>_MODEL (kein Fallback)
CONFIG_KEYS = (
    "LIVESTREAM_API_BASE",
    "LIVESTREAM_API_KEY",
    "LIVESTREAM_TRANSCRIPTION_API_BASE",
    "LIVESTREAM_TRANSCRIPTION_API_KEY",
    "LIVESTREAM_TRANSCRIPTION_MODEL",
    "LIVESTREAM_CLIPFINDER_API_BASE",
    "LIVESTREAM_CLIPFINDER_API_KEY",
    "LIVESTREAM_CLIPFINDER_MODEL",
    "LIVESTREAM_LANGUAGE",
)


def load_config() -> dict:
    """Liest config.env. Liefert Rohwerte (leer = nicht gesetzt), Fallbacks löst resolve_endpoint() auf."""
    raw = {}

    if CONFIG_PATH.exists():
        for line in CONFIG_PATH.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                key, value = line.split("=", 1)
                raw[key.strip()] = value.strip().strip('"').strip("'")

    return {
        "api_base": raw.get("LIVESTREAM_API_BASE", ""),
        "api_key": raw.get("LIVESTREAM_API_KEY", ""),
        "transcription_api_base": raw.get("LIVESTREAM_TRANSCRIPTION_API_BASE", ""),
        "transcription_api_key": raw.get("LIVESTREAM_TRANSCRIPTION_API_KEY", ""),
        "transcription_model": raw.get("LIVESTREAM_TRANSCRIPTION_MODEL", ""),
        "clipfinder_api_base": raw.get("LIVESTREAM_CLIPFINDER_API_BASE", ""),
        "clipfinder_api_key": raw.get("LIVESTREAM_CLIPFINDER_API_KEY", ""),
        "clipfinder_model": raw.get("LIVESTREAM_CLIPFINDER_MODEL", ""),
        "language": raw.get("LIVESTREAM_LANGUAGE") or "de",
    }


def resolve_endpoint(cfg: dict, service: str) -> dict:
    """Liefert {api_base, api_key, model} für service 'transcription' oder 'clipfinder'.

    Fallback: <service>_api_base → api_base, <service>_api_key → api_key.
    Fehlt ein Wert, wird ValueError mit den betroffenen config.env-Keys geworfen.
    """
    prefix = f"LIVESTREAM_{service.upper()}"
    base = cfg[f"{service}_api_base"] or cfg["api_base"]
    key = cfg[f"{service}_api_key"] or cfg["api_key"]
    model = cfg[f"{service}_model"]

    missing = []
    if not base:
        missing.append(f"{prefix}_API_BASE (oder LIVESTREAM_API_BASE)")
    if not key:
        missing.append(f"{prefix}_API_KEY (oder LIVESTREAM_API_KEY)")
    if not model:
        missing.append(f"{prefix}_MODEL")
    if missing:
        raise ValueError(f"Konfiguration für {service} unvollständig in config.env: {', '.join(missing)}")

    return {"api_base": base.rstrip("/"), "api_key": key, "model": model}


WORDS_PER_SEGMENT = 10


def _timed_items(items) -> list[dict]:
    """Filtert Antwort-Einträge mit Text und gültigem start/end. Akzeptiert 'word' oder 'text'."""
    result = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        text = str(item.get("word") or item.get("text") or "").strip()
        start, end = item.get("start"), item.get("end")
        if not text or start is None or end is None:
            continue
        try:
            start, end = float(start), float(end)
        except (TypeError, ValueError):
            continue
        if end < start:
            continue
        result.append({"start": start, "end": end, "text": text})
    return result


def _group_units(units: list[dict]) -> list[dict]:
    """Subtitle-Style Gruppierung: WORDS_PER_SEGMENT Einheiten pro Segment."""
    segments = []
    for i in range(0, len(units), WORDS_PER_SEGMENT):
        chunk = units[i:i + WORDS_PER_SEGMENT]
        segments.append({
            "start": chunk[0]["start"],
            "end": chunk[-1]["end"],
            "text": " ".join(u["text"] for u in chunk),
        })
    return segments


def parse_transcription(data: dict) -> list[dict]:
    """Verarbeitet eine verbose_json-Antwort zu Segmenten {start, end, text}.

    Reihenfolge: 'words' (Wort-Zeitstempel, gruppiert), sonst 'segments' (Segment-Zeitstempel).
    Ohne gültige Zeitstempel wird ValueError geworfen – es werden keine Zeiten geschätzt.
    """
    words = _timed_items(data.get("words"))
    if words:
        return _group_units(words)

    segments = _timed_items(data.get("segments"))
    if not segments:
        raise ValueError("Transkription liefert keine Zeitstempel (weder 'words' noch 'segments' mit start/end)")

    # Provider, die einzelne Wörter als 'segments' liefern: zu Blöcken gruppieren. Sätze bleiben Sätze.
    if all(len(s["text"].split()) == 1 for s in segments):
        return _group_units(segments)
    return segments


def _get_session() -> Session:
    engine = create_engine(DATABASE_URL)
    return Session(engine)


CHUNK_SEC = 300        # feste Stücklänge; Offset eines Stücks = Index * CHUNK_SEC
MAX_RETRIES = 2        # Wiederholungen je Stück bei 429, 5xx, Timeout
RETRY_DELAY_SEC = 5    # Pause vor Wiederholung n = n * RETRY_DELAY_SEC
ERROR_BODY_MAX = 300   # Ausschnitt des Anbieter-Antworttextes in Fehlermeldungen


def split_audio(src: Path, out_dir: Path) -> list[tuple[Path, float]]:
    """Teilt src in Stücke à CHUNK_SEC (mono, 16 kHz, MP3 64 kbit/s, ohne Überlappung).

    Liefert (Pfad, Offset in Sekunden), Offset = Index * CHUNK_SEC. Ein Durchlauf über die ganze
    Datei statt -ss je Stück: bei rohem AAC sind Dauer und Sprungziele nur geschätzt.
    aresample füllt Lücken im Stream, damit die Zeiten zum Video passen.
    """
    result = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
         "-i", str(src), "-map", "0:a:0", "-af", "aresample=async=1:first_pts=0",
         "-ac", "1", "-ar", "16000", "-c:a", "libmp3lame", "-b:a", "64k",
         "-f", "segment", "-segment_time", str(CHUNK_SEC), "-reset_timestamps", "1",
         str(out_dir / "chunk_%03d.mp3")],
        capture_output=True, text=True, timeout=1800,
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg-Split fehlgeschlagen: {result.stderr.strip()[-200:]}")
    chunks = sorted(out_dir.glob("chunk_*.mp3"))
    if not chunks:
        raise RuntimeError(f"ffmpeg-Split ohne Ergebnis für {src.name}")
    return [(chunk, float(i * CHUNK_SEC)) for i, chunk in enumerate(chunks)]


def _http_error(resp: httpx.Response, api_key: str) -> str:
    """Status + gekürzter Antworttext. Key wird aus dem Text entfernt; Header werden nie aufgenommen."""
    body = resp.text or ""
    if api_key:
        body = body.replace(api_key, "***")
    return f"HTTP {resp.status_code}: {body[:ERROR_BODY_MAX]}"


def _send_chunk(stt: dict, chunk: Path, language: str, granularity: str) -> httpx.Response:
    with open(chunk, "rb") as f:
        return httpx.post(
            f"{stt['api_base']}/audio/transcriptions",
            headers={"Authorization": f"Bearer {stt['api_key']}"},
            files={"file": (chunk.name, f, "audio/mpeg")},
            data={
                "model": stt["model"],
                "language": language,
                "response_format": "verbose_json",
                "timestamp_granularities[]": granularity,
            },
            timeout=180,
        )


def _post_chunk(stt: dict, chunk: Path, language: str, label: str) -> dict:
    """Lädt ein Stück hoch. Wiederholt nur bei 429, 5xx und Timeout, höchstens MAX_RETRIES mal."""
    last_error = ""
    granularity = "word"
    for attempt in range(MAX_RETRIES + 1):
        if attempt:
            print(f"[WARN] {label}: Wiederholung {attempt}/{MAX_RETRIES} nach {last_error}", flush=True)
            time.sleep(RETRY_DELAY_SEC * attempt)
        try:
            resp = _send_chunk(stt, chunk, language, granularity)
            # Manche Modelle (z. B. Voxtral) kennen nur Segment-Zeitstempel
            if resp.status_code == 400 and "timestamp" in resp.text.lower():
                granularity = "segment"
                resp = _send_chunk(stt, chunk, language, granularity)
        except httpx.TimeoutException as e:
            last_error = f"Timeout ({type(e).__name__})"
            continue
        if resp.status_code == 429 or resp.status_code >= 500:
            last_error = _http_error(resp, stt["api_key"])
            continue
        if resp.status_code >= 400:
            raise RuntimeError(f"{label}: {_http_error(resp, stt['api_key'])}")
        return resp.json()
    raise RuntimeError(f"{label}: nach {MAX_RETRIES + 1} Versuchen fehlgeschlagen ({last_error})")


def _usage_cost(data: dict) -> float | None:
    usage = data.get("usage")
    cost = usage.get("cost") if isinstance(usage, dict) else None
    if isinstance(cost, bool) or not isinstance(cost, (int, float)):
        return None
    return float(cost)


def _chunk_segments(data: dict) -> list[dict]:
    """Segmente eines Stücks (Zeiten relativ zum Stück). Ohne Sprache → []. Text ohne Zeitstempel → Fehler."""
    has_timing = bool(_timed_items(data.get("words")) or _timed_items(data.get("segments")))
    text = str(data.get("text") or "").strip()
    if not has_timing and not text:
        return []
    return parse_transcription(data)


def transcribe(recording_id: int) -> list[dict]:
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

        stt = resolve_endpoint(cfg, "transcription")

        # Direkt aus der Aufnahme splitten: nur dort stimmen die Zeitstempel mit dem Video überein
        audio_path = Path(recording.file_path)

        print(f"[INFO] Splitting {audio_path} into {CHUNK_SEC}s chunks", flush=True)

        # Alle Stücke müssen fehlerfrei sein; erst danach wird gespeichert (keine Teilergebnisse).
        segments = []
        total_cost = 0.0
        cost_seen = False
        with tempfile.TemporaryDirectory(prefix=".stt-chunks-", dir=audio_path.parent) as tmp:
            chunks = split_audio(audio_path, Path(tmp))
            for idx, (chunk, offset) in enumerate(chunks, 1):
                label = f"Recording {recording_id} Stück {idx}/{len(chunks)}"
                print(f"[INFO] {label}: upload, offset {offset:.0f}s", flush=True)
                data = _post_chunk(stt, chunk, cfg["language"], label)

                cost = _usage_cost(data)
                if cost is not None:
                    total_cost += cost
                    cost_seen = True
                    print(f"[INFO] {label}: cost={cost}", flush=True)

                for seg in _chunk_segments(data):
                    segments.append({
                        "start": seg["start"] + offset,
                        "end": seg["end"] + offset,
                        "text": seg["text"],
                    })

        if cost_seen:
            print(f"[INFO] Recording {recording_id}: total cost={total_cost:.6f}", flush=True)
        if not segments:
            raise ValueError(f"Transkription ergab keine Segmente: keines der {len(chunks)} Stücke enthält Sprache")

        # Erneute Transkription ersetzt die alten Segmente
        session.query(Segment).filter(Segment.recording_id == recording_id).delete()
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
        cfg = resolve_endpoint(load_config(), "clipfinder")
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
                        "model": cfg["model"],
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
