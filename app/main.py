"""Jarvis chat loop: push-to-talk voice or typed input, spoken replies.

Run with:  uv run python -m app.main [--text-only] [--mute]
"""

from __future__ import annotations

import argparse
import logging
import sys
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from types import TracebackType
from typing import Protocol

from app.brain import Brain, BrainError
from app.config import Settings
from app.conversation import Conversation
from app.speech_text import sentences_from_chunks

HELP = (
    "Press Enter on an empty line to speak, or type a message. While Jarvis is talking: "
    "Enter interrupts and listens, Esc just stops it. Commands: /reset, /help, /exit."
)
TEXT_HELP = "Type a message. Commands: /reset, /help, /exit. Ctrl+C also exits."
EXIT_COMMANDS = {"/exit", "/quit", "exit", "quit"}
BOM = "\N{ZERO WIDTH NO-BREAK SPACE}"  # PowerShell prepends this to piped input

# Returns the recognized text, or None if nothing usable was heard.
Listener = Callable[[], str | None]

log = logging.getLogger("jarvis")


class SpeechOut(Protocol):
    def say_stream(self, sentences: Iterable[str]) -> bool: ...
    def stop(self) -> None: ...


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


def status(text: str) -> None:
    """Show a transient state line (overwritten by whatever prints next)."""
    print(f"\r{text:<24}", end="\r", flush=True)


class KeyWatcher:
    """While active, Enter or Esc stops speech (Windows console only; no-op otherwise).

    Enter also requests a new voice turn, so the user can cut Jarvis off and talk.
    """

    def __init__(self, speech: SpeechOut | None) -> None:
        self._speech = speech
        self._done = threading.Event()
        self.listen_requested = False
        self._thread: threading.Thread | None = None

    def __enter__(self) -> KeyWatcher:
        if self._speech and sys.platform == "win32" and sys.stdin.isatty():
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._done.set()
        if self._thread:
            self._thread.join(timeout=0.5)

    def _run(self) -> None:
        import msvcrt

        while not self._done.is_set():
            if msvcrt.kbhit():
                key = msvcrt.getwch()
                if key in ("\r", "\n", "\x1b") and self._speech:
                    self.listen_requested = key != "\x1b"
                    self._speech.stop()
                    return
            time.sleep(0.03)


def respond(
    brain: Brain, conversation: Conversation, text: str, speech: SpeechOut | None = None
) -> str | None:
    """Stream the reply to text, printing it and speaking each sentence as it completes.

    Returns the reply (possibly partial if interrupted), or None if the model call failed.
    """
    conversation.add_user(text)
    parts: list[str] = []
    t0 = time.perf_counter()

    def chunks() -> Iterator[str]:
        status("Thinking...")
        for i, chunk in enumerate(brain.stream_reply(conversation)):
            if i == 0:
                log.info("reply first_token=%.2fs", time.perf_counter() - t0)
                print(f"\r{'':<24}\rJarvis: ", end="", flush=True)
            parts.append(chunk)
            print(chunk, end="", flush=True)
            yield chunk

    try:
        if speech:
            if not speech.say_stream(sentences_from_chunks(chunks())):
                print(" [stopped]", end="")
        else:
            for _ in chunks():
                pass
    except BrainError as exc:
        print(f"\n[error] {exc}")
        conversation.discard_last_user()
        return None
    except KeyboardInterrupt:
        print(" [interrupted]", end="")
    except Exception as exc:  # speech failure must not lose the text reply
        print(f"\n[speech error] {exc}")
    print()
    reply = "".join(parts).strip()
    if reply:
        conversation.add_assistant(reply)
    else:
        conversation.discard_last_user()
    return reply


def voice_turn(
    listen: Listener, brain: Brain, conversation: Conversation, speech: SpeechOut | None = None
) -> str | None:
    """One push-to-talk turn. Returns the reply, or None if nothing was sent to the model."""
    text = listen()
    if not text:
        return None
    print(f"You (voice): {text}")
    return respond(brain, conversation, text, speech)


def build_listener(settings: Settings) -> Listener:
    """Load the mic and Whisper. Raises VoiceInputError if audio isn't usable."""
    # Imported here so --text-only starts fast and works even if audio deps break.
    from app.voice_input import VoiceInputError, microphone_from_settings, transcriber_from_settings

    print(f"Loading speech recognition ({settings.stt_model} on {settings.stt_device})...")
    stt = transcriber_from_settings(settings)
    mic = microphone_from_settings(settings)

    def listen() -> str | None:
        try:
            rec = mic.record_utterance(lambda: status("Listening..."))
        except VoiceInputError as exc:
            print(f"[mic error] {exc}")
            return None
        if rec is None:
            print("[didn't hear anything]")
            return None
        status("Transcribing...")
        t = stt.transcribe(rec.audio)
        log.info("stt audio=%.1fs elapsed=%.2fs", t.audio_s, t.elapsed_s)
        if not t.text:
            print("[couldn't make out any words, please try again]")
            return None
        return t.text

    return listen


def build_speech(settings: Settings) -> SpeechOut:
    """Load Kokoro TTS. Raises VoiceOutputError if speech output isn't usable."""
    from app.voice_output import speaker_from_settings

    print(f"Loading voice ({settings.tts_voice})...")
    speaker = speaker_from_settings(settings)
    speaker.synthesize("Ready.")  # first ONNX run is ~2x slower; pay that cost at startup
    return speaker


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
    speech: SpeechOut | None = None
    if not args.mute:
        try:
            speech = build_speech(settings)
        except Exception as exc:
            print(f"[warning] Voice output unavailable ({exc}). Replies will be text only.")
            log.warning("voice output unavailable: %s", type(exc).__name__)

    conversation = Conversation(max_turns=settings.max_history_turns)
    log.info(
        "session started model=%s stt=%s voice_in=%s voice_out=%s",
        settings.model,
        settings.stt_model,
        listen is not None,
        speech is not None,
    )
    print(f"\nJARVIS online ({settings.model}). {HELP if listen else TEXT_HELP}\n")

    listen_now = False  # set when the user interrupted speech with Enter
    while True:
        if listen_now and listen:
            text = ""
        else:
            try:
                text = input("You: ").strip().lstrip(BOM).strip()
            except (KeyboardInterrupt, EOFError):
                print()
                break
        listen_now = False
        lowered = text.lower()
        if lowered in EXIT_COMMANDS:
            break
        if lowered == "/help":
            print(HELP if listen else TEXT_HELP)
            continue
        if lowered == "/reset":
            conversation.reset()
            print("[session history cleared]")
            continue
        if not text and not listen:
            continue
        # Push-to-talk: the mic only opens after speech output has finished,
        # so Jarvis never transcribes its own voice.
        with KeyWatcher(speech) as keys:
            try:
                if text:
                    respond(brain, conversation, text, speech)
                elif listen:
                    voice_turn(listen, brain, conversation, speech)
            except KeyboardInterrupt:
                print("\n[cancelled]")
        listen_now = keys.listen_requested

    print("Jarvis: Goodbye, sir.")
    if speech:
        try:
            speech.say_stream(["Goodbye, sir."])
        except Exception:
            log.warning("goodbye speech failed")
    log.info("session ended turns=%s", conversation.turn_count)
    return 0


if __name__ == "__main__":
    sys.exit(run())
