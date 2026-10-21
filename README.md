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
uv sync                                  # .venv with Python 3.12 + pinned deps (uv.lock)
uv run python scripts/download_models.py # Kokoro voice model (~340 MB, checksum-verified)
uv run python -m app.main                # Enter = speak, or type; replies are spoken
```

Flags: `--wake` (hands-free: say "Hey Jarvis"), `--text-only` (no mic), `--mute` (no speech output).

Wake-word privacy: with `--wake` the mic stays open, but audio is scored in memory and discarded; nothing is stored or sent. The pretrained hey_jarvis model is CC BY-NC-SA 4.0 (personal/non-commercial use only).

Component tests:
```powershell
uv run python -m app.voice_input --playback   # mic + speech recognition
uv run python -m app.voice_output --voices    # audition British voices
uv run python -m app.wake_word                # live wake-word score meter
uv run python -m app.console_keys             # check Enter/Esc detection
uv run python -m app.voice_output --voice bm_lewis --speed 1.1 --say "Hello, sir."
```

Optional settings are environment variables; see `.env.example`.

## Checks
```powershell
uv run pytest -q
uv run ruff check . ; uv run ruff format --check .
uv run mypy
```

Logs go to `logs/jarvis.log` (events and errors only, never conversation text).
