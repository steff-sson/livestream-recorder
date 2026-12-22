# Livestream Recorder

Web-Tool für TV-Livestreams: Aufnahme → Transkription → Triggerwort-Suche → LLM-Clipfinder → MP4-Export.

![Python](https://img.shields.io/badge/Python-3.11+-blue) ![License](https://img.shields.io/badge/License-MIT-green)

## Features

- **Livestream-Aufnahme** — ffmpeg HLS → .ts (verlustfrei, kein Re-Encoding)
- **Audio-Transkription** — OpenAI-kompatible API (`/audio/transcriptions`), Wort- oder Segment-Zeitstempel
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
# ~/.config/automation/config.env (in Docker: /app/data/config.env)
# Oder von Vorlage kopieren:
cp .env.example ~/.config/automation/config.env

# 3. Server starten
make dev
```

Server läuft auf http://localhost:8500

## Config

Alle Werte lassen sich in der Weboberfläche unter `/config` eintragen. Im Docker-Image liegt die Datei unter `/app/data/config.env`, also im Daten-Volume. Ein anderer Ort geht über `CONFIG_PATH`; die Datei muss für UID 1000 beschreibbar sein, sonst funktioniert nur das Lesen.

Beliebige OpenAI-kompatible Endpunkte. Transkription und Clipfinder sind getrennt konfigurierbar; jeweils eigene Basis-URL und eigener Key, sonst greift der gemeinsame Fallback:

```env
# Fallback (für beide Dienste)
LIVESTREAM_API_BASE=https://api.example.com/v1
LIVESTREAM_API_KEY=sk-...

# Transkription: eigene Werte, sonst Fallback. Modell hat keinen Default.
LIVESTREAM_TRANSCRIPTION_API_BASE=
LIVESTREAM_TRANSCRIPTION_API_KEY=
LIVESTREAM_TRANSCRIPTION_MODEL=

# Clipfinder: eigene Werte, sonst Fallback. Modell hat keinen Default.
LIVESTREAM_CLIPFINDER_API_BASE=
LIVESTREAM_CLIPFINDER_API_KEY=
LIVESTREAM_CLIPFINDER_MODEL=

LIVESTREAM_LANGUAGE=de
```

Fehlt ein Pflichtwert, bricht der Dienst mit einer Fehlermeldung ab, die die fehlenden Keys nennt (bei Aufnahmen landet sie im Status des Recordings). `LIVESTREAM_API_KEY` allein bleibt als Fallback gültig.

Die Transkription erwartet verbose_json mit Wort-Zeitstempeln (`timestamp_granularities[]=word`). Kann das Modell nur Segment-Zeitstempel, wird automatisch `segment` angefragt. Lange Aufnahmen gehen in 5-Minuten-Stücken an den Anbieter. Liefert der Anbieter Wörter, werden sie zu Blöcken à 10 Wörtern gruppiert; sonst werden Segment-Zeitstempel übernommen. Ohne beides schlägt die Transkription fehl, statt Zeiten zu schätzen.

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

> **Zugriffsschutz:** Die App hat keinen eigenen Login, und die Config-Seite zeigt die API-Keys an. Nur hinter einem Proxy mit Anmeldung (z. B. Authelia) betreiben.

### Volume-Struktur

```
cloud/livestream-recorder/
└── data/                # config.env (API-Keys), SQLite DB, Aufnahmen, Logs
```

## Tech Stack

| Komponente | Technik |
|---|---|
| Backend | FastAPI + Jinja2 |
| Theme | weitzelnet-ui (Laufzeit-CSS, Jinja2-Templates) |
| DB | SQLite (aiosqlite) |
| Aufnahme | ffmpeg (HLS → .ts) |
| Transkription | OpenAI-kompatible API (`/audio/transcriptions`) |
| Clipfinder | OpenAI-kompatible API (`/chat/completions`) |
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
