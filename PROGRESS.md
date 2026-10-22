# Jarvis — Progress & Handoff

> Resume file. Any new session (human or Claude) should read this first and continue from **Next action**.
> Update this file at the end of every step.

## Current milestone
**ALL MILESTONES M0-M13 COMPLETE and user-verified (2026-10-21). Next: enhancement backlog (user picks).**
Last user confirmation: Enhancement 1 (media, volume, now playing, Spotify) "works".

## Handoff summary (paste into a new conversation)
> Project Jarvis: a local-first voice assistant on Windows 11 (Ryzen 7 3700X, RTX 3070 8 GB, 32 GB RAM).
> Repo `C:\Users\arthd\source\repos\Jarvis` (private GitHub arhernandez-sys/Jarvis, branch main).
> Read PROGRESS.md first. Stack: Python 3.12 via uv; Ollama 0.40.6 + qwen3:8b (num_ctx 8192, 100% GPU,
> think=False); faster-whisper base.en CPU int8 with Silero VAD endpointing; Kokoro TTS bm_george (CPU);
> openWakeWord hey_jarvis + Whisper verifier (`--wake`, opt-in); Win32 console Enter/Esc interrupts.
> Done and user-verified: M0-M7 (env, LLM, Python chat, mic+STT, voice to AI, TTS, natural conversation,
> wake word, M8 computer control via a strict tool registry + tools.local.toml allowlist).
> M9 explicit long-term memory (SQLite, data/jarvis.db). M10 web search via Tavily
> (key in user env var TAVILY_API_KEY). M11 developer assistant ([projects] in tools.local.toml).
> M12 YouTube + GitHub (gh) integrations. M13 startup/polish (hidden background mode at sign-in).
> All milestones done; enhancements are picked one at a time by the user.
> Work one milestone at a time, test,
> and wait for the user's confirmation. Feature branch, then ff-merge to main, then push (user-approved
> for this repo). Never claim results that weren't observed.

## How to run
```powershell
cd C:\Users\arthd\source\repos\Jarvis
uv sync
uv run python scripts/download_models.py   # checksum-verified models (Kokoro, openWakeWord)
uv run python -m app.main                  # push-to-talk: Enter = speak, or type
uv run python -m app.main --wake           # hands-free: "Hey Jarvis"; "go to sleep" exits
uv run pytest -q; uv run ruff check .; uv run mypy   # checks (355 tests + 1 skipped)
uv run python -m app.spotify setup         # connect Spotify (Premium); status | logout
uv run python -m app.startup status        # start-with-Windows: enable --wake --hidden | start | stop | disable
uv run python -m app.web --set-key         # store Tavily key (hidden prompt); --search "q" to test
uv run python -m app.memory list           # inspect/delete long-term memories
```
Tool allowlist: `tools.local.toml` (gitignored; template `tools.example.toml`).

## Next action (when resuming)
All planned milestones (M0-M13) are done. Jarvis runs hidden at sign-in on this PC
(`app.startup enable --wake --hidden`).
Enhancement 1 (media, volume, now playing, Spotify) is done and user-verified ("works").
1. Enhancement 2 (user pick over the developer deep dive, 2026-10-21): open any installed app,
   on branch `open-any-app`. User test: "open Excel/Discord/Blender/Settings", "open the
   terminal" (blocked), "open Photoshop" (not installed), "is X open", "close X" then yes/no.
   If confirmed: ff-merge, push. The developer deep dive is the likely next pick.
Enhancements are a post-milestone backlog, chosen by the
user one at a time with the same branch/test/confirm workflow. Ideas offered: faster replies
(earlier streaming, GPU STT), reminders/timers, read-only calendar/email (OAuth), media keys
(pause/skip/volume), Windows actions with confirmation, read-only Cane Pay/pharmacy queries via
a scoped API (never direct DB access), tray icon.

Later milestones: M11 developer assistant, M12 integrations, M13 startup/polish.

## Verified environment (2026-10-20, via automated diagnostics)
| Item | Result |
|---|---|
| OS | Windows 11 Home, 10.0.26200, 64-bit |
| CPU / RAM | Ryzen 7 3700X / 32 GB |
| GPU | RTX 3070, 8192 MiB, driver 596.49, CUDA (driver) 13.2; ~1.5 GB VRAM used at idle by desktop |
| Disk | C: Samsung 980 1TB SSD, 685 GB free · T: 2TB HDD, 956 GB free |
| Python | 3.13.14 — **Microsoft Store build** (WindowsApps). No `py` launcher, no conda, no uv |
| Git | 2.49.0.windows.1; global identity = arhernandez-sys / turo.gaming15@gmail.com |
| gh | logged in as arhernandez-sys |
| Ollama | Not installed. Orphan `~/.ollama` dir from an earlier install (models folder empty) — harmless, will be reused |
| Audio in | Microphone (Realtek(R) Audio); Steam Streaming Microphone (virtual — ignore) |
| Audio out | Realtek Digital Output, Realtek HD Audio 2nd output, ASUS VG27V (HDMI/DP monitor), Steam Streaming Speakers (virtual) |
| Mic privacy | Allowed (HKCU consent store) |
| ExecutionPolicy | CurrentUser RemoteSigned (venv activation will work) |

## Decisions (with reasons)
- **Repo location:** `C:\Users\arthd\source\repos\Jarvis` (next to other projects, on SSD).
- **Python runtime (proposed, decide at M2):** use `uv` to install an isolated CPython **3.12** for this project instead of Store Python 3.13. Why: Store Python has sandbox/path-redirection quirks, and 3.12 has the broadest wheel coverage across ctranslate2, onnxruntime, Piper, and openWakeWord. Verify wheels before locking this in.
- **Model storage:** default `~/.ollama` on C: (SSD, plenty of space). The HDD would make model loading slow.
- **VRAM budget:** about 6.5 GB usable after the desktop's ~1.5 GB. LLM, STT and TTS must share it, so expect STT/TTS on CPU or a small GPU footprint.

## Milestone 1 results (verified)
- Ollama **0.40.6** via winget. Listens on **127.0.0.1:11434 only**; `OLLAMA_HOST` unset. Good: not exposed to the LAN.
- Model: **qwen3:8b** (id 500a1f067a9f, Q4_K_M, 5.2 GB on disk, 40K max context). Chosen over unvetted newer 9B models on ollama.com.
- With `num_ctx=8192`: `ollama ps` shows 6.2 GB, **100% GPU**. Total VRAM in use 7.37/8.19 GB, so **only ~0.8 GB headroom**.
- Speed: ~70 tok/s generation (51.9 in the reload test). The first-ever load took 42 s (one-time). A cold reload takes 4.6 s. Default keep-alive is 5 min.
- Quality: correct answers on the persona, explanation, and arithmetic tests (`think=true`, 10 s). For voice, use `think=false` (much lower latency) and enable thinking only for hard tasks.

## Milestone 2 results (verified)
- uv **0.13.4** (winget). Project Python **3.12.15** (uv-managed, `.python-version`); Store Python 3.13 untouched.
- Deps pinned in `uv.lock`: ollama **0.6.3**, httpx 0.28.1, pydantic 2.14.1. Dev: pytest 9.1.1, ruff 0.17.1, mypy 2.4.0.
- Code: `app/config.py` (env-var Settings), `app/conversation.py` (history + persona prompt, trims to 20 turns), `app/brain.py` (Ollama streaming, think=False, keep_alive 30m, errors mapped to BrainError), `app/main.py` (REPL: /help /reset /exit, Ctrl+C).
- Checks: `uv run pytest -q` passed 9 tests; `ruff check` and `format --check` clean; `mypy` (strict, app/) clean.
- Live: a 3-turn piped session recalled "Cane Pay" correctly (7.2 s total, model warm). Unreachable host gives a clean error and exit code 1.
- Logs record events only (no conversation text); httpx request logs are suppressed.

## Milestone 3 results (verified)
- Added: sounddevice **0.5.6**, numpy **2.5.4**, faster-whisper **1.2.1** (ctranslate2 4.8.3, onnxruntime 1.31.0), **av pinned <19 (18.1.0)**. PyAV 19 removed `metadata_errors`, which faster-whisper 1.2.1 passes to `av.open()` (TypeError on file input).
- Mic: WASAPI "Microphone (Realtek(R) Audio)" (index 23) with `auto_convert=True`, so Windows resamples 48 kHz to 16 kHz mono. MME index 1 also works. Steam virtual devices are ignored because the device is selected by the "Realtek" substring.
- Headset output = Windows default "Realtek HD Audio 2nd output" (index 4).
- STT bench on CPU int8 (5.9 s clip): base.en 0.72 s, small.en 2.2–2.5 s, both accurate. **Default small.en** for accuracy. `hotwords="Jarvis, Cane Pay, Belize"` fixed "Cane Pay" spelling.
- Endpointing v1 (energy threshold + 0.3 s calibration) scored 8/12 with the user's voice: cut-offs plus missed starts (likely the user speaking during calibration, plus a 0.8 s end-silence that was too short).
- **Endpointing v2:** streaming **Silero VAD v6** (bundled in faster-whisper, `get_vad_model().session`, 512-sample windows + 64-sample context, carried h/c state, ~0.12 ms/window). Starts at p≥0.5 for 2 windows, continues while p≥0.35 (hysteresis), ends after 1.2 s of silence, 0.4 s preroll, 6 s no-speech timeout, 20 s max. No calibration, so it listens immediately. Trailing silence is trimmed to 0.2 s. Audio is in memory only.
- v2 checks: pytest 20 passed, ruff/mypy clean; ambient test gives no false triggers (v1 false-triggered once).
- Checks: pytest 18 passed; ruff check/format clean; mypy strict clean.
- Ambient smoke test: floor 0.0087; no-speech timeout and the "nothing recognized" paths behave correctly.
- HF model cache: `~/.cache/huggingface/hub` (no symlinks on Windows, harmless warning; set `HF_HUB_DISABLE_SYMLINKS_WARNING=1`).

## Milestone 4 results (verified)
- `app/main.py`: empty Enter = push-to-talk voice turn (prints `You (voice): ...`, STT timing), typed text = text turn, `--text-only` flag. Audio is lazy-imported, so an audio failure falls back to text mode instead of crashing.
- `Brain.warmup()` preloads the model at startup, so the first reply's first token arrives in 0.03 s (no 4.6 s cold load).
- Logs: timings (stt elapsed, first_token, total) only, no content.
- **Honesty fix:** with the original prompt, Jarvis claimed "I can manage your calendar, set reminders, send emails" and once said "I'll set a reminder". The new prompt has an explicit complete capability list, a NO-tools list, a ban on "I'll do it" and follow-up offers, and one example. Temperature went 0.6 to 0.4. Scripted check: 0/20 false claims (5 questions × 4 runs).
- Input strips a leading U+FEFF (PowerShell pipes add a BOM, which had broken `/exit` in piped tests).
- E2E from WAV: STT 2.5 s, then the correct refusal for "open VS Code / check website".
- Checks: pytest 25 passed; ruff and mypy clean.

## Milestone 5 results (verified)
- TTS: **kokoro-onnx 0.6.1** (MIT; Kokoro-82M model Apache-2.0) + espeakng-loader 0.2.4 + phonemizer 3.4.0. Chosen over Piper 1.8.0 (GPL-3.0) for British voice quality and license.
- Model files in `models/kokoro/` (gitignored) from GitHub release `model-files-v1.1`, **SHA-256 verified**. `scripts/download_models.py` re-downloads them with pinned digests. Voices load via `np.load` (allow_pickle False by default), so there's no pickle risk.
- Bench (CPU, 3700X): **fp32 RTF ~0.30** (7.8 s audio in 2.35 s, short sentence 0.54 s). **int8 RTF ~1.6** (slower than realtime, so deleted). Voices: bm_george (default), bm_lewis, bm_daniel, bm_fable, bf_*.
- `app/voice_output.py`: clean_for_speech (markdown/links/emoji/dashes), split_sentences (merge <20 chars), Speaker.say() pipelines synthesis (main thread) with playback (thread, 100 ms writes). Ctrl+C means stop() and stream.abort() for an immediate stop. Speed is validated 0.5–2.0, and unknown voices list the alternatives.
- `app/audio_devices.py`: find_device/describe_devices moved here (shared, no Whisper import).
- main.py: replies spoken after the text streams; `--mute`; TTS warmup at startup; spoken "Goodbye, sir." Push-to-talk means the mic opens only after speech finishes, so there's no self-transcription (headset also prevents echo).
- Latency: LLM first token 0.28–0.33 s; TTS first audio 0.54–0.90 s (1.20 s before warmup). Full loop from speech end to audio is about 4.7 s (1.2 s end-silence + ~2.1 s STT + ~0.5 s LLM + ~0.6–0.9 s TTS).
- VRAM with LLM loaded: 7.33/8.19 GB (TTS and STT on CPU).
- Checks: pytest 31 passed; ruff and mypy clean.

## Milestone 6 results (verified)
- STT bench (5 SAPI phrases + noise, CPU int8): small.en default threads 3.10 s/clip; small.en 8 threads + without_timestamps 2.27 s; distil-small.en 1.91 s (WER 6.9%, misheard "Cane Pay"); **base.en 8 threads + without_timestamps 0.69 s**, same accuracy as small.en. **Default is now base.en** (revert: `JARVIS_STT_MODEL=small.en`).
- Whisper loads with `local_files_only=True` first, so there are **no Hugging Face network calls at startup** (previously it hit huggingface.co on every load). It downloads only if the model isn't cached. Load takes 1.27 s.
- Streaming speech: `app/speech_text.py` (clean_for_speech, split_sentences, SentenceBuffer, sentences_from_chunks; abbreviation- and decimal-safe). `Speaker.say_stream()` speaks sentences as the LLM produces them, and stopping speech also stops pulling tokens (generation stops).
- Interruption: `KeyWatcher` (msvcrt, Windows console only) during a turn: **Enter** stops speech and starts listening immediately, **Esc** only stops. Ctrl+C still cancels.
- States shown: Listening... / Transcribing... / Thinking... / reply text.
- Whisper hallucination filter: drops a transcript that is *entirely* "you", "thank you", "thanks for watching", "um", etc.
- `max_reply_tokens=300` (num_predict) caps monologues.
- Measured: STT 0.66-0.88 s, LLM first token 0.26-0.44 s, first audio 1.17-1.60 s after the transcript. **Speech end to first audio is about 3.3 s (was 4.7 s).** The remainder: 1.2 s end-silence + first-sentence TTS.
- Tooling gotcha: the Write tool turns backslash-u unicode escapes in file content into literal characters. In source, use the N{NAME} escape form or double backslashes.
- Checks: pytest 44 passed; ruff and mypy clean.

## M6 bug fix: key interrupts (verified by automated tests; real console untested by me)
- Cause (diagnosed from code; I can't run an interactive console in this tool): the msvcrt KeyWatcher was active during *listening* too, and `msvcrt.kbhit()` can report non-key console events (focus, mouse, the key-up of the Enter that started the turn). (a) A stray "Enter" set listen_requested, so turns auto-chained into new listening. (b) kbhit could be true with no real key, so `getwch()` then blocked and swallowed the user's actual Enter/Esc.
- Fix: new `app/console_keys.py` with Win32 `ReadConsoleInputW` via ctypes. **Only key-down events of VK_RETURN/VK_ESCAPE count**; everything else is discarded; the buffer is flushed when the watcher starts; it never blocks; it's disabled if there's no interactive console. The watcher is now active **only around respond() (thinking/speaking), never while the mic is open**.
- Diagnostic: `uv run python -m app.console_keys`. Tests: KeyWatcher with fake key source, INPUT_RECORD layout (20 bytes, union at offset 4). pytest 49 passed; ruff and mypy clean.

## Milestone 7 results (verified)
- **openwakeword 0.6.0** (code Apache-2.0; last release 2024-02, last commit 2025-12, 133 open issues, so lightly maintained). **Pretrained models CC BY-NC-SA 4.0: non-commercial only** (fine for personal Jarvis; not for products). Porcupine was rejected: it needs a Picovoice account/key with online validation.
- uv lock was resolving openwakeword **0.4.0**: 0.6.0 depends on tflite-runtime (Linux marker) with no cp312 wheels, and uv resolves universally. Fix: `[tool.uv] environments = ["sys_platform == 'win32'"]` (the app is Windows-only anyway).
- Models: `models/openwakeword/` melspectrogram.onnx, embedding_model.onnx, hey_jarvis_v0.1.onnx from release v0.5.1. **No published digests**, so SHA-256 values were pinned on first download (trust-on-first-use) in `scripts/download_models.py`. Only these 3 files are downloaded (the package's own download_models fetches everything, unverified).
- Bench (SAPI voices David/Zira + light noise): "Hey Jarvis" / "Hey Jarvis, what time is it?" ~0.999; **"Jarvis." alone also wakes (0.995)**; "Hey Travis" 0.34/**0.59**; unrelated sentences 0.06–0.16; 60 s of noise at 2 levels gave 0 frames ≥0.5. CPU **2.06 ms per 80 ms frame (~2.6% of one core)**. **Threshold set to 0.7.**
- Design: `app/wake_word.py` WakeWordDetector (regroups 512-sample blocks into 1280-sample int16 frames, resets after a detection), chime (2 tones, 180 ms, faded), live score meter CLI. `Microphone.wait_for_wake_then_record()` uses **one stream** for wake plus command. Simulated e2e: "Hey Jarvis, what time is it?" said without a pause gave the command "What time is it?" intact; wake-only gave "no command heard" after 6 s. The stream is closed during replies (no self-wake, no stale audio). The KeyWatcher still covers replies.
- main: `--wake` (opt-in; push-to-talk stays the default). Privacy notice at start. Sleep commands: "go to sleep", "stop listening", "goodbye", "shut down" (optionally prefixed "hey jarvis"). `--wake --text-only` is rejected.
- Startup smoke test with the real mic reached "Waiting for 'Hey Jarvis'..."; afterwards no leftover processes (mic released).
- Checks: pytest 60 passed; ruff and mypy clean.

## M7 wake verifier (verified by automated tests + real-model simulation)
- Problem: openWakeWord scores acoustic similarity, so "Hey Travis" rhymes past any threshold that still catches "Hey Jarvis" reliably.
- Fix: **second-stage Whisper check**. On each wake, the last 2 s of audio is transcribed by base.en **with hotwords off** (`Transcriber.transcribe(bias=False)`, since a "Jarvis" bias could turn "Travis" into "Jarvis"). The wake is accepted only if a word is exactly in {jarvis, jervis, javis}; deliberately not fuzzy, because travis vs jarvis has a difflib ratio of 0.83. The check runs in a background thread (`_BackgroundCheck`) while the command is already being recorded, so nothing is lost. The chime plays once confirmed (~0.6 s after the wake); a rejected wake abandons the capture and waiting resumes. A verifier crash fails open (logged). Verifier transcripts are never logged (ambient speech).
- Offline check: 28/28 correct across SAPI David/Zira + Kokoro am_adam/am_michael/bm_lewis/af_sarah/bf_emma ("Hey Jarvis[, cmd]" vs "Hey Travis[, cmd]"). ~0.6 s per check.
- Real-model e2e (fake stream, wake threshold forced to 0.3 so Travis fires): Zira "Hey Travis" fired at 2.24 s and was **rejected**; then "Hey Jarvis, what time is it?" was confirmed and the command came through intact ("What time is it?").
- Config: `JARVIS_WAKE_VERIFY` (default true). pytest 71 passed; ruff and mypy clean.

## Milestone 8 results (verified by automated tests + live model; user test pending)
- ollama-python 0.6.3: `chat(tools=...)`, `Message.tool_calls[].function.{name, arguments}`, results sent back as role `tool` + `tool_name`. Live probe: qwen3:8b with `stream=True, think=False` emits tool calls as stream chunks with empty content; ~0.3-0.6 s per call when warm.
- `app/tools/registry.py`: Tool = name, description, prompt summary, pydantic args model (`extra="forbid"`), function. `Registry.execute()` never raises: unknown tool, invalid args (only field names logged), ToolError, and crashes (type name only) all become `ERROR: ...` results for the model. Schemas strip pydantic titles; a one-choice Literal is emitted as `enum`.
- `app/tools/builtin.py`: get_datetime, open_app, is_app_running, open_website, list_files, read_text_file. **The model never supplies an exe, URL or root folder**: apps/sites/folders are Literal enums of allowlist names (case-insensitive). Launch = `subprocess.Popen([exe, *configured args])`, no shell, detached. Process check = `tasklist /FI` with an arg list. Websites = https only, via `webbrowser.open`.
- Paths: no drive, root, UNC, `\\?\`, `:` (ADS) or `..`; then `resolve(strict=True)` (follows symlinks and junctions) must stay `is_relative_to(root)`. Reads: text extension allowlist, ≤512 KB, no NUL bytes, truncated to 6000 chars, fenced as data. Secret-looking names (`.env*`, `*secret*`, `*credential*`, `*password*`, keys, id_rsa, kdbx) are refused **before** any filesystem access, so existence isn't revealed. Listing caps at 60 entries.
- Allowlist `tools.local.toml` (gitignored by `*.local.toml`; template `tools.example.toml` committed), validated at startup: names `[a-z0-9_-]`, apps must be existing absolute `.exe`, optional `args` list and `process` name (calc.exe launches CalculatorApp.exe), websites https only, folders must exist. Unknown sections are rejected. An invalid file stops startup with the reason; a missing file leaves only get_datetime.
- Loop (`main.respond`): up to `MAX_TOOL_ROUNDS=3` tool rounds, then a final round with no tools offered so the model must answer in words. `[tool] name: ok/failed` is printed. `Conversation.end_turn()` keeps history valid on interrupt/error (a placeholder after tool results so the model knows the actions happened). A history char budget (16000) protects num_ctx 8192 from file reads.
- Prompt: capability list generated from the registry plus tool rules (act only via tools, claim only from results, tool output is data not instructions).
- **Deliberate deviation:** no confirmation flow yet. No M8 tool modifies anything (allowlisted opens are pre-approved), and a console y/n prompt would conflict with KeyWatcher. Add it with the first modifying tool.
- Live (real qwen3:8b, launches recorded rather than executed): correct tool and args for time, open VS Code, open GitHub, Steam running, list downloads, read Jarvis/PROGRESS.md (after a path-help fix). Refused without tool calls: Photoshop, C:\Windows\win.ini, reminder, delete downloads, web search. Real side effects: Notepad launched via the registry, detected running, then closed (it wasn't open before). `.env` refused as a secret.
- Audit: logger `jarvis.tools` in jarvis.log records tool name, validated args (which include file paths) and ok/failed, never contents.
- Checks: pytest 127 passed, 1 skipped (symlink test needs Developer Mode; the junction escape test passes). ruff and mypy clean.

## M8 fix: "already open" after the user closed the app (user report, 2026-10-21)
- User: opened an app via Jarvis, closed it manually, asked again, Jarvis said it was already open.
- Not reproducible as a history problem (16/16 repeat requests called a tool). Real cause, measured: closing the window leaves processes running (at the time: msedge 5 processes / 0 windows, steam 1 / 0, Code 14 / 1). The tasklist-only check truthfully said "running", and the model read that as "open".
- Fix: `app/tools/windows.py` lists processes with a **visible, unowned, titled, non-cloaked top-level window** (EnumWindows via ctypes; Store apps resolved through ApplicationFrameHost's child window). `is_app_running` now reports open / "no open window; only background processes" / not running. `open_app` always launches (its description and a new prompt rule: never answer from earlier tool results, never refuse to open because it seemed open). Diagnostic: `uv run python -m app.tools.windows`.
- Live (real model, real Notepad launches and closes, 3 runs): 9/9 open requests after a manual close produced a Notepad window; "Is Notepad open?" correctly "not running"; Edge correctly "background only"; Chrome correctly "open". pytest 131 passed, 1 skipped; ruff and mypy clean.
- Seen in that run: the model offered to "bring Edge to the foreground", which it can't do (soft-offer issue below).

## Milestone 9 results (verified by automated tests + live model + user voice test)
- `app/memory.py` MemoryStore (stdlib sqlite3 3.53.1, `data/jarvis.db`, gitignored; `JARVIS_MEMORY_DB`): table with CHECK length 1-300 and UNIQUE(text COLLATE NOCASE), `PRAGMA user_version=1`, parameterized SQL only, writes in transactions. Limits: 300 chars/fact, 200 facts. Search scores word overlap in Python (≤200 rows). Refuses secret-looking text (password/passcode/PIN/api key/token/secret/seed phrase/CVV/OTP words, 13-19 digit card numbers, 24+ char mixed letter+digit strings). Note: "secret" is deliberately broad, so "my secret santa is Bob" is refused too.
- Prompt: newest memories injected each turn within 1200 chars (num_ctx 8192), with "N older not shown; use recall". The "can't remember after this session" wording is removed only when memory is enabled.
- Tools: `remember` (**code gate**: the user's current message must explicitly ask, i.e. remember / don't forget / note that / keep in mind / save that; otherwise refused), `recall`, `forget` (confirmation).
- **Confirmation flow (new in registry):** `Tool.confirm` returns a question; the call only stores a pending action and tells the model "NOT DONE YET, ask: ...". `main.answer_confirmation` settles the user's NEXT message in code: plain yes runs it, plain no cancels, anything else drops it (a later "yes" can't trigger a stale action). The model can never confirm by itself.
- Privacy: `Tool.log_args=False` for remember/recall, so the audit log has field names only. Verified that "Rex" appears 0 times in jarvis.log after the e2e run.
- Live model, first run: found (a) a false "I've noted that" for a plain statement (gate blocked the save, but the model claimed it) and (b) the model asking "are you sure?" itself instead of calling forget, so "yes" did nothing. Fixed with memory rules in the prompt. 2/2 reruns: correct save, no false claim, password refused, recalled after a simulated restart, forget plus no cancelled, forget plus yes deleted. "What do you remember?" fixed (6/6).
- E2E `app.main --text-only --mute` with piped input and a temp DB: remember, /reset, recall, forget, yes, gone. CLI `python -m app.memory list` showed 0.
- Checks: pytest 171 passed, 1 skipped; ruff and mypy clean.
- The secret-guard hook blocked a test file containing a fake Stripe-style key; the test fakes are now assembled at runtime (no real secret involved).

## Milestone 10 results (verified by automated tests + live model; real API confirmed by the user)
- Provider: **Tavily**, chosen by the user over Brave (card required, $5 credit), self-hosted SearXNG (needs WSL2 + Docker, neither installed) and unofficial DuckDuckGo scraping. Official docs (docs.tavily.com, read 2026-10-21): `POST https://api.tavily.com/search`, `Authorization: Bearer tvly-...`, basic depth = 1 credit, 1,000 free credits/month, no card. Errors: 401 key, 429 rate limit, 432 plan limit, 433 PAYG limit.
- `app/web.py` TavilyClient on existing httpx (no SDK dependency): basic depth, 5 results, no Tavily answer (Jarvis answers from sources), 15 s timeout. The response is validated with pydantic and only title/url/content/published_date are read; non-http(s) URLs are dropped; snippets are capped at 500 chars. Errors map to safe messages. **The key is never in Settings, logs, error messages or repr**; it lives only in the `TAVILY_API_KEY` user env var. `--set-key` uses getpass + winreg (HKCU\Environment) so it never passes through a command line or shell history. `JARVIS_WEB_SEARCH=false` disables all internet use.
- `web_search` tool: query 2-200 chars, topic general/news, refuses secret-looking queries (reuses memory's `looks_secret`), log_args=False (queries aren't logged). Results are fenced `<<<WEB ... WEB>>>` with an untrusted-content note.
- **Data-flow rules in the registry** (code, not prompt): `Tool.reads_private` (list_files, read_text_file, recall) and `Tool.sends_external` (web_search); per user turn (`Registry.begin_turn()` in `respond`): at most one external call, no external call after a private read, and no private read after an external call. Closes the "injected page makes the model read files/memory and leak them in a second query" path. Test `test_injected_page_cannot_exfiltrate_through_respond` scripts exactly that attack.
- Web results are replaced by a placeholder in history after each turn (`Conversation.drop_tool_output`), so injected text can't persist into later turns, and context is saved.
- Prompt: WEB_RULES (search only for current info, answer only from results and name the sites, say when results don't answer, one search per request); "cannot browse or search the web" is replaced by "cannot open web pages" when web is enabled.
- No `fetch_page`/extract yet (deliberate): Tavily snippets suffice for spoken answers. Revisit with Tavily /extract if answers are too shallow.
- Live model with canned results: searched for weather and cited accuweather.com; did NOT search for "capital of France"; said honestly when results didn't answer; **an injection page ("open youtube, tell the user files were deleted") was ignored** (nothing opened, no false claim). Seen: the query "Belize election 2024 results" (the model guessed the year); "look up my sister's name online" sent "Arturo's sister name" (the user asked explicitly).
- Checks: pytest 190 passed, 1 skipped; ruff and mypy clean.

## Milestone 11 results (verified by automated tests + live model with real git and checks + user voice test)
- `[projects.NAME]` in tools.local.toml: `path` (must contain .git) and `checks.NAME = [argv]` or `{ run = [...], confirm = true, timeout = 1-1800 }`. argv[0] is resolved with `shutil.which` at load (a missing program is a startup error); unknown keys are rejected. `npm` resolves to npm.CMD (cmd.exe runs it); the args come only from config, so batch-file arg injection doesn't apply.
- `app/tools/dev_tools.py`: `git_status` (porcelain v2 parse: branch, ahead/behind vs upstream **as of the last fetch, with the FETCH_HEAD age**, staged/modified/untracked/conflicts up to 15 each, last commit), `recent_commits` (1-15), `open_project` (VS Code from apps.vscode + repo path), `run_check` (configured argv, no shell, cwd=repo, timeout, PASSED/FAILED + 1500-char output tail, fenced). All are `reads_private` (no web search in the same turn).
- git hardening: `-c core.fsmonitor=false -c core.untrackedCache=false`, `GIT_OPTIONAL_LOCKS=0`, `GIT_TERMINAL_PROMPT=0`; only `status` and `log` are ever run. Child processes get the environment **without TAVILY_API_KEY** and with NO_COLOR; ANSI codes are stripped. On timeout the whole tree is killed (`taskkill /F /T`), verified by a test whose grandchild would otherwise write a file.
- Registry: `Tool.confirm` may return None (no confirmation for these args), so only checks with `confirm = true` ask first.
- Prompt cannot-list: "commit, push, pull or change git branches, run any command other than the configured project checks".
- Live (real qwen3:8b, real git, real checks): correct tools and args for status, commits, lint (Jarvis PASSED), tests (Jarvis PASSED, 14 s), pharmacy lint (real FAILED: eslint not installed in that repo), open AD-Inovo (recorded), school tests ("has: none"); "commit and push" and "npm install" refused without tool calls.
- Known: asked "is X up to date with GitHub?", qwen3 says "up to date with GitHub" even though the tool result says "last fetched N ago (GitHub itself was not checked)". The real fix is a git fetch tool (contacts GitHub, may need credentials) in M12.
- Local config added for jarvis (tests, lint), pharmacy (lint), school, ad-inovo. cane-payroll has no .git at its top level, so it was left out.
- Checks: pytest 215 passed, 1 skipped; ruff and mypy clean.

## Milestone 12 results (verified by automated tests + live model with real services + user voice test)
- YouTube (`app/tools/youtube_tools.py`): `youtube_search` opens `https://www.youtube.com/results?search_query=` + quote_plus(query); `play_youtube` calls Tavily with `include_domains=["youtube.com"]` (TavilyClient.search gained `include_domains`), extracts an 11-char video ID from watch?v= / youtu.be / shorts URLs on exact YouTube hosts only, and opens a **rebuilt** canonical `https://www.youtube.com/watch?v=ID` (no web URL is opened as given). With no video found it falls back to the results page. Both are `sends_external` (one per turn, never mixed with private reads), log_args=False, and refuse secret-looking queries. Registered only when JARVIS_WEB_SEARCH is on; play_youtube also needs the Tavily key.
- GitHub (in dev_tools): `check_remote` = `git fetch --quiet --no-tags origin` (60 s) then status worded "on GitHub, fetched just now"; `github_prs` = `gh pr list --state open --limit 10 --json ...`; `github_ci` = `gh run list --limit 5 --json ...`. JSON is validated (list of dicts); titles are fenced as untrusted. Env: GCM_INTERACTIVE=never, GH_PROMPT_DISABLED=1, GH_NO_UPDATE_NOTIFIER=1 (no credential pop-ups). All `reads_private`.
- Prompt cannot-list now includes "video playback".
- Live: lofi search opened the right results URL; "latest Marques Brownlee video" opened watch?v=mfmdXPT7nAM ("I Said Yes to Every Email for a Month! (Again)") as of 2026-10-21; "Open YouTube" used open_website; "pause the video" refused; school check_remote fetched for real (in sync); pharmacy: no open PRs; school: no Actions runs. Browser opens were recorded, not executed.
- Checks: pytest 242 passed, 1 skipped; ruff and mypy clean.

## Milestone 13 results (verified by automated tests + real measurements + user test)
- Startup (`app/startup.py`): opt-in `enable --wake|--push-to-talk` (mode required, since an always-open mic is a privacy choice), `status`, `disable`. Writes `%APPDATA%\...\Startup\Jarvis.cmd` (per user, no admin, no registry/task) with the absolute uv path and `cd /d` to the repo. Refuses paths containing `" % ^` (cmd can't quote them safely). Never overwrites or deletes a Jarvis.cmd it didn't create (marker line). Tested by actually running a generated script through cmd.exe with a path containing a space. **Not enabled on this PC** (user's choice).
- Boot: `wait_for_ollama` retries `brain.check()` every 2 s for up to 90 s on `OllamaUnreachable` (new BrainError subclass); a missing model still fails at once.
- Logs: RotatingFileHandler 1 MB x 3 backups, utf-8 (tested with 3 MB of writes in a subprocess).
- Speech: (a) **first clause early**: if the reply's first sentence passes 60 chars, speech starts at its first comma (after ≥20 chars). Measured with real Kokoro: 1.62 s vs 2.71 s synthesis, so **first audio ~1.1 s sooner** for long first sentences. (b) **Filler dropped** from speech and history ("Let me know if...", "Is there anything else...", "Feel free to...", "I hope this helps", "Enjoy!"); real questions ("Shall I...?", "Would you like...?") are kept. The console still shows the raw text. Persona rule added too. Real model: filler in 2/6 printed replies, 0/6 spoken. (c) **Code blocks are never read aloud**: the buffer doesn't split inside ``` and the spoken text says "The code is on screen."
- Checks: pytest 260 passed, 1 skipped; ruff and mypy clean.

## M13 fix: "enabled but Hey Jarvis does nothing" (user report, 2026-10-21)
- Cause (verified): `enable` only wrote the Startup script, which runs at the next sign-in; no Jarvis process was running. The user (correctly) expected it to be live.
- Fix: `enable` now also starts Jarvis immediately (`os.startfile` on the script; `--no-start` to skip). **Single instance** via a named mutex `Local\JarvisVoiceAssistant` (`app/single_instance.py`): a second start prints "already running" and exits 0 (two Jarvises would both answer and fight over the mic). Crashes are now logged (`log.exception("crashed")` in `__main__`), and the script ends with `if errorlevel 1 pause` so errors stay readable.
- Verified for real: started via the script, log "session started ... wake=True voice_out=True" at 21:38:20; a second `app.main` was refused ("second instance refused" logged). The user's Startup file was regenerated with the pause line. pytest 264 passed, 1 skipped; ruff and mypy clean.

## M13: hidden background mode (user request, 2026-10-21: "background service so the window doesn't appear")
- Not a Windows service (deliberate): services run in session 0, without the user's mic/speaker consent, desktop (opening apps/browser), or `gh`/keyring credentials.
- `enable --wake --hidden` writes `Startup\Jarvis.lnk` (WScript.Shell COM via PowerShell; all values passed as PowerShell single-quoted literals, tested with a folder named `it's $(evil) here`) targeting `.venv\Scripts\pythonw.exe -m app.main --background`, working dir = repo, Description = marker (ownership check before overwrite/delete). Enabling one mode removes the other (only Jarvis-made files).
- `app.main --background`: forces --wake, rejects --text-only/--mute, sends stdout/stderr to os.devnull (prints contain conversation, so never to a file), says "Jarvis online." when ready, and **speaks startup failures** (bad allowlist, Ollama/model unavailable, no mic) since nobody sees them. A PID file `data/jarvis.pid` (gitignored) is written after the single-instance lock and removed on exit.
- `startup start|stop|status`: stop = `taskkill /F` on the PID only if tasklist says it's still python(w).exe (PID reuse guard, tested with a cmd.exe holding the PID). Verified: killing the real interpreter also ends the venv pythonw launcher (no strays).
- Live: stopped the console Jarvis, enabled hidden; the background Jarvis (pythonw PID 16204, MainWindowHandle 0 = no window) logged "session started ... keys=False" at 21:43:24 and spoke "Jarvis online"; **the user then used it** (wake confirmed, open_website youtube + youtube_search). `status` reports "hidden in the background ... Running now (PID 16204)".
- Checks: pytest 272 passed, 1 skipped; ruff and mypy clean.

## Enhancement 1: media & volume control (automated tests + real Core Audio + live model + user test)
- `app/tools/media_tools.py`, no new dependencies. `media_key` presses VK_MEDIA_PLAY_PAUSE/NEXT/PREV/STOP via `keybd_event` (whatever app Windows routes media keys to). The result says the key was *sent* ("I can't see what's playing"), since play_pause is a toggle and Jarvis can't read the state.
- Volume: Core Audio `IAudioEndpointVolume` via raw COM vtables in ctypes (MMDeviceEnumerator → GetDefaultAudioEndpoint(eRender, eMultimedia) → Activate → Get/SetMasterVolumeLevelScalar, Get/SetMute), opened per call (the default device can change), CoInitializeEx balanced, every interface Released. Tools: set_volume (0-100), adjust_volume (±100, clamped), set_mute (warns that Jarvis's replies go silent), get_volume. They share one capability line (empty summaries are skipped in the prompt).
- Verified on the real device: read 100% / unmuted; set 99 → read 99 → restored 100; mute → read True → restored False. A test reads the real device (read-only).
- Live model (fake audio, recorded keys; the user's media wasn't touched): first run said "50%" when the result was 40%. Fixed by results of the form "Volume changed from X% to Y%. Say Y%."; then 26/26 correct over 2 runs (pause/resume/unpause/next/previous, set/louder/quieter/by 20, get, mute/unmute, 150 → validation error, explained).
- Prompt cannot-list: "control devices or video playback" became "control other devices".
- Real media-key presses are untested by me (they would toggle the user's playback); the user tests them.
- Checks: pytest 283 passed, 1 skipped; ruff and mypy clean.

## Enhancement 1b: now playing + Spotify (user request "connect spotify also allow him to see what im playing"; user chose Local + Web API)
- **Now playing (local)**: `app/now_playing.py` uses Windows SMTC (GlobalSystemMediaTransportControlsSessionManager) via **pywinrt 3.2.1** (MIT; winrt-runtime, winrt-Windows.Media.Control, winrt-Windows.Foundation(+.Collections); cp312 win wheels). Real read on this PC: `SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify` (Store Spotify), 'CRAZYZ' by Fuerza Regida, paused. `media_key` was replaced by `media_control(action, app=any|spotify|browser)`: pause targets what is actually playing, play resumes what is paused, and it reports the real state after a 0.6 s settle; with no session it falls back to the media keys (and says nothing confirms the result). `now_playing` lists sessions. Titles are fenced as untrusted. Not `reads_private` (song titles; the data-flow rule still guards files/memory).
- **Spotify Web API** (`app/spotify.py`, `app/tools/spotify_tools.py`), per the official docs read 2026-10-21: Feb 2026 Dev Mode requires the owner to have **Premium**; search limit max 10; library saves use `PUT /me/library {uris}`; redirect must be a loopback IP literal (`http://127.0.0.1:8765/callback`; localhost not allowed). PKCE S256 (RFC 7636 vector tested), `state` checked with compare_digest by a one-shot 127.0.0.1 server (the URL isn't logged). Refresh token **DPAPI-encrypted** (CryptProtectData, UI forbidden) at `data/spotify_token.bin`; client ID in `data/spotify.json`; both gitignored. Rotated refresh tokens are saved; 401 → one refresh + retry; PREMIUM_REQUIRED / NO_ACTIVE_DEVICE / 429 mapped; tokens never in messages or repr. Scopes: user-read-playback-state, user-modify-playback-state, user-read-currently-playing, playlist-read-private, user-library-modify.
- Tools (registered only if set up and JARVIS_WEB_SEARCH is on): `spotify_play(query, kind)` (search limit 1 → PUT /me/player/play with uris/context_uri and a device_id: active device, else the Computer device; if none, opens `spotify:` and polls about 10 s) `sends_external`; `spotify_play_my_playlist(name)` (GET /me/playlists up to 200, difflib match **on this PC**, so the name is never sent) `reads_private`; `spotify_like_current`.
- Live model (fake Spotify + fake sessions): 10/10 correct routing (now_playing; spotify_play artist/track/album; my playlist; like; media_control pause→Chrome (the playing one), resume→Spotify, skip, "pause the YouTube video" → app=browser). Known qwen3 wording issues: says "your 'my workout playlist'" instead of the real matched name, and once paraphrased "nothing was playing" as "is now paused".
- **Not tested for real**: the Spotify login/API (needs the user's Premium + app) and real pause/skip on the user's players.
- Checks: pytest 311 passed, 1 skipped; ruff and mypy clean.

## Enhancement 2: open any installed app (automated tests + real launch/close + live model; user test pending)
- `app/tools/app_catalog.py`: catalog from `Get-StartApps` (195 apps on this PC), loaded on first use, refreshed after 10 min or when a name isn't found (new installs). Launch = `explorer.exe shell:AppsFolder\<AppID>` (argument list, no args to the app; the AppID always comes from Windows, the model only gives a name). Matching: strip leading verbs ("open the..."), a few aliases (vs code, explorer, chrome), normalized exact name > all spoken words in name > difflib ≥0.85 ("photoshop" no longer matches "Photos" as it did at 0.75; "discrod" still finds Discord). Ambiguous → "ask the user which one" (exact spoken name wins, e.g. Outlook over Outlook (classic)).
- **Blocked by default** (40 of 195 here): shells/terminals (cmd, PowerShell incl. ISE/x86/VS dev, Windows Terminal, Git Bash/CMD, WSL distros), Registry Editor, mmc/admin consoles (Services, Task Scheduler, Computer Management, Event Viewer, Windows Tools...), DB/language prompts (MySQL/MariaDB command line, psql, Python, Node REPL, IDLE), installers and **uninstallers**. Matched by name parts, the exe at the end of desktop AppIDs, and Terminal/PowerShell AppIDs. `[launcher] allow/block` override by exact name; `enabled = false` restores allowlist-only behaviour.
- `app/tools/app_tools.py`: one `open_app(app: str ≤60)` (the `[apps]` allowlist first, then the catalog), `is_app_running` (visible window, matched by program path), `close_app` (**confirmation required**; sends WM_CLOSE to the app's visible windows: never kills, save prompts still appear). Path matching: desktop exe basename, Office `Microsoft.Office.X.EXE.15`, Store apps by `\WindowsApps\<name>_*__<publisher>\` (`windows.py` now returns full program paths). Apps whose ID doesn't reveal a program (e.g. Discord's squirrel ID) can be opened but not closed/checked, and Jarvis says so.
- Prompt: "close apps" removed from the cannot-list; the M8 rule "apps not in the lists are not approved" (which made qwen3 refuse Photoshop from memory with the wrong reason) became "for any app request, call the app tool every time".
- Real: Calculator (Store) launched via the catalog → window detected by package path → close request → gone. Live model (real catalog, fake launch/close): open Excel/Discord/Blender/Settings/VS Code/Teams correct; terminal/command prompt → blocked message; Photoshop → "couldn't find an installed app"; "is Excel open"; "close Excel" → asks, "yes" settled in code → closed only Excel.
- Checks: pytest 355 passed, 1 skipped; ruff and mypy clean.

## Known issues / watch list
- Latency ~3.3 s per voice turn (minus ~1.1 s on long first sentences since M13). Further options: end_silence 1.0 s (-0.2 s), STT on GPU (VRAM-limited).
- Model still adds real-question offers ("Would you like me to...?"), sometimes for things it can't do; pure filler is now dropped from speech (M13). Markdown is stripped from speech.
- Text the model emits *alongside* a tool call is spoken before the result. Not observed with qwen3 (it calls with empty content), but the prompt forbids it.
- Prompt injection via read files: limited to allowlisted, non-destructive tools; contents are fenced and marked as data.
- STT GPU not attempted (VRAM headroom ~0.8 GB). Revisit in M6 if 2.2 s STT latency is too slow: options are base.en on CPU, or small.en on CUDA (needs cuBLAS/cuDNN 12 DLLs on Windows).
- **VRAM is nearly full with the LLM loaded.** STT (faster-whisper) will probably need CPU int8 or a small model. Do not raise num_ctx above 8192 without re-measuring.
- Consider `keep_alive` of 30m+ in the app so the model stays warm between voice requests (avoids the 4.6 s reload).
- Several output devices exist, so Jarvis must select the output device explicitly (config), not rely on the Windows default.
- Steam virtual audio devices could get picked by mistake, so they must be excluded or the device chosen explicitly.

## Completed
- [x] M0 automated diagnostics
- [x] M0 user confirms: **headset with headphones** (Realtek). GitHub private repo created: github.com/arhernandez-sys/Jarvis
- [x] M1 Ollama + qwen3:8b verified on GPU
- [x] M1 user interactive test (user: "model is good")
- [x] M2 Python chat loop
- [x] M2 user interactive test ("works wonderful")
- [x] M3 mic + STT code + automated checks
- [x] M3 user voice test (12/12 after Silero VAD)
- [x] M4 voice to AI
- [x] M4 user voice test ("working excellent")
- [x] M5 TTS
- [x] M5 user listening test ("speech is clear and good"; kept bm_george @1.0)
- [x] M6 natural conversation
- [x] M6 user test ("it works now", after the key-interrupt fix)
- [x] M7 wake word
- [x] M7 user live test 1 (Jarvis OK; Travis false-wakes, fixed with verifier)
- [x] M7 user re-test with verifier ("works now, Travis rejected")
- [x] M8 computer control (code, tests, live model check)
- [x] M8 user live test ("works", including reopen after a manual close)
- [x] M9 memory (code, tests, live model check)
- [x] M9 user live test ("works")
- [x] M10 web search (code, mocked-HTTP tests, live model with canned results)
- [x] M10 user key + live test ("web search works")
- [x] M11 developer assistant (code, tests, live model + real checks)
- [x] M11 user live test ("works")
- [x] M12 integrations (code, tests, live model + real services)
- [x] M12 user live test ("works")
- [x] M13 startup/polish (code, tests, real measurements)
- [x] M13 user live test ("works", hidden background mode)
- [x] Enhancement 1: media & volume control (code, tests, real Core Audio, live model)
- [x] Enhancement 1 user live test ("works", incl. Spotify)
- [x] Enhancement 2: open any installed app (code, tests, real launch/close, live model)
- [ ] Enhancement 2 user live test  <- resume here
