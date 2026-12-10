# Livestream-Recorder

Web-Tool für TV-Livestreams: Aufnahme → Transkription (Cortecs/OpenAI) → Triggerwort-Suche → LLM-Clipfinder → MP4-Export.

## Stack
- FastAPI + Jinja2 + SQLite (aiosqlite)
- ffmpeg für Aufnahme/Schnitt
- Cortecs/OpenAI API für Whisper-Transkription + deepseek-v4-flash Clipfinder
- automation-themes (Tailwind CSS)
- Config via CONFIG_PATH ENV (Fallback: ~/.config/automation/config.env)

## Commands
- `make install` — venv + npm install
- `make dev` — Startet Server auf Port 8500
- `make test` — Führt Tests aus
- `make css-build` — Tailwind CSS bauen
- `make css-watch` — Tailwind CSS watch mode
- `make docker-build` — Docker Image bauen
- `make docker-up` — Docker Container starten
- `make docker-down` — Docker Container stoppen

## Docker
Multi-stage Build: Node.js (CSS) → python-alpine + ffmpeg (apk)
CI baut ohne Cache mit frischer Basis; manueller Rebuild: `gh workflow run docker-build.yml`
Port: 8500 (kein Host-Mapping, nur net_cloud)
Reverse Proxy via SWAG, Container-Name als Upstream
- **.env.example:** Vorlage für Config-Variablen (LLM, Transkription, Recording)
- **Dockerfile:** `git config`-Fix für `npm ci` ohne SSH-Key im CI

## Config
Config-Pfad über ENV-Variable:
- CONFIG_PATH (default: ~/.config/automation/config.env)

Variablen:
- LIVESTREAM_API_KEY
- LIVESTREAM_PROVIDER (cortecs|openai)
- LIVESTREAM_API_BASE
- LIVESTREAM_TRANSCRIPTION_MODEL
- LIVESTREAM_CLIPFINDER_MODEL
- LIVESTREAM_LANGUAGE (default: de)
