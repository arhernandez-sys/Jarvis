# Jarvis — Progress & Handoff

> Resume file. Any new session (human or Claude) should read this first and continue from **Next action**.
> Update this file at the end of every step.

## Current milestone
**Milestone 0 — Environment assessment.** Automated checks are done. Waiting on the user to confirm the microphone and output device.

## Next action
1. User confirms: which mic (Realtek jack mic / headset / USB) and whether they use **headphones** (strongly preferred, so Jarvis can't hear itself).
2. Then Milestone 1: install Ollama (`winget install Ollama.Ollama`), pull ONE model, verify GPU offload.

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

## Known issues / watch list
- Several output devices exist, so Jarvis must select the output device explicitly (config), not rely on the Windows default.
- Steam virtual audio devices could get picked by mistake, so they must be excluded or the device chosen explicitly.

## Completed
- [x] M0 automated diagnostics
- [ ] M0 user confirms mic/headphones
- [ ] M1 Ollama + model
