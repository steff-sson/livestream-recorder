# Livestream-Recorder

Web-Tool für TV-Livestreams: Aufnahme → Transkription (Cortecs/OpenAI) → Triggerwort-Suche → LLM-Clipfinder → MP4-Export.

## Stack
- FastAPI + Jinja2 + SQLite (aiosqlite)
- ffmpeg für Aufnahme/Schnitt
- Cortecs/OpenAI API für Whisper-Transkription + deepseek-v4-flash Clipfinder
- Config via ~/.config/automation/config.env

## Commands
- `make install` — venv + Dependencies
- `make dev` — Startet Server auf Port 8500
- `make test` — Führt Tests aus

## Config
Liest aus ~/.config/automation/config.env:
- LIVESTREAM_API_KEY
- LIVESTREAM_PROVIDER (cortecs|openai)
- LIVESTREAM_API_BASE
- LIVESTREAM_TRANSCRIPTION_MODEL
- LIVESTREAM_CLIPFINDER_MODEL
- LIVESTREAM_LANGUAGE (default: de)
