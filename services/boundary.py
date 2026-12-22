import json
import re
import sys

import httpx
from pydantic import BaseModel

from services.transcription import load_config, resolve_endpoint


class ClipBoundary(BaseModel):
    start: str
    end: str
    reason: str


def format_timestamp(seconds: float) -> str:
    total = int(seconds)
    h = total // 3600
    m = (total % 3600) // 60
    s = total % 60
    return f"{h:02d}:{m:02d}:{s:02d}"


def parse_timestamp(ts: str) -> float:
    parts = ts.split(":")
    if len(parts) != 3:
        raise ValueError(f"Invalid timestamp format: {ts}")
    h, m, s = int(parts[0]), int(parts[1]), int(parts[2])
    return h * 3600.0 + m * 60.0 + s


def find_clip_boundary(
    segments: list[dict],
    trigger_word: str,
    context_range: int = 30,
) -> ClipBoundary:
    trigger_lower = trigger_word.lower()
    match_idx = None
    for i, seg in enumerate(segments):
        if trigger_lower in seg.get("text", "").lower():
            match_idx = i
            break

    if match_idx is None:
        print(f"[ERROR] Trigger word '{trigger_word}' not found in segments", flush=True)
        return ClipBoundary(
            start=format_timestamp(segments[0]["start_sec"]),
            end=format_timestamp(segments[-1]["end_sec"]),
            reason=f"Triggerwort '{trigger_word}' nicht gefunden – Gesamtsegment verwendet",
        )

    time_range = max(context_range, 300)
    start_idx = match_idx
    while (
        start_idx > 0
        and segments[match_idx]["start_sec"] - segments[start_idx - 1]["start_sec"] < time_range
    ):
        start_idx -= 1

    end_idx = match_idx
    while (
        end_idx < len(segments) - 1
        and segments[end_idx + 1]["start_sec"] - segments[match_idx]["start_sec"] < time_range
    ):
        end_idx += 1

    context_segs = segments[start_idx : end_idx + 1]
    formatted = []
    for seg in context_segs:
        ts = format_timestamp(seg["start_sec"])
        formatted.append(f"[{ts}] {seg['text']}")
    transcript_text = "\n".join(formatted)

    return _call_llm(transcript_text, trigger_word, segments, context_segs)


def _call_llm(
    transcript_text: str,
    trigger_word: str,
    all_segments: list[dict],
    context_segs: list[dict],
    retry: bool = False,
) -> ClipBoundary:
    cfg = resolve_endpoint(load_config(), "clipfinder")

    if retry:
        prompt = (
            f'Du bekommst einen Transkript-Ausschnitt aus einer deutschen TV-Sendung.\n'
            f'Das Triggerwort "{trigger_word}" wurde gefunden.\n\n'
            f"Transkript:\n{transcript_text}\n\n"
            f"Finde den exakten Anfang und das Ende des redaktionellen Beitrags.\n"
            f"Der Anfang sollte bei der Anmoderation oder dem ersten Satz des Beitrags liegen.\n"
            f"Das Ende sollte bei der Verabschiedung oder dem Themenwechsel liegen.\n\n"
            f"Antwort muss valides JSON sein. Genau diese Form:\n"
            f'{{"start": "HH:MM:SS", "end": "HH:MM:SS", "reason": "Kurze Begründung"}}\n\n'
            f"WICHTIG: Nur das JSON-Objekt ausgeben, kein Text davor oder danach."
        )
    else:
        prompt = (
            f'Du bekommst einen Transkript-Ausschnitt aus einer deutschen TV-Sendung.\n'
            f'Das Triggerwort "{trigger_word}" wurde gefunden.\n\n'
            f"Transkript:\n{transcript_text}\n\n"
            f"Finde den exakten Anfang und das Ende des redaktionellen Beitrags.\n"
            f"Der Anfang sollte bei der Anmoderation oder dem ersten Satz des Beitrags liegen.\n"
            f"Das Ende sollte bei der Verabschiedung oder dem Themenwechsel liegen.\n\n"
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
            raise ValueError(f"No JSON object found in response: {raw[:200]}")

        parsed = ClipBoundary.model_validate_json(json_match.group())
        return parsed

    except Exception as e:
        if not retry:
            print(f"[WARN] LLM response invalid, retrying: {e}", flush=True)
            return _call_llm(transcript_text, trigger_word, all_segments, context_segs, retry=True)

        print(f"[ERROR] LLM boundary detection failed: {e}", flush=True)
        ctx = context_segs[0]
        last = context_segs[-1]
        return ClipBoundary(
            start=format_timestamp(ctx["start_sec"]),
            end=format_timestamp(last["end_sec"]),
            reason=f"LLM-Fehler – Fallback auf Kontext-Segment: {e}",
        )
