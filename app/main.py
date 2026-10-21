"""Jarvis chat loop: push-to-talk voice or typed input.

Run with:  uv run python -m app.main [--text-only]
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from collections.abc import Callable

from app.brain import Brain, BrainError
from app.config import Settings
from app.conversation import Conversation

HELP = (
    "Press Enter on an empty line to speak, or type a message. "
    "Commands: /reset (forget this session), /help, /exit. Ctrl+C also exits."
)
TEXT_HELP = "Type a message. Commands: /reset, /help, /exit. Ctrl+C also exits."
EXIT_COMMANDS = {"/exit", "/quit", "exit", "quit"}

# Returns the recognized text, or None if nothing usable was heard.
Listener = Callable[[], str | None]

log = logging.getLogger("jarvis")


def setup_logging(settings: Settings) -> None:
    # Logs record events, errors and timings only, never conversation content.
    settings.log_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=settings.log_dir / "jarvis.log",
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("faster_whisper").setLevel(logging.WARNING)


def chat_once(brain: Brain, conversation: Conversation, text: str) -> bool:
    """Send one user message and stream the reply. Returns False if the call failed."""
    conversation.add_user(text)
    print("Jarvis: ", end="", flush=True)
    parts: list[str] = []
    t0 = time.perf_counter()
    first_token_s: float | None = None
    try:
        for chunk in brain.stream_reply(conversation):
            if first_token_s is None:
                first_token_s = time.perf_counter() - t0
            parts.append(chunk)
            print(chunk, end="", flush=True)
    except BrainError as exc:
        print(f"\n[error] {exc}")
        conversation.discard_last_user()
        return False
    except KeyboardInterrupt:
        print("\n[interrupted]")
    print()
    if first_token_s is not None:
        log.info("reply first_token=%.2fs total=%.2fs", first_token_s, time.perf_counter() - t0)
    reply = "".join(parts).strip()
    if reply:
        conversation.add_assistant(reply)
    else:
        conversation.discard_last_user()
    return True


def voice_turn(listen: Listener, brain: Brain, conversation: Conversation) -> bool:
    """One push-to-talk turn. Returns True if a message was sent to the model."""
    text = listen()
    if not text:
        return False
    print(f"You (voice): {text}")
    return chat_once(brain, conversation, text)


def build_listener(settings: Settings) -> Listener:
    """Load the mic and Whisper. Raises VoiceInputError if audio isn't usable."""
    # Imported here so --text-only starts fast and works even if audio deps break.
    from app.voice_input import VoiceInputError, microphone_from_settings, transcriber_from_settings

    print(f"Loading speech recognition ({settings.stt_model} on {settings.stt_device})...")
    stt = transcriber_from_settings(settings)
    mic = microphone_from_settings(settings)

    def listen() -> str | None:
        try:
            rec = mic.record_utterance(lambda: print("Listening...", flush=True))
        except VoiceInputError as exc:
            print(f"[mic error] {exc}")
            return None
        if rec is None:
            print("[didn't hear anything]")
            return None
        print("Transcribing...", end="\r", flush=True)
        t = stt.transcribe(rec.audio)
        print(f"[heard {t.audio_s:.1f}s, transcribed in {t.elapsed_s:.1f}s]")
        log.info("stt audio=%.1fs elapsed=%.2fs", t.audio_s, t.elapsed_s)
        if not t.text:
            print("[couldn't make out any words, please try again]")
            return None
        return t.text

    return listen


def run(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Jarvis")
    parser.add_argument("--text-only", action="store_true", help="disable the microphone")
    args = parser.parse_args(argv)

    settings = Settings.from_env()
    setup_logging(settings)
    brain = Brain(settings)
    try:
        brain.check()
        print(f"Loading {settings.model} into memory...")
        brain.warmup()
    except BrainError as exc:
        print(f"[error] {exc}")
        log.error("startup check failed")
        return 1

    listen: Listener | None = None
    if not args.text_only:
        try:
            listen = build_listener(settings)
        except Exception as exc:  # any audio failure should degrade to text, not crash
            print(f"[warning] Voice input unavailable ({exc}). Continuing in text-only mode.")
            log.warning("voice input unavailable: %s", type(exc).__name__)

    conversation = Conversation(max_turns=settings.max_history_turns)
    log.info(
        "session started model=%s num_ctx=%s voice=%s",
        settings.model,
        settings.num_ctx,
        listen is not None,
    )
    print(f"\nJARVIS online ({settings.model}). {HELP if listen else TEXT_HELP}\n")

    while True:
        try:
            # Strip a byte-order mark too: PowerShell prepends one to piped input.
            text = input("You: ").strip().lstrip("﻿").strip()
        except (KeyboardInterrupt, EOFError):
            print()
            break
        lowered = text.lower()
        if not text:
            if listen:
                try:
                    voice_turn(listen, brain, conversation)
                except KeyboardInterrupt:
                    print("\n[cancelled]")
            continue
        if lowered in EXIT_COMMANDS:
            break
        if lowered == "/help":
            print(HELP if listen else TEXT_HELP)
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
