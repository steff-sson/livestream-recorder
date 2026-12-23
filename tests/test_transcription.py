"""Unit-Tests Transkription/Clipfinder mit gemockten HTTP-Antworten (kein Netzwerk, keine echten API-Aufrufe).

- Antwort-Parsing: Wort-Zeitstempel, nur Segmente, keine Zeitstempel.
- Config: getrennte Anbieter, Fallback auf LIVESTREAM_API_BASE/API_KEY, fehlende Werte.
- Requests: Transkription und Clipfinder gehen an den jeweils eigenen Endpunkt.
"""

import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

TEST_TMP = Path(os.path.expanduser("~/tmp/livestream-recorder-tests"))
TEST_TMP.mkdir(parents=True, exist_ok=True)
# models liest den DB-Pfad beim Import; die echte data/livestream.db bleibt unberührt.
os.environ.setdefault("LIVESTREAM_DB_PATH", str(TEST_TMP / "unit.db"))

from services import transcription  # noqa: E402
from services.boundary import _call_llm  # noqa: E402

STT_BASE = "https://stt.test/v1"
LLM_BASE = "https://llm.test/v1"
SHARED_BASE = "https://shared.test/v1"


@pytest.fixture
def config(monkeypatch):
    path = TEST_TMP / "config.env"
    monkeypatch.setattr(transcription, "CONFIG_PATH", path)

    def write(**values):
        path.write_text("".join(f"{k}={v}\n" for k, v in values.items()))

    return write


@pytest.fixture
def http(monkeypatch):
    """Antworten: erst die Warteschlange queue [(status, body)], danach body mit 200."""
    state = SimpleNamespace(calls=[], body={}, queue=[])

    def fake_post(url, **kwargs):
        state.calls.append({"url": url, **kwargs})
        status, body = state.queue.pop(0) if state.queue else (200, state.body)
        if isinstance(body, dict):
            return httpx.Response(status, json=body, request=httpx.Request("POST", url))
        return httpx.Response(status, text=body, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    return state


class FakeSession:
    def __init__(self, recording):
        self.recording = recording

    def get(self, model, pk):
        return self.recording

    def query(self, model):
        return self

    def filter(self, *args):
        return self

    def delete(self):
        self.recording.saved.clear()

    def add(self, obj):
        self.recording.saved.append(obj)

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


def _make_tone(path: Path, seconds: float) -> Path:
    """Synthetischer Ton per echtem ffmpeg (lavfi sine)."""
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
         "-c:a", "libmp3lame", "-b:a", "128k", str(path)],
        check=True,
    )
    return path


@pytest.fixture
def recording(monkeypatch):
    audio = _make_tone(TEST_TMP / "audio.mp3", 5)
    rec = SimpleNamespace(file_path=str(audio), status="scheduled", error_message=None, saved=[])
    monkeypatch.setattr(transcription, "_get_session", lambda: FakeSession(rec))
    yield rec
    audio.unlink(missing_ok=True)


@pytest.fixture
def stt_config(config):
    config(
        LIVESTREAM_TRANSCRIPTION_API_BASE=STT_BASE,
        LIVESTREAM_TRANSCRIPTION_API_KEY="stt-key",
        LIVESTREAM_TRANSCRIPTION_MODEL="stt-model",
        LIVESTREAM_CLIPFINDER_API_BASE=LLM_BASE,
        LIVESTREAM_CLIPFINDER_API_KEY="llm-key",
        LIVESTREAM_CLIPFINDER_MODEL="llm-model",
    )


@pytest.fixture
def small_chunks(monkeypatch):
    """2-Sekunden-Stücke + RETRY_DELAY 0: 5-s-Ton ergibt 3 Stücke (Offsets 0, 2, 4)."""
    monkeypatch.setattr(transcription, "CHUNK_SEC", 2)
    monkeypatch.setattr(transcription, "RETRY_DELAY_SEC", 0)


def _words(n: int, step: float = 0.5) -> list[dict]:
    return [{"word": f"w{i}", "start": i * step, "end": i * step + 0.4} for i in range(n)]


# --- Antwort-Parsing -------------------------------------------------------

def test_words_are_grouped_into_blocks_of_ten():
    segments = transcription.parse_transcription({"text": "...", "words": _words(25)})

    assert [len(s["text"].split()) for s in segments] == [10, 10, 5]
    assert segments[0]["start"] == 0.0
    assert segments[0]["end"] == pytest.approx(9 * 0.5 + 0.4)
    assert segments[1]["start"] == pytest.approx(5.0)
    assert segments[2]["text"] == "w20 w21 w22 w23 w24"


def test_words_take_precedence_over_segments():
    data = {
        "words": [{"word": "Hallo", "start": 1.0, "end": 1.3}],
        "segments": [{"text": "Hallo Welt", "start": 1.0, "end": 20.0}],
    }
    segments = transcription.parse_transcription(data)

    assert segments == [{"start": 1.0, "end": 1.3, "text": "Hallo"}]


def test_segments_only_are_used_with_their_timestamps():
    data = {
        "text": "Erster Satz. Zweiter Satz.",
        "segments": [
            {"text": " Erster Satz. ", "start": 3.0, "end": 15.5},
            {"text": "Zweiter Satz.", "start": 15.5, "end": 28.0},
        ],
    }
    segments = transcription.parse_transcription(data)

    assert segments == [
        {"start": 3.0, "end": 15.5, "text": "Erster Satz."},
        {"start": 15.5, "end": 28.0, "text": "Zweiter Satz."},
    ]


def test_short_segments_are_grouped_like_words():
    data = {"segments": [{"text": f"s{i}", "start": float(i), "end": i + 0.5} for i in range(12)]}
    segments = transcription.parse_transcription(data)

    assert len(segments) == 2
    assert segments[0]["start"] == 0.0 and segments[0]["end"] == pytest.approx(9.5)
    assert segments[1]["start"] == 10.0


@pytest.mark.parametrize("data", [
    {"text": "Hallo Welt"},
    {"text": "Hallo Welt", "words": [], "segments": []},
    {"segments": [{"text": "ohne Zeit"}]},
    {"words": [{"word": "x", "start": None, "end": None}]},
])
def test_no_timestamps_raises_instead_of_guessing(data):
    with pytest.raises(ValueError, match="keine Zeitstempel"):
        transcription.parse_transcription(data)


def test_transcribe_without_timestamps_marks_recording_as_error(config, http, recording):
    config(
        LIVESTREAM_TRANSCRIPTION_API_BASE=STT_BASE,
        LIVESTREAM_TRANSCRIPTION_API_KEY="stt-key",
        LIVESTREAM_TRANSCRIPTION_MODEL="stt-model",
        LIVESTREAM_CLIPFINDER_API_BASE=LLM_BASE,
        LIVESTREAM_CLIPFINDER_API_KEY="llm-key",
        LIVESTREAM_CLIPFINDER_MODEL="llm-model",
    )
    http.body = {"text": "Nur Text, keine Zeiten"}

    result = transcription.transcribe(1)

    assert result == []
    assert recording.status == "error"
    assert "keine Zeitstempel" in recording.error_message


# --- Config und Requests ---------------------------------------------------

def test_transcription_request_uses_transcription_provider(config, http, recording):
    config(
        LIVESTREAM_TRANSCRIPTION_API_BASE=STT_BASE + "/",
        LIVESTREAM_TRANSCRIPTION_API_KEY="stt-key",
        LIVESTREAM_TRANSCRIPTION_MODEL="stt-model",
        LIVESTREAM_CLIPFINDER_API_BASE=LLM_BASE,
        LIVESTREAM_CLIPFINDER_API_KEY="llm-key",
        LIVESTREAM_CLIPFINDER_MODEL="llm-model",
        LIVESTREAM_LANGUAGE="de",
    )
    http.body = {"words": _words(3)}

    segments = transcription.transcribe(1)

    assert len(segments) == 1
    call = http.calls[0]
    assert call["url"] == STT_BASE + "/audio/transcriptions"
    assert call["headers"] == {"Authorization": "Bearer stt-key"}
    assert call["data"]["model"] == "stt-model"
    assert call["data"]["language"] == "de"
    assert call["data"]["timestamp_granularities[]"] == "word"
    assert recording.status == "transcribed"


def test_clipfinder_request_uses_clipfinder_provider(config, http):
    config(
        LIVESTREAM_TRANSCRIPTION_API_BASE=STT_BASE,
        LIVESTREAM_TRANSCRIPTION_API_KEY="stt-key",
        LIVESTREAM_TRANSCRIPTION_MODEL="stt-model",
        LIVESTREAM_CLIPFINDER_API_BASE=LLM_BASE,
        LIVESTREAM_CLIPFINDER_API_KEY="llm-key",
        LIVESTREAM_CLIPFINDER_MODEL="llm-model",
    )
    http.body = {"choices": [{"message": {"content": '{"start": "00:00:01", "end": "00:00:09", "reason": "ok"}'}}]}

    result = _call_llm("[00:00:01] Text", "Tarifrunde", [], [])

    assert result.start == "00:00:01"
    call = http.calls[0]
    assert call["url"] == LLM_BASE + "/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer llm-key"
    assert call["json"]["model"] == "llm-model"


def test_fallback_to_shared_base_and_key(config, http, recording):
    config(
        LIVESTREAM_API_BASE=SHARED_BASE,
        LIVESTREAM_API_KEY="shared-key",
        LIVESTREAM_TRANSCRIPTION_MODEL="stt-model",
        LIVESTREAM_CLIPFINDER_MODEL="llm-model",
    )
    http.body = {"words": _words(2)}
    transcription.transcribe(1)
    http.body = {"choices": [{"message": {"content": '{"start": "00:00:01", "end": "00:00:09", "reason": "ok"}'}}]}
    _call_llm("x", "Tarifrunde", [], [])

    stt_call, llm_call = http.calls
    assert stt_call["url"] == SHARED_BASE + "/audio/transcriptions"
    assert stt_call["headers"]["Authorization"] == "Bearer shared-key"
    assert llm_call["url"] == SHARED_BASE + "/chat/completions"
    assert llm_call["headers"]["Authorization"] == "Bearer shared-key"


def test_specific_values_override_fallback_per_field(config):
    config(
        LIVESTREAM_API_BASE=SHARED_BASE,
        LIVESTREAM_API_KEY="shared-key",
        LIVESTREAM_TRANSCRIPTION_API_BASE=STT_BASE,
        LIVESTREAM_TRANSCRIPTION_MODEL="stt-model",
        LIVESTREAM_CLIPFINDER_API_KEY="llm-key",
        LIVESTREAM_CLIPFINDER_MODEL="llm-model",
    )
    stt = transcription.resolve_endpoint(transcription.load_config(), "transcription")
    llm = transcription.resolve_endpoint(transcription.load_config(), "clipfinder")

    assert stt == {"api_base": STT_BASE, "api_key": "shared-key", "model": "stt-model"}
    assert llm == {"api_base": SHARED_BASE, "api_key": "llm-key", "model": "llm-model"}


def test_legacy_single_key_without_base_is_an_error(config):
    config(
        LIVESTREAM_API_KEY="shared-key",
        LIVESTREAM_TRANSCRIPTION_MODEL="stt-model",
        LIVESTREAM_CLIPFINDER_MODEL="llm-model",
    )
    with pytest.raises(ValueError, match="LIVESTREAM_TRANSCRIPTION_API_BASE"):
        transcription.resolve_endpoint(transcription.load_config(), "transcription")


def test_missing_model_names_the_key(config):
    config(
        LIVESTREAM_API_BASE=SHARED_BASE,
        LIVESTREAM_API_KEY="shared-key",
        LIVESTREAM_TRANSCRIPTION_MODEL="stt-model",
    )
    with pytest.raises(ValueError, match="LIVESTREAM_CLIPFINDER_MODEL"):
        transcription.resolve_endpoint(transcription.load_config(), "clipfinder")


def test_no_cortecs_defaults_anymore(config):
    config()
    cfg = transcription.load_config()

    assert all(v == "" for k, v in cfg.items() if k != "language")
    assert cfg["language"] == "de"
    assert "cortecs" not in str(cfg).lower()


# --- Chunking, Offsets, Retry, Fehler ----------------------------------------

def _ok(words_at: list[float], text: str = "x") -> dict:
    """Antwort eines Stücks: je ein Wort pro Startzeit (relativ zum Stück)."""
    return {
        "text": text,
        "words": [{"word": f"w{i}", "start": s, "end": s + 0.4} for i, s in enumerate(words_at)],
        "usage": {"cost": 0.001},
    }


def test_offsets_applied_across_three_chunks(stt_config, http, recording, small_chunks, capsys):
    http.queue = [(200, _ok([0.0, 0.5])), (200, _ok([0.1])), (200, _ok([0.2, 0.9]))]

    segments = transcription.transcribe(1)

    assert [c["url"] for c in http.calls] == [STT_BASE + "/audio/transcriptions"] * 3
    assert [c["files"]["file"][0] for c in http.calls] == ["chunk_000.mp3", "chunk_001.mp3", "chunk_002.mp3"]
    assert all(c["files"]["file"][2] == "audio/mpeg" for c in http.calls)
    # Offsets 0, 2, 4 werden auf alle Zeitstempel addiert
    assert [s["text"] for s in segments] == ["w0 w1", "w0", "w0 w1"]
    assert [s["start"] for s in segments] == pytest.approx([0.0, 2.1, 4.2])
    assert [s["end"] for s in segments] == pytest.approx([0.9, 2.5, 5.3])
    assert recording.status == "transcribed"
    assert [s.start_sec for s in recording.saved] == pytest.approx([0.0, 2.1, 4.2])
    out = capsys.readouterr().out
    assert "cost=0.001" in out and "total cost=0.003000" in out


def test_offsets_with_default_chunk_length(stt_config, http, recording, monkeypatch):
    """Echte ffmpeg-Stückung mit Default-CHUNK_SEC (300 s): 650-s-Ton → 3 Stücke, Offsets 0/300/600."""
    long_audio = _make_tone(TEST_TMP / "long.mp3", 650)
    recording.file_path = str(long_audio)
    http.queue = [(200, _ok([1.0])), (200, _ok([2.0])), (200, _ok([3.0]))]

    segments = transcription.transcribe(1)
    long_audio.unlink()

    assert [s["start"] for s in segments] == [1.0, 302.0, 603.0]


def test_grouping_does_not_cross_chunk_boundaries(stt_config, http, recording, small_chunks):
    first = [{"word": f"a{i}", "start": i * 0.1, "end": i * 0.1 + 0.05} for i in range(12)]
    http.queue = [(200, {"words": first}), (200, {"words": [{"word": "b", "start": 0.0, "end": 0.1}]}), (200, {"text": ""})]

    segments = transcription.transcribe(1)

    # 12 Wörter im ersten Stück → Blöcke 10 + 2; das letzte Wort des Stücks bleibt eigenes Segment
    assert [s["text"].split()[0] for s in segments] == ["a0", "a10", "b"]
    assert segments[1]["text"] == "a10 a11"
    assert segments[2]["start"] == 2.0


def test_empty_chunk_is_skipped(stt_config, http, recording, small_chunks):
    http.queue = [(200, _ok([0.0])), (200, {"text": "", "segments": []}), (200, _ok([0.5]))]

    segments = transcription.transcribe(1)

    assert len(http.calls) == 3
    assert [s["start"] for s in segments] == [0.0, 4.5]
    assert recording.status == "transcribed"


def test_text_without_timestamps_is_an_error(stt_config, http, recording, small_chunks):
    http.queue = [(200, _ok([0.0])), (200, {"text": "Text ohne Zeiten"}), (200, _ok([0.5]))]

    result = transcription.transcribe(1)

    assert result == []
    assert recording.status == "error"
    assert "keine Zeitstempel" in recording.error_message
    assert recording.saved == []


def test_all_chunks_empty_is_a_clear_error(stt_config, http, recording, small_chunks):
    http.body = {"text": "", "segments": []}

    transcription.transcribe(1)

    assert recording.status == "error"
    assert "keines der 3 Stücke enthält Sprache" in recording.error_message
    assert recording.saved == []


@pytest.mark.parametrize("status", [429, 503])
def test_retry_on_429_and_5xx_then_success(status, stt_config, http, recording, small_chunks):
    http.queue = [(status, "busy"), (200, _ok([0.0])), (200, _ok([0.0])), (200, _ok([0.0]))]

    segments = transcription.transcribe(1)

    assert len(http.calls) == 4  # 1 Stück × 1 Fehlversuch, plus 3 Stücke
    assert len(segments) == 3
    assert recording.status == "transcribed"


def test_retry_on_timeout(stt_config, monkeypatch, recording, small_chunks):
    calls = []

    def flaky_post(url, **kwargs):
        calls.append(url)
        if len(calls) == 1:
            raise httpx.ReadTimeout("slow", request=httpx.Request("POST", url))
        return httpx.Response(200, json=_ok([0.0]), request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", flaky_post)
    transcription.transcribe(1)

    assert len(calls) == 4
    assert recording.status == "transcribed"


def test_final_failure_saves_nothing_and_cleans_up(stt_config, http, recording, small_chunks):
    # Stück 2 scheitert nach 3 Versuchen (1 + 2 Wiederholungen); Stück 1 war erfolgreich
    http.queue = [(200, _ok([0.0])), (429, "rate limited"), (429, "rate limited"), (429, "rate limited")]

    result = transcription.transcribe(1)

    assert result == []
    assert len(http.calls) == 4
    assert recording.status == "error"
    assert "nach 3 Versuchen" in recording.error_message
    assert recording.saved == []
    assert not list(TEST_TMP.glob(".stt-chunks-*"))


def test_http_error_message_is_truncated_and_has_no_key(stt_config, http, recording, small_chunks):
    body = "Forbidden for key stt-key " + "x" * 2000
    http.queue = [(401, body)]

    transcription.transcribe(1)

    assert recording.status == "error"
    assert recording.error_message.startswith("Recording 1 Stück 1/3: HTTP 401: ")
    assert len(recording.error_message) < 400
    assert "stt-key" not in recording.error_message
    assert "***" in recording.error_message
    assert len(http.calls) == 1  # 4xx wird nicht wiederholt


def test_temp_chunks_are_removed_after_success(stt_config, http, recording, small_chunks):
    http.body = _ok([0.0])
    transcription.transcribe(1)

    assert not list(TEST_TMP.glob(".stt-chunks-*"))


def test_split_audio_real_ffmpeg_produces_mono_16k_mp3(small_chunks):
    out = TEST_TMP / "split-out"
    out.mkdir(exist_ok=True)
    src = _make_tone(TEST_TMP / "split-src.mp3", 5)

    chunks = transcription.split_audio(src, out)

    assert [o for _, o in chunks] == [0.0, 2.0, 4.0]
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
         "stream=codec_name,sample_rate,channels", "-of", "csv=p=0", str(chunks[0][0])],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    assert probe == "mp3,16000,1"
    for path, _ in chunks:
        path.unlink()
    out.rmdir()


def test_split_raw_aac_keeps_full_length(small_chunks):
    """Rohes AAC (ADTS) hat nur eine geschätzte Dauer: es darf trotzdem nichts verloren gehen."""
    out = TEST_TMP / "split-aac"
    out.mkdir(exist_ok=True)
    src = TEST_TMP / "split-src.aac"
    # erst Rauschen, dann Stille: variable Bitrate macht die Dauerschätzung falsch
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "anoisesrc=d=4:a=0.5",
         "-f", "lavfi", "-i", "anullsrc=d=5", "-filter_complex", "[0][1]concat=n=2:v=0:a=1",
         "-t", "9", "-c:a", "aac", str(src)], check=True,
    )
    chunks = transcription.split_audio(src, out)

    assert [o for _, o in chunks] == [0.0, 2.0, 4.0, 6.0, 8.0]
    for path, _ in chunks:
        path.unlink()
    out.rmdir()
    src.unlink()


def test_falls_back_to_segment_timestamps(stt_config, http, recording, small_chunks):
    """Modelle ohne Wort-Zeitstempel (z. B. Voxtral bei OpenRouter): gleiches Stück mit 'segment' erneut."""
    refuse = (400, {"error": {"message": 'does not support word-level timestamps. Use "segment"'}})
    sentence = (200, {"text": "Ein ganzer Satz.", "segments": [{"text": "Ein ganzer Satz.", "start": 0.2, "end": 1.4}]})
    http.queue = [refuse, sentence] * 3

    segments = transcription.transcribe(1)

    assert [c["data"]["timestamp_granularities[]"] for c in http.calls] == ["word", "segment"] * 3
    assert [s["start"] for s in segments] == [0.2, 2.2, 4.2]


def test_short_sentences_are_not_grouped():
    data = {"segments": [{"text": f"Satz Nummer {i}.", "start": i * 3.0, "end": i * 3.0 + 2} for i in range(12)]}

    assert len(transcription.parse_transcription(data)) == 12


def test_retranscribe_replaces_segments(stt_config, http, recording, small_chunks):
    http.queue = [(200, _ok([0.0]))] * 6
    transcription.transcribe(1)
    transcription.transcribe(1)

    assert len(recording.saved) == 3
