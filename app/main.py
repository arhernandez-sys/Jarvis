"""Jarvis text chat loop (Milestone 2). Run with: uv run python -m app.main"""

from __future__ import annotations

import logging
import sys

from app.brain import Brain, BrainError
from app.config import Settings
from app.conversation import Conversation

HELP = "Commands: /reset (forget this session), /help, /exit. Ctrl+C also exits."
EXIT_COMMANDS = {"/exit", "/quit", "exit", "quit"}


def setup_logging(settings: Settings) -> None:
    # Logs record events and errors only, never conversation content.
    settings.log_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=settings.log_dir / "jarvis.log",
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)


def chat_once(brain: Brain, conversation: Conversation, text: str) -> bool:
    """Send one user message and stream the reply. Returns False if the call failed."""
    conversation.add_user(text)
    print("Jarvis: ", end="", flush=True)
    parts: list[str] = []
    try:
        for chunk in brain.stream_reply(conversation):
            parts.append(chunk)
            print(chunk, end="", flush=True)
    except BrainError as exc:
        print(f"\n[error] {exc}")
        conversation.discard_last_user()
        return False
    except KeyboardInterrupt:
        print("\n[interrupted]")
    print()
    reply = "".join(parts).strip()
    if reply:
        conversation.add_assistant(reply)
    else:
        conversation.discard_last_user()
    return True


def run() -> int:
    settings = Settings.from_env()
    setup_logging(settings)
    log = logging.getLogger("jarvis")
    brain = Brain(settings)
    try:
        brain.check()
    except BrainError as exc:
        print(f"[error] {exc}")
        log.error("startup check failed")
        return 1

    conversation = Conversation(max_turns=settings.max_history_turns)
    log.info("session started model=%s num_ctx=%s", settings.model, settings.num_ctx)
    print(f"JARVIS online ({settings.model}). {HELP}\n")

    while True:
        try:
            text = input("You: ").strip()
        except (KeyboardInterrupt, EOFError):
            print()
            break
        if not text:
            continue
        lowered = text.lower()
        if lowered in EXIT_COMMANDS:
            break
        if lowered == "/help":
            print(HELP)
            continue
        if lowered == "/reset":
            conversation.reset()
            print("[session history cleared]")
            continue
        chat_once(brain, conversation, text)

    print("Jarvis: Goodbye, sir.")
    log.info("session ended turns=%s", conversation.turn_count)
    return 0


if __name__ == "__main__":
    sys.exit(run())
