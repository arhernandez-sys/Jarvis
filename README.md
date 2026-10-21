# Jarvis

Local-first, voice-controlled personal assistant for Windows (inspired by JARVIS from Iron Man).

Pipeline: mic → push-to-talk / wake word → local STT → local LLM (Ollama) → validated tool registry → local TTS → speakers.

Status and resume point: see [PROGRESS.md](PROGRESS.md).

## Prerequisites
- [Ollama](https://ollama.com) running locally with the model pulled: `ollama pull qwen3:8b`
- [uv](https://docs.astral.sh/uv/): `winget install astral-sh.uv`

## Setup and run (PowerShell)
```powershell
cd C:\Users\arthd\source\repos\Jarvis
uv sync                      # creates .venv with Python 3.12 and pinned deps from uv.lock
uv run python -m app.main    # text chat with Jarvis (/help, /reset, /exit)
```

Optional settings are environment variables; see `.env.example`.

## Checks
```powershell
uv run pytest -q
uv run ruff check . ; uv run ruff format --check .
uv run mypy
```

Logs go to `logs/jarvis.log` (events and errors only, never conversation text).
