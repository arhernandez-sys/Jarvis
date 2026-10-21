# Jarvis — Progress & Handoff

> Resume file. Any new session (human or Claude) should read this first and continue from **Next action**.
> Update this file at the end of every step.

## Current milestone
**Milestone 2 (Python text chat): DONE (2026-10-20). Awaiting the user's own interactive test before M3.**

## Next action
1. User runs `uv run python -m app.main` in the repo and chats for several turns.
2. Milestone 3: mic + STT. Plan: `sounddevice` for capture (select the Realtek headset mic explicitly, 16 kHz mono), record and play back a sample, then `faster-whisper` (CPU int8 first because VRAM is nearly full; measure GPU later). Verify Python 3.12 wheels for ctranslate2 first.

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

## Known issues / watch list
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
- [ ] M2 user interactive test
- [ ] M3 mic + STT
