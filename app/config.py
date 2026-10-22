"""Runtime configuration, read from environment variables with safe defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number, got {raw!r}") from exc


def _env_bool(name: str, default: bool) -> bool:
    raw = (os.environ.get(name) or "").strip().lower()
    if raw == "":
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"{name} must be true/false, got {raw!r}")


@dataclass(frozen=True)
class Settings:
    ollama_host: str = "http://127.0.0.1:11434"
    model: str = "qwen3:8b"
    # 8192 measured to fit 100% on the RTX 3070 alongside the desktop (see PROGRESS.md).
    num_ctx: int = 8192
    # Keep the model warm between requests to avoid the ~5 s reload.
    keep_alive: str = "30m"
    # 0.4 rather than 0.6: fewer invented capabilities in testing, still natural phrasing.
    temperature: float = 0.4
    # Hard cap on reply length (tokens) so a spoken answer can't turn into a monologue.
    max_reply_tokens: int = 300
    # Number of user/assistant exchanges kept in the prompt (system prompt is always kept).
    max_history_turns: int = 20
    log_dir: Path = PROJECT_ROOT / "logs"
    # Apps, websites and folders the tools may touch (copy tools.example.toml). Missing
    # file = only the date/time tool is available.
    tools_config: Path = PROJECT_ROOT / "tools.local.toml"
    # Long-term memory (facts the user asked Jarvis to remember). data/ is gitignored.
    memory_db: Path = PROJECT_ROOT / "data" / "jarvis.db"
    # Web search (Tavily; key in TAVILY_API_KEY). Off = Jarvis never contacts the internet.
    web_search: bool = True

    # Speech recognition. CPU int8 by default: the LLM leaves only ~0.8 GB VRAM free.
    # base.en measured 0.69 s/clip vs small.en 2.27 s with equal accuracy on test phrases;
    # set JARVIS_STT_MODEL=small.en if recognition of your voice gets worse.
    stt_model: str = "base.en"
    stt_cpu_threads: int = 8  # physical cores on the 3700X
    stt_device: str = "cpu"
    stt_compute_type: str = "int8"
    # Words Whisper should be biased toward (names it would otherwise mishear).
    stt_hotwords: str = "Jarvis, Cane Pay, Belize"
    # Substring of the input device name; empty string means the Windows default.
    input_device: str = "Realtek"
    # Silero VAD speech probability needed to start recording (0-1). Lower = more sensitive.
    vad_threshold: float = 0.5
    # Pause length that ends an utterance. Raise it if Jarvis cuts you off mid-sentence.
    end_silence_s: float = 1.2

    # Text-to-speech (Kokoro, CPU). fp32 model: the int8 one measured ~6x slower on the 3700X.
    models_dir: Path = PROJECT_ROOT / "models"
    tts_voice: str = "bm_george"
    tts_speed: float = 1.0  # 0.5-2.0
    tts_lang: str = "en-gb"
    # Substring of the output device name; empty string means the Windows default.
    output_device: str = ""

    # Wake word (opt-in with --wake). 0.7 rejected "Hey Travis" (0.59) in testing while
    # "Hey Jarvis" scored ~0.99. Tune with: uv run python -m app.wake_word
    wake_model: str = "hey_jarvis_v0.1"
    wake_threshold: float = 0.7
    # Re-check each wake with Whisper so rhymes ("Hey Travis") don't wake Jarvis.
    wake_verify: bool = True

    @classmethod
    def from_env(cls) -> Settings:
        defaults = cls()
        return cls(
            ollama_host=os.environ.get("OLLAMA_HOST_URL", defaults.ollama_host),
            model=os.environ.get("JARVIS_MODEL", defaults.model),
            num_ctx=_env_int("JARVIS_NUM_CTX", defaults.num_ctx),
            keep_alive=os.environ.get("JARVIS_KEEP_ALIVE", defaults.keep_alive),
            max_reply_tokens=_env_int("JARVIS_MAX_REPLY_TOKENS", defaults.max_reply_tokens),
            max_history_turns=_env_int("JARVIS_MAX_HISTORY_TURNS", defaults.max_history_turns),
            tools_config=Path(os.environ.get("JARVIS_TOOLS_CONFIG", defaults.tools_config)),
            memory_db=Path(os.environ.get("JARVIS_MEMORY_DB", defaults.memory_db)),
            web_search=_env_bool("JARVIS_WEB_SEARCH", defaults.web_search),
            stt_model=os.environ.get("JARVIS_STT_MODEL", defaults.stt_model),
            stt_device=os.environ.get("JARVIS_STT_DEVICE", defaults.stt_device),
            stt_compute_type=os.environ.get("JARVIS_STT_COMPUTE_TYPE", defaults.stt_compute_type),
            stt_hotwords=os.environ.get("JARVIS_STT_HOTWORDS", defaults.stt_hotwords),
            stt_cpu_threads=_env_int("JARVIS_STT_CPU_THREADS", defaults.stt_cpu_threads),
            input_device=os.environ.get("JARVIS_INPUT_DEVICE", defaults.input_device),
            vad_threshold=_env_float("JARVIS_VAD_THRESHOLD", defaults.vad_threshold),
            end_silence_s=_env_float("JARVIS_END_SILENCE_S", defaults.end_silence_s),
            tts_voice=os.environ.get("JARVIS_TTS_VOICE", defaults.tts_voice),
            tts_speed=_env_float("JARVIS_TTS_SPEED", defaults.tts_speed),
            tts_lang=os.environ.get("JARVIS_TTS_LANG", defaults.tts_lang),
            output_device=os.environ.get("JARVIS_OUTPUT_DEVICE", defaults.output_device),
            wake_model=os.environ.get("JARVIS_WAKE_MODEL", defaults.wake_model),
            wake_threshold=_env_float("JARVIS_WAKE_THRESHOLD", defaults.wake_threshold),
            wake_verify=_env_bool("JARVIS_WAKE_VERIFY", defaults.wake_verify),
        )
