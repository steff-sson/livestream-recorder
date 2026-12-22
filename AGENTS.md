# Livestream-Recorder

Web-Tool für TV-Livestreams: Aufnahme → Transkription (OpenAI-kompatibel) → Triggerwort-Suche → LLM-Clipfinder → MP4-Export.

## Stack
- FastAPI + Jinja2 + SQLite (aiosqlite)
- ffmpeg für Aufnahme/Schnitt
- OpenAI-kompatible Endpunkte für Transkription (`/audio/transcriptions`) und Clipfinder (`/chat/completions`), anbieter-agnostisch, keine Defaults
- weitzelnet-ui (Laufzeit-CSS von ui.weitzelnet.com/v1, Templates via `make theme` nach `theme/weitzelnet/`)
- Config via CONFIG_PATH ENV (Fallback: ~/.config/automation/config.env)

## Commands
- `make install` — venv + Theme-Templates holen
- `make dev` — Startet Server auf Port 8500
- `make test` — Führt Tests aus (Smoke + Browser-Check, Port 5103)
- `make theme` — weitzelnet-ui Templates holen
- `make docker-build` — Docker Image bauen
- `make docker-up` — Docker Container starten
- `make docker-down` — Docker Container stoppen

## Docker
Multi-stage Build: Theme-Stage (`make theme`) → python-alpine + ffmpeg (apk)
CI baut ohne Cache mit frischer Basis, testet per Smoke-Test lokal und pusht erst danach; manueller Rebuild: `gh workflow run docker-build.yml`
Port: 8500 (kein Host-Mapping, nur net_cloud)
Reverse Proxy via SWAG, Container-Name als Upstream
- **.env.example:** Vorlage für Config-Variablen (LLM, Transkription, Recording)
- **Dockerfile:** Theme-Templates per Tarball (`make theme`), kein npm

## Config
Config-Pfad über ENV-Variable:
- CONFIG_PATH (default: ~/.config/automation/config.env)

Variablen (Fallback: LIVESTREAM_API_BASE/API_KEY; Modelle ohne Default):
- LIVESTREAM_API_BASE, LIVESTREAM_API_KEY
- LIVESTREAM_TRANSCRIPTION_API_BASE, LIVESTREAM_TRANSCRIPTION_API_KEY, LIVESTREAM_TRANSCRIPTION_MODEL
- LIVESTREAM_CLIPFINDER_API_BASE, LIVESTREAM_CLIPFINDER_API_KEY, LIVESTREAM_CLIPFINDER_MODEL
- LIVESTREAM_LANGUAGE (default: de)
- Auflösung: `services/transcription.py` → `resolve_endpoint()`
