# Jarvis — Progress & Handoff

> Resume file. Any new session (human or Claude) should read this first and continue from **Next action**.
> Update this file at the end of every step.

## Current milestone
**Milestone 3 (mic + STT): v2 endpointing (Silero VAD) done. Awaiting the user's re-test.** First user test with energy VAD: 8/12 good (cut off too soon or didn't hear).

## Next action
1. User re-runs `uv run python -m app.voice_input --playback` (12 tries) and reports the success count plus `speech level` values. Tuning: `JARVIS_END_SILENCE_S` (cut off: raise to 1.5), `JARVIS_VAD_THRESHOLD` (not heard: lower to 0.35). A speech level <0.02 means raise the mic gain in Windows.
2. Milestone 4: wire Microphone + Transcriber into app/main.py (push-to-talk: Enter to speak, typed input still allowed), show the transcript, send it to Brain.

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

## Known issues / watch list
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
- [ ] M3 user voice test
- [ ] M4 voice to AI
