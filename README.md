# Livestream Recorder

Web-Tool für TV-Livestreams: Aufnahme → Transkription → Triggerwort-Suche → LLM-Clipfinder → MP4-Export.

![Python](https://img.shields.io/badge/Python-3.11+-blue) ![License](https://img.shields.io/badge/License-MIT-green)

## Features

- **Livestream-Aufnahme** — ffmpeg HLS → .ts (verlustfrei, kein Re-Encoding)
- **Audio-Transkription** — Cortecs/OpenAI API mit Word-Level Timestamps (Voxtral)
- **Subtitle-Gruppierung** — Word-Level → Untertitel-Segmente (10 Wörter/Segment)
- **LLM-gestützte Suche** — Findet alle Treffer im Transkript, gruppieren nach Beitrag
- **Clip-Schnitt** — ffmpeg extrahiert MP4 aus der Rohaufnahme (mit Video)
- **Schedule-System** — asyncio-Loop startet Aufnahmen automatisch zur geplanten Zeit
- **Sender-Suche** — HLS-URLs aus Free-TV/IPTV GitHub-Repo laden
- **Web-Frontend** — Dashboard, Recording-Detail, Config-Seite

## Quick Start

```bash
# 1. Repo klonen & installieren
git clone https://github.com/steff-sson/livestream-recorder.git
cd livestestream-recorder
make install

# 2. Config eintragen (oder über Web UI)
# ~/.config/automation/config.env:
# LIVESTREAM_API_KEY=sk-...
# LIVESTREAM_PROVIDER=cortecs
# LIVESTREAM_API_BASE=https://api.cortecs.ai/v1
# LIVESTREAM_TRANSCRIPTION_MODEL=voxtral-mini-transcribe-2602
# LIVESTREAM_CLIPFINDER_MODEL=deepseek-v4-flash
# LIVESTREAM_LANGUAGE=de

# 3. Server starten
make dev
```

Server läuft auf http://localhost:8500

## Usage

### Recording anlegen

1. **Sender eingeben** (z.B. "Das Erste") → URL wird automatisch geladen
2. **Datum + Uhrzeit** wählen
3. **Dauer** eingeben (Standard: 210 Min)
4. **Triggerwörter** eingeben (kommasepariert)
5. Aufnahme wird automatisch zur geplanten Zeit gestartet

### Recording finden

1. **Triggerwort suchen** (z.B. "Maike Finnern")
2. LLM durchsucht Transkript und findet alle Stellen
3. Treffer werden gruppiert (ein Clip pro Beitrag)
4. **Clip-Vorschlag** mit Start/Ende + 5s Puffer
5. User kann Start/Ende anpassen
6. **"Clip schneiden"** → MP4 wird ausgeschnitten

### Config

Config wird in `~/.config/automation/config.env` gespeichert:

```env
LIVESTREAM_API_KEY=sk-...
LIVESTREAM_PROVIDER=cortecs
LIVESTREAM_API_BASE=https://api.cortecs.ai/v1
LIVESTREAM_TRANSCRIPTION_MODEL=voxtral-mini-transcribe-2602
LIVESTREAM_CLIPFINDER_MODEL=deepseek-v4-flash
LIVESTREAM_LANGUAGE=de
```

Provider-Wechsel: `cortecs` oder `openai` wählen, API-URL wird automatisch gesetzt.

## API Routes

| Methode | Pfad | Zweck |
|---|---|---|
| GET | `/` | Dashboard |
| GET | `/api/find-station?name=...` | Sender-URL suchen |
| POST | `/recordings` | Neue Aufnahme anlegen |
| GET | `/recordings/{id}` | Recording-Detail |
| POST | `/recordings/{id}/start` | Aufnahme sofort starten |
| POST | `/recordings/{id}/search` | Triggerwort suchen |
| POST | `/recordings/{id}/retranscribe` | Transkription erneut ausführen |
| POST | `/recordings/{id}/delete` | Recording löschen |
| POST | `/clips/{id}/update` | Clip-Zeiten anpassen + schneiden |
| POST | `/clips/{id}/delete` | Clip löschen |
| GET | `/clips/{id}/download` | MP4-Clip laden |
| GET | `/recordings/{id}/download` | Rohaufnahme laden |
| GET | `/config` | Config-Seite |
| POST | `/config` | Config speichern |

## Architecture

```
User → Web UI (FastAPI + Jinja2)
         ↓
    recording.py → ffmpeg HLS → .ts
         ↓
    transcription.py → Cortecs API (voxtral) → Word-Level Timestamps
         ↓
    boundary.py → LLM (deepseek-v4-flash) → Start/Ende
         ↓
    clip.py → ffmpeg → MP4-Clip
```

### Tech Stack

| Komponente | Technik |
|---|---|
| Backend | FastAPI + Jinja2 |
| DB | SQLite (aiosqlite) |
| Aufnahme | ffmpeg (HLS → .ts) |
| Transkription | Cortecs/OpenAI API (voxtral-mini-transcribe-2602) |
| Clipfinder | Cortecs/OpenAI API (deepseek-v4-flash) |
| Schedule | asyncio-Loop (alle 30s DB-Check) |
| Sender-URLs | Free-TV/IPTV GitHub-Repo |

### Key Design Decisions

- **Word-Level Timestamps** via Voxtral (nicht whisper) — präzise Zeitstempel pro Wort
- **Subtitle-Gruppierung** — 10 Wörter pro Segment für bessere Lesbarkeit
- **LLM-Suche mit Gruppierung** — Findet alle Treffer, gruppieren nach Beitrag (< 5 Min)
- **5s Puffer** bei allen Clip-Vorschlägen
- **Audio-Komprimierung** — 64 kbit/s MP3 für Cortecs-Upload (unter 100 MB Limit)

## Deployment

### systemd User-Service

```ini
[Unit]
Description=Livestream Recorder
After=network.target

[Service]
Type=simple
WorkingDirectory=%h/github/livestream-recorder
ExecStart=%h/github/livestream-recorder/.venv/bin/uvicorn app:app --host 0.0.0.0 --port 8500
Restart=always

[Install]
WantedBy=default.target
```

### SWAG Reverse Proxy

```nginx
server {
    listen 443 ssl;
    server_name record.weitzel.app;
    include /config/nginx/ssl.conf;
    include /config/nginx/robots-block.conf;
    if ($lan-ip = yes) { set $geo-whitelist yes; }
    if ($geo-whitelist = no) { return 404; }
    include /config/nginx/authelia-server.conf;
    location / {
        include /config/nginx/authelia-location.conf;
        include /config/nginx/proxy.conf;
        include /config/nginx/resolver.conf;
        set $upstream_app 172.18.0.1;
        set $upstream_port 8500;
        set $upstream_proto http;
        proxy_pass $upstream_proto://$upstream_app:$upstream_port;
    }
}
```

## Dependencies

| Package | License |
|---|---|
| fastapi | MIT |
| httpx | BSD-3-Clause |
| SQLAlchemy | MIT |
| pydantic | MIT |
| Jinja2 | BSD-3-Clause |
| uvicorn | BSD-3-Clause |
| starlette | BSD-3-Clause |
| aiosqlite | MIT |
| python-multipart | Apache-2.0 |

## License

MIT
