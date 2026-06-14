# Livestream Recorder

Web-Tool für TV-Livestreams: Aufnahme → Transkription → Triggerwort-Suche → LLM-Clipfinder → MP4-Export.

## Quick Start

```bash
# 1. Repo klonen & installieren
git clone https://github.com/stef/livestream-recorder.git
cd livestream-recorder
make install

# 2. Config eintragen (oder über Web UI)
# ~/.config/automation/config.env:
# LIVESTREAM_API_KEY=sk-...
# LIVESTREAM_PROVIDER=cortecs
# LIVESTREAM_API_BASE=https://api.cortecs.ai/v1
# LIVESTREAM_TRANSCRIPTION_MODEL=whisper-large-v3-turbo
# LIVESTREAM_CLIPFINDER_MODEL=deepseek-v4-flash
# LIVESTREAM_LANGUAGE=de

# 3. Server starten
make dev
```

Server läuft auf http://localhost:8500

## Features

- **Livestream-Aufnahme**: ffmpeg HLS → .ts (verlustfrei, kein Re-Encoding)
- **Transkription**: Cortecs/OpenAI Whisper API (upload mit 1800s Timeout)
- **Triggerwort-Suche**: Durchsucht Transkript nach beliebigen Begriffen
- **LLM-Clipfinder**: deepseek-v4-flash erkennt Anfang/Ende des Beitrags
- **Clip-Schnitt**: ffmpeg extrahiert MP4 aus der Rohaufnahme
- **Web UI**: Dashboard, Recording-Detail, Config-Seite

## Stack

- **Backend**: FastAPI + Jinja2
- **DB**: SQLite (aiosqlite)
- **Aufnahme**: ffmpeg
- **Transkription**: Cortecs/OpenAI API (whisper-large-v3-turbo)
- **Clipfinder**: Cortecs/OpenAI API (deepseek-v4-flash)

## Config

Config wird in `~/.config/automation/config.env` gespeichert:

```env
LIVESTREAM_API_KEY=sk-...
LIVESTREAM_PROVIDER=cortecs
LIVESTREAM_API_BASE=https://api.cortecs.ai/v1
LIVESTREAM_TRANSCRIPTION_MODEL=whisper-large-v3-turbo
LIVESTREAM_CLIPFINDER_MODEL=deepseek-v4-flash
LIVESTREAM_LANGUAGE=de
```

Provider-Wechsel: `cortecs` oder `openai` wählen, API-URL wird automatisch gesetzt.

## API Routes

| Methode | Pfad | Zweck |
|---|---|---|
| GET | `/` | Dashboard |
| POST | `/recordings` | Neue Aufnahme anlegen |
| GET | `/recordings/{id}` | Recording-Detail |
| POST | `/recordings/{id}/start` | Aufnahme sofort starten |
| POST | `/recordings/{id}/search` | Triggerwort suchen |
| POST | `/clips/{id}/update` | Clip-Zeiten anpassen + schneiden |
| GET | `/clips/{id}/download` | MP4-Clip laden |
| GET | `/recordings/{id}/download` | Rohaufnahme laden |
| GET | `/config` | Config-Seite |
| POST | `/config` | Config speichern |

## Deployment (systemd)

```ini
[Unit]
Description=Livestream Recorder
After=network.target

[Service]
Type=simple
User=stef
WorkingDirectory=/home/stef/github/livestream-recorder
ExecStart=/home/stef/github/livestream-recorder/.venv/bin/uvicorn app:app --host 0.0.0.0 --port 8500
Restart=always

[Install]
WantedBy=multi-user.target
```

## License

MIT
