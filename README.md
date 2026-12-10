# Livestream Recorder

Web-Tool für TV-Livestreams: Aufnahme → Transkription → Triggerwort-Suche → LLM-Clipfinder → MP4-Export.

![Python](https://img.shields.io/badge/Python-3.11+-blue) ![License](https://img.shields.io/badge/License-MIT-green)

## Features

- **Livestream-Aufnahme** — ffmpeg HLS → .ts (verlustfrei, kein Re-Encoding)
- **Audio-Transkription** — Cortecs/OpenAI API mit Word-Level Timestamps (Voxtral)
- **LLM-gestützte Suche** — Findet alle Treffer im Transkript, gruppieren nach Beitrag
- **Clip-Schnitt** — ffmpeg extrahiert MP4 aus der Rohaufnahme (mit Video)
- **Schedule-System** — asyncio-Loop startet Aufnahmen automatisch zur geplanten Zeit
- **Sender-Suche** — HLS-URLs aus Free-TV/IPTV GitHub-Repo laden
- **Web-Frontend** — weitzelnet-ui (Laufzeit-CSS vom Theme-Host, Templates via `make theme`)

## Quick Start

```bash
# 1. Repo klonen & installieren
git clone https://github.com/steff-sson/livestream-recorder.git
cd livestream-recorder
make install

# 2. Config eintragen (oder über Web UI)
# ~/.config/automation/config.env (oder /app/config/config.env in Docker)
# Oder von Vorlage kopieren:
cp .env.example ~/.config/automation/config.env

# 3. Server starten
make dev
```

Server läuft auf http://localhost:8500

## Config

Config-Pfad über ENV-Variable (mit Fallback):

```env
CONFIG_PATH=/app/config/config.env
```

Standard-Werte:
```env
LIVESTREAM_API_KEY=sk-...
LIVESTREAM_PROVIDER=cortecs
LIVESTREAM_API_BASE=https://api.cortecs.ai/v1
LIVESTREAM_TRANSCRIPTION_MODEL=voxtral-mini-transcribe-2602
LIVESTREAM_CLIPFINDER_MODEL=deepseek-v4-flash
LIVESTREAM_LANGUAGE=de
```

## Makefile Targets

| Target | Beschreibung |
|--------|-------------|
| `make install` | venv + Theme-Templates holen |
| `make dev` | uvicorn Dev-Server (Port 8500) |
| `make test` | pytest (Smoke: Seiten, Browser-Check gegen das Theme auf Port 5103) |
| `make theme` | weitzelnet-ui Templates holen → `theme/weitzelnet/` |
| `make docker-build` | Docker Image bauen |
| `make docker-up` | Docker Container starten |
| `make docker-down` | Docker Container stoppen |

## Deployment (Docker)

```bash
# Image kommt aus ghcr.io (CI bei Push auf main)
# Update & Start (aus ~/docker/)
docker compose pull livestream-recorder
docker compose up -d livestream-recorder

# Manueller Rebuild ohne Cache (z. B. für Security-Updates)
gh workflow run docker-build.yml
```

Container läuft in `net_cloud`. Reverse Proxy via SWAG.

> **Hinweis:** Das Dockerfile holt die Theme-Templates per `make theme` (Tarball von GitHub, kein npm). Der Workflow `docker-build.yml` baut lokal, testet das Image per Smoke-Test und pusht erst danach.

### Volume-Struktur

```
cloud/livestream-recorder/
├── config/config.env    # API-Keys (read-only)
├── data/                # SQLite DB + Aufnahmen
└── logs/                # ffmpeg Logs
```

## Tech Stack

| Komponente | Technik |
|---|---|
| Backend | FastAPI + Jinja2 |
| Theme | weitzelnet-ui (Laufzeit-CSS, Jinja2-Templates) |
| DB | SQLite (aiosqlite) |
| Aufnahme | ffmpeg (HLS → .ts) |
| Transkription | Cortecs/OpenAI API (voxtral) |
| Clipfinder | Cortecs/OpenAI API (deepseek-v4-flash) |
| Schedule | asyncio-Loop (alle 30s DB-Check) |

## Dependencies

| Package | License |
|---|---|
| fastapi | MIT |
| httpx | BSD-3-Clause |
| SQLAlchemy | MIT |
| pydantic | MIT |
| Jinja2 | BSD-3-Clause |
| uvicorn | BSD-3-Clause |
| aiosqlite | MIT |
| python-multipart | Apache-2.0 |

## License

MIT
