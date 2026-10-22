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

Computer control: copy `tools.example.toml` to `tools.local.toml` (gitignored) and list the apps,
https websites and folders Jarvis may use. It can tell the time, open those apps/sites, check if an
app is running, list those folders and read text files in them (never `.env`, keys or other
secret-looking files). Nothing outside the allowlist, no shell commands, no writes or deletes.
Tool calls are audit-logged (tool name, arguments, ok/failed; never file contents).

Any app: "open Excel / Discord / Blender / Settings" works for every app in your Start menu
(`[apps]` entries are checked first), launched like the Start menu does, without arguments.
Shells, terminals, Registry Editor, admin consoles, database/language prompts and uninstallers
are blocked; unblock one in `tools.local.toml` with `[launcher] allow = ["Terminal"]`.
"Close Excel" asks you first and then politely closes its windows (the app can still ask to
save; nothing is force-killed). "Is Teams open?" checks for a visible window.

Memory: say "remember that..." to save a short fact; it persists across sessions in
`data/jarvis.db` (gitignored, this PC only). Jarvis saves only when you explicitly ask, refuses
passwords/keys/card numbers, and asks "Shall I forget ...?" before deleting (answer yes/no).
Memory text is never logged. Manage it directly with `uv run python -m app.memory [list | delete ID | clear]`.

Web search (online, opt-out): uses the [Tavily](https://tavily.com) API (free tier: 1,000
searches/month, no card). Create a key at tavily.com, then run
`uv run python -m app.web --set-key` (hidden prompt; saved as the user env var `TAVILY_API_KEY`)
and open a new terminal. Test with `uv run python -m app.web --search "Belize weather"`.
Queries leave this PC; results are treated as untrusted. Per request, Jarvis does at most one
search and never combines it with reading your files or memory. `JARVIS_WEB_SEARCH=false`
turns it off completely.

Developer assistant: list git repos under `[projects]` in `tools.local.toml` (see the example).
Jarvis can report git status ("is Jarvis pushed?"), recent commits, open a project in VS Code,
and run the checks you configured per project ("run the Jarvis tests"). Git is read-only (no
fetch, commit, push or checkout), checks run without a shell and with a timeout, and a check
marked `confirm = true` is only run after you say yes.

Integrations: "search YouTube for X" opens YouTube's results page; "play X on YouTube" finds the
best-matching video via Tavily and opens it (Jarvis can't pause or skip). "Is X up to date with
GitHub?" runs `git fetch` (changes no files) before answering; "open pull requests" and "did CI
pass" use the GitHub CLI (`gh`, already logged in), read-only.

Start with Windows (opt-in, per user, no admin):
- `uv run python -m app.startup enable --wake --hidden`: background, **no window** (a Startup
  shortcut to the venv's `pythonw.exe`). It says "Jarvis online" when ready; the taskbar mic
  icon is the only visible sign it's listening. Hands-free only.
- `enable --wake` or `enable --push-to-talk`: in a console window (Enter/Esc interrupts work).
- `start`, `stop`, `status`, `disable`. Enabling also starts it now (`--no-start` to skip).
  Saying "go to sleep" stops it until the next sign-in or `start`.

Only one Jarvis runs at a time. At sign-in it waits up to 90 s for Ollama; in the background,
startup failures are spoken and logged. Not a Windows service: services run in an isolated
session without your mic, speakers or desktop.

Media and volume: "pause", "resume", "next song", "previous track" press the Windows media keys
(they act on whatever is playing: YouTube, Spotify...). "Volume to 30", "louder", "turn it down
by 20", "mute", "what's the volume?" set the master volume of the default playback device.
Muting also silences Jarvis's replies. "What's playing?" reads Windows' media sessions (title,
artist, app; local only), and pause/resume/skip act on the actual player (Spotify, a browser
tab...), falling back to media keys.

Spotify (optional; needs **Spotify Premium**, Spotify's rule for developer apps since Feb 2026):
`uv run python -m app.spotify setup` walks you through creating your own app at
developer.spotify.com (redirect URI `http://127.0.0.1:8765/callback`) and a one-time browser
login (PKCE, no client secret). Then: "play Bad Bunny on Spotify", "play the album ...", "play
my workout playlist" (matched locally), "like this song". The refresh token is encrypted with
Windows DPAPI in `data/` (gitignored); `python -m app.spotify logout` removes it.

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

Logs go to `logs/jarvis.log` (events and errors only, never conversation text), rotated at
1 MB with 3 old files kept.
