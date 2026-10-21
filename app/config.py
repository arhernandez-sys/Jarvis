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


@dataclass(frozen=True)
class Settings:
    ollama_host: str = "http://127.0.0.1:11434"
    model: str = "qwen3:8b"
    # 8192 measured to fit 100% on the RTX 3070 alongside the desktop (see PROGRESS.md).
    num_ctx: int = 8192
    # Keep the model warm between requests to avoid the ~5 s reload.
    keep_alive: str = "30m"
    temperature: float = 0.6
    # Number of user/assistant exchanges kept in the prompt (system prompt is always kept).
    max_history_turns: int = 20
    log_dir: Path = PROJECT_ROOT / "logs"

    @classmethod
    def from_env(cls) -> Settings:
        defaults = cls()
        return cls(
            ollama_host=os.environ.get("OLLAMA_HOST_URL", defaults.ollama_host),
            model=os.environ.get("JARVIS_MODEL", defaults.model),
            num_ctx=_env_int("JARVIS_NUM_CTX", defaults.num_ctx),
            keep_alive=os.environ.get("JARVIS_KEEP_ALIVE", defaults.keep_alive),
            max_history_turns=_env_int("JARVIS_MAX_HISTORY_TURNS", defaults.max_history_turns),
        )
