"""Jarvis chat loop: push-to-talk voice or typed input, spoken replies.

Run with:  uv run python -m app.main [--text-only] [--mute]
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
    "Press Enter on an empty line to speak, or type a message. Ctrl+C while Jarvis is "
    "talking stops the speech. Commands: /reset (forget this session), /help, /exit."
)
TEXT_HELP = "Type a message. Commands: /reset, /help, /exit. Ctrl+C also exits."
EXIT_COMMANDS = {"/exit", "/quit", "exit", "quit"}

# Returns the recognized text, or None if nothing usable was heard.
Listener = Callable[[], str | None]
# Speaks text aloud, blocking until done.
Speak = Callable[[str], None]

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


def chat_once(brain: Brain, conversation: Conversation, text: str) -> str | None:
    """Send one user message and stream the reply. Returns the reply, or None on failure."""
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
        return None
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
    return reply


def respond(brain: Brain, conversation: Conversation, text: str, speak: Speak | None) -> str | None:
    """Get the reply to text and, if speech output is enabled, say it aloud."""
    reply = chat_once(brain, conversation, text)
    if reply and speak:
        speak(reply)
    return reply


def voice_turn(
    listen: Listener, brain: Brain, conversation: Conversation, speak: Speak | None = None
) -> str | None:
    """One push-to-talk turn. Returns the reply, or None if nothing was sent to the model."""
    text = listen()
    if not text:
        return None
    print(f"You (voice): {text}")
    return respond(brain, conversation, text, speak)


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


def build_speaker(settings: Settings) -> Speak:
    """Load Kokoro TTS. Raises VoiceOutputError if speech output isn't usable."""
    from app.voice_output import VoiceOutputError, speaker_from_settings

    print(f"Loading voice ({settings.tts_voice})...")
    speaker = speaker_from_settings(settings)
    speaker.synthesize("Ready.")  # first ONNX run is ~2x slower; pay that cost at startup

    def speak(text: str) -> None:
        try:
            if not speaker.say(text):
                print("[speech stopped]")
        except VoiceOutputError as exc:
            print(f"[speech error] {exc}")

    return speak


def run(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Jarvis")
    parser.add_argument("--text-only", action="store_true", help="disable the microphone")
    parser.add_argument("--mute", action="store_true", help="don't speak replies aloud")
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

    # Any audio failure should degrade to text, not crash.
    listen: Listener | None = None
    if not args.text_only:
        try:
            listen = build_listener(settings)
        except Exception as exc:
            print(f"[warning] Voice input unavailable ({exc}). Continuing with typed input.")
            log.warning("voice input unavailable: %s", type(exc).__name__)
    speak: Speak | None = None
    if not args.mute:
        try:
            speak = build_speaker(settings)
        except Exception as exc:
            print(f"[warning] Voice output unavailable ({exc}). Replies will be text only.")
            log.warning("voice output unavailable: %s", type(exc).__name__)

    conversation = Conversation(max_turns=settings.max_history_turns)
    log.info(
        "session started model=%s num_ctx=%s voice_in=%s voice_out=%s",
        settings.model,
        settings.num_ctx,
        listen is not None,
        speak is not None,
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
                    # Push-to-talk: the mic only opens after speech output has finished,
                    # so Jarvis never transcribes its own voice.
                    voice_turn(listen, brain, conversation, speak)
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
        respond(brain, conversation, text, speak)

    print("Jarvis: Goodbye, sir.")
    if speak:
        speak("Goodbye, sir.")
    log.info("session ended turns=%s", conversation.turn_count)
    return 0


if __name__ == "__main__":
    sys.exit(run())
