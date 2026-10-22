"""Jarvis chat loop: push-to-talk, wake word, or typed input, with spoken replies.

Run with:  uv run python -m app.main [--wake] [--text-only] [--mute]
"""

from __future__ import annotations

import argparse
import logging
import os
import re
import sqlite3
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from logging.handlers import RotatingFileHandler
from typing import Protocol

from app import single_instance
from app.brain import Brain, BrainError, OllamaUnreachable
from app.config import Settings
from app.console_keys import KeyWatcher, default_key_source
from app.conversation import Conversation, ToolCall, build_system_prompt
from app.memory import MemoryStore, prompt_section
from app.speech_text import sentences_from_chunks, strip_filler
from app.spotify import SpotifyClient
from app.spotify import Store as SpotifyStore
from app.startup import PID_FILE
from app.tools.app_catalog import AppCatalog
from app.tools.app_tools import build_app_tools
from app.tools.builtin import (
    AllowlistError,
    build_registry,
    launch_detached,
    load_allowlist,
    open_url,
    process_running,
)
from app.tools.dev_tools import build_dev_tools
from app.tools.media_tools import build_media_tools
from app.tools.memory_tools import build_memory_tools
from app.tools.registry import Registry
from app.tools.spotify_tools import build_spotify_tools
from app.tools.web_tools import WEB_TOOL, build_web_tools
from app.tools.youtube_tools import build_youtube_tools
from app.web import client_from_env

HELP = (
    "Press Enter on an empty line to speak, or type a message. While Jarvis is talking: "
    "Enter interrupts and listens, Esc just stops it. Commands: /reset, /help, /exit."
)
TEXT_HELP = "Type a message. Commands: /reset, /help, /exit. Ctrl+C also exits."
WAKE_HELP = (
    "Hands-free: say 'Hey Jarvis', wait for the chime (or keep talking), then speak. "
    "Say 'go to sleep' or press Ctrl+C to stop. Enter/Esc still interrupt speech."
)
PRIVACY = (
    "Privacy: the microphone stays open while waiting for the wake word. Audio is "
    "processed in memory on this PC and discarded; nothing is recorded or sent anywhere. "
    "Windows shows the mic-in-use icon in the taskbar while it is active."
)
EXIT_COMMANDS = {"/exit", "/quit", "exit", "quit"}
SLEEP_COMMANDS = {"go to sleep", "stop listening", "goodbye", "good bye", "shut down"}
BOM = "\N{ZERO WIDTH NO-BREAK SPACE}"  # PowerShell prepends this to piped input
# Model calls per user turn that may request tools; one more round must answer in words.
MAX_TOOL_ROUNDS = 3
# A long first sentence is spoken from its first comma, so audio starts sooner.
FIRST_CLAUSE_CHARS = 60
# How long to wait at startup for Ollama (e.g. right after Windows login).
OLLAMA_WAIT_S = 90

# Returns the recognized text, or None if nothing usable was heard.
Listener = Callable[[], str | None]

log = logging.getLogger("jarvis")


class SpeechOut(Protocol):
    def say_stream(self, sentences: Iterable[str]) -> bool: ...
    def stop(self) -> None: ...


def setup_logging(settings: Settings) -> None:
    # Logs record events, errors and timings only, never conversation content.
    settings.log_dir.mkdir(parents=True, exist_ok=True)
    # Rotated at 1 MB with 3 old files kept, so an always-on Jarvis can't fill the disk.
    handler = RotatingFileHandler(
        settings.log_dir / "jarvis.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    logging.basicConfig(
        handlers=[handler],
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("faster_whisper").setLevel(logging.WARNING)


def wait_for_ollama(
    brain: Brain, timeout_s: float, sleep: Callable[[float], None] = time.sleep
) -> None:
    """brain.check(), retrying while Ollama isn't up yet (it may still be starting after
    Windows login). Other problems, like a missing model, fail at once."""
    waited = 0.0
    while True:
        try:
            brain.check()
            return
        except OllamaUnreachable:
            if waited >= timeout_s:
                raise
            if waited == 0:
                print("Waiting for Ollama to start...")
            sleep(2)
            waited += 2


def status(text: str) -> None:
    """Show a transient state line (overwritten by whatever prints next)."""
    print(f"\r{text:<40}", end="\r", flush=True)


def is_sleep_command(text: str) -> bool:
    """True for 'go to sleep', 'Jarvis, stop listening.', etc."""
    words = re.sub(r"[^a-z ]", "", text.lower()).split()
    if words and words[0] in ("hey", "ok", "okay"):
        words = words[1:]
    if words and words[0] == "jarvis":
        words = words[1:]
    return " ".join(words) in SLEEP_COMMANDS


def respond(
    brain: Brain,
    conversation: Conversation,
    text: str,
    speech: SpeechOut | None = None,
    registry: Registry | None = None,
) -> str | None:
    """Stream the reply to text, printing it and speaking each sentence as it completes.

    If the model calls tools, they run through the registry and the model is asked again
    with the results (up to MAX_TOOL_ROUNDS), all within one spoken reply.
    Returns the final reply (possibly partial if interrupted), or None if the model failed.
    """
    conversation.add_user(text)
    if registry:
        registry.begin_turn()
    parts: list[str] = []  # text of the current model round
    t0 = time.perf_counter()
    tools = registry.schemas() if registry else None

    def chunks() -> Iterator[str]:
        for round_no in range(MAX_TOOL_ROUNDS + 1):
            status("Thinking...")
            parts.clear()
            calls: list[ToolCall] = []
            # The last round offers no tools, so the model has to answer in words.
            offered = tools if round_no < MAX_TOOL_ROUNDS else None
            for item in brain.stream_reply(conversation, offered):
                if isinstance(item, ToolCall):
                    calls.append(item)
                    continue
                if not parts:
                    log.info("reply first_token=%.2fs", time.perf_counter() - t0)
                    print(f"\r{'':<40}\rJarvis: ", end="", flush=True)
                parts.append(item)
                print(item, end="", flush=True)
                yield item
            if not calls or registry is None:
                return
            if parts:
                print()
            conversation.add_assistant("".join(parts).strip(), calls)
            for call in calls:
                status(f"Running {call.name}...")
                result = registry.execute(call.name, call.arguments)
                print(f"\r{'':<40}\r[tool] {call.name}: {'ok' if result.ok else 'failed'}")
                conversation.add_tool_result(call.name, result.for_model())

    failed = False
    try:
        if speech:
            sentences = sentences_from_chunks(chunks(), first_clause_chars=FIRST_CLAUSE_CHARS)
            if not speech.say_stream(sentences):
                print(" [stopped]", end="")
        else:
            for _ in chunks():
                pass
    except BrainError as exc:
        print(f"\n[error] {exc}")
        failed = True
    except KeyboardInterrupt:
        print(" [interrupted]", end="")
    except Exception as exc:  # speech failure must not lose the text reply
        print(f"\n[speech error] {exc}")
    print()
    reply = "" if failed else strip_filler("".join(parts).strip())
    conversation.end_turn(reply)
    conversation.drop_tool_output(WEB_TOOL, "[web results used for the answer above; removed]")
    return None if failed else reply


def answer_confirmation(
    registry: Registry, conversation: Conversation, text: str, speech: SpeechOut | None = None
) -> bool:
    """If an action is waiting for confirmation and text is a plain yes/no, settle it here,
    in code, without asking the model. Returns True if text was consumed as the answer."""
    if registry.pending is None:
        return False
    outcome = registry.answer_pending(text)
    if outcome is None:
        return False  # not a yes/no: the pending action was dropped, handle text normally
    reply = outcome.content if outcome.ok else f"That didn't work. {outcome.content}"
    print(f"Jarvis: {reply}")
    conversation.add_user(text)
    conversation.add_assistant(reply)
    if speech:
        try:
            speech.say_stream([reply])
        except Exception:
            log.warning("confirmation speech failed")
    return True


@dataclass
class Listeners:
    push_to_talk: Listener
    wake: Listener | None = None


def build_listeners(settings: Settings, wake: bool) -> Listeners:
    """Load the mic, Whisper and (optionally) the wake word. Raises if audio isn't usable."""
    # Imported here so --text-only starts fast and works even if audio deps break.
    from app.voice_input import (
        Recording,
        VoiceInputError,
        microphone_from_settings,
        transcriber_from_settings,
    )

    print(f"Loading speech recognition ({settings.stt_model} on {settings.stt_device})...")
    stt = transcriber_from_settings(settings)
    mic = microphone_from_settings(settings)

    def finish(capture: Callable[[], Recording | None], silent_timeout: bool) -> str | None:
        try:
            rec = capture()
        except VoiceInputError as exc:
            print(f"[mic error] {exc}")
            return None
        if rec is None:
            print("[didn't hear anything]" if not silent_timeout else "[no command heard]")
            return None
        status("Transcribing...")
        t = stt.transcribe(rec.audio)
        log.info("stt audio=%.1fs elapsed=%.2fs", t.audio_s, t.elapsed_s)
        if not t.text:
            print("[couldn't make out any words, please try again]")
            return None
        return t.text

    def push_to_talk() -> str | None:
        return finish(lambda: mic.record_utterance(lambda: status("Listening...")), False)

    listeners = Listeners(push_to_talk)
    if wake:
        from app.wake_word import detector_from_settings, make_verifier, play_chime

        print(f"Loading wake word ({settings.wake_model}, threshold {settings.wake_threshold})...")
        detector = detector_from_settings(settings)
        verify = (
            make_verifier(lambda audio: stt.transcribe(audio, bias=False).text)
            if settings.wake_verify
            else None
        )

        def on_wake() -> None:
            play_chime(settings.output_device)
            status("Listening...")

        def wake_listen() -> str | None:
            status("Waiting for 'Hey Jarvis'...")
            return finish(lambda: mic.wait_for_wake_then_record(detector, on_wake, verify), True)

        listeners.wake = wake_listen
    return listeners


def build_speech(settings: Settings) -> SpeechOut:
    """Load Kokoro TTS. Raises VoiceOutputError if speech output isn't usable."""
    from app.voice_output import speaker_from_settings

    print(f"Loading voice ({settings.tts_voice})...")
    speaker = speaker_from_settings(settings)
    speaker.synthesize("Ready.")  # first ONNX run is ~2x slower; pay that cost at startup
    return speaker


def run(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Jarvis")
    parser.add_argument("--wake", action="store_true", help="hands-free: say 'Hey Jarvis'")
    parser.add_argument("--text-only", action="store_true", help="disable the microphone")
    parser.add_argument("--mute", action="store_true", help="don't speak replies aloud")
    parser.add_argument(
        "--background",
        action="store_true",
        help="no console (started by pythonw at sign-in): hands-free, announces itself",
    )
    args = parser.parse_args(argv)
    if args.background:
        if args.text_only or args.mute:
            parser.error("--background is hands-free and spoken; no --text-only or --mute")
        args.wake = True
        # pythonw has no console: send prints nowhere (never to a file: they contain the
        # conversation) so libraries that write to stdout/stderr can't crash.
        sys.stdout = sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    if args.wake and args.text_only:
        parser.error("--wake needs the microphone; don't combine it with --text-only")

    settings = Settings.from_env()
    setup_logging(settings)
    if not single_instance.acquire():
        print("Jarvis is already running (look for its window). Not starting a second one.")
        log.info("second instance refused")
        return 0
    write_pid_file()
    try:
        return _run(args, settings)
    finally:
        PID_FILE.unlink(missing_ok=True)


def write_pid_file() -> None:
    # Lets `python -m app.startup stop|status` find a windowless Jarvis.
    PID_FILE.parent.mkdir(parents=True, exist_ok=True)
    PID_FILE.write_text(str(os.getpid()), encoding="utf-8")


def announce_failure(settings: Settings, message: str) -> None:
    """In the background nobody sees errors, so say them (best effort)."""
    try:
        build_speech(settings).say_stream([message])
    except Exception:
        log.warning("could not announce startup failure")


def _run(args: argparse.Namespace, settings: Settings) -> int:
    try:
        allow = load_allowlist(settings.tools_config)
        launcher_on = allow.launcher.enabled
        registry = build_registry(allow, app_launcher=launcher_on)
        if launcher_on:
            catalog = AppCatalog(allow=allow.launcher.allow, block=allow.launcher.block)
            for tool in build_app_tools(
                allow, catalog, launcher=launch_detached, is_running=process_running
            ):
                registry.register(tool)
        for tool in build_dev_tools(allow, launcher=launch_detached):
            registry.register(tool)
    except AllowlistError as exc:
        print(f"[error] Tool allowlist is invalid: {exc}")
        log.error("allowlist invalid")
        if args.background:
            announce_failure(settings, "Jarvis couldn't start: the tools file has an error.")
        return 1
    turn_text = [""]  # the user's current message, for the remember tool's explicit-ask check
    store: MemoryStore | None = None
    try:
        store = MemoryStore(settings.memory_db)
        for tool in build_memory_tools(store, lambda: turn_text[0]):
            registry.register(tool)
    except sqlite3.Error as exc:
        print(f"[warning] Long-term memory unavailable ({exc}).")
        log.warning("memory unavailable: %s", type(exc).__name__)
    searcher = client_from_env() if settings.web_search else None
    if searcher:
        for tool in build_web_tools(searcher):
            registry.register(tool)
    if settings.web_search:  # YouTube also sends the query online
        for tool in build_youtube_tools(open_url, searcher):
            registry.register(tool)
    if settings.web_search and SpotifyStore().logged_in():  # online, and only once set up
        for tool in build_spotify_tools(SpotifyClient()):
            registry.register(tool)
    for tool in build_media_tools():
        registry.register(tool)
    # Related tools share one capability line; the others have an empty summary.
    summaries = [t.summary for t in registry.tools if t.summary]

    def system_prompt() -> str:
        # Rebuilt every turn so newly saved or forgotten memories show up immediately.
        memory = prompt_section(store) if store else None
        return build_system_prompt(summaries, memory, web=searcher is not None)

    brain = Brain(settings)
    try:
        wait_for_ollama(brain, OLLAMA_WAIT_S)
        print(f"Loading {settings.model} into memory...")
        brain.warmup()
    except BrainError as exc:
        print(f"[error] {exc}")
        log.error("startup check failed")
        if args.background:
            announce_failure(settings, "Jarvis couldn't start: the Ollama model isn't available.")
        return 1

    # Any audio failure should degrade to text, not crash.
    listeners: Listeners | None = None
    if not args.text_only:
        try:
            listeners = build_listeners(settings, wake=args.wake)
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
    keys = default_key_source() if speech else None

    ptt = listeners.push_to_talk if listeners else None
    wake = listeners.wake if listeners else None
    conversation = Conversation(system_prompt=system_prompt(), max_turns=settings.max_history_turns)
    log.info(
        "session started model=%s stt=%s voice_in=%s wake=%s voice_out=%s keys=%s",
        settings.model,
        settings.stt_model,
        ptt is not None,
        wake is not None,
        speech is not None,
        keys is not None,
    )
    print(f"\nJARVIS online ({settings.model}). Tools: {', '.join(registry.names)}.")
    if not settings.tools_config.exists():
        print(f"[note] No {settings.tools_config.name}; copy tools.example.toml to add apps.")
    if settings.web_search and not searcher:
        print("[note] Web search is off: TAVILY_API_KEY not set (python -m app.web --set-key).")
    elif searcher:
        print("[note] Web search queries are sent to Tavily (online).")
    if wake:
        print(f"{WAKE_HELP}\n{PRIVACY}\n")
    else:
        print(f"{HELP if ptt else TEXT_HELP}\n")
    if args.background:
        if not wake:  # no mic: nothing a windowless Jarvis can do
            log.error("background mode without voice input; exiting")
            announce_failure(settings, "Jarvis couldn't start: the microphone isn't available.")
            return 1
        if speech:
            try:
                speech.say_stream(["Jarvis online."])
            except Exception:
                log.warning("online announcement failed")

    listen_now = False  # set when the user interrupted speech with Enter
    while True:
        voice = False
        if listen_now and ptt:
            text, voice = ptt() or "", True
        elif wake:
            try:
                text, voice = wake() or "", True
            except KeyboardInterrupt:
                print()
                break
        else:
            try:
                text = input("You: ").strip().lstrip(BOM).strip()
            except (KeyboardInterrupt, EOFError):
                print()
                break
            if not text and ptt:
                try:
                    text, voice = ptt() or "", True
                except KeyboardInterrupt:
                    print("\n[cancelled]")
                    continue
        listen_now = False
        if not text:
            continue
        if voice:
            print(f"You (voice): {text}")
            if wake and is_sleep_command(text):
                break
        lowered = text.lower()
        if lowered in EXIT_COMMANDS:
            break
        if lowered == "/help":
            print(WAKE_HELP if wake else HELP if ptt else TEXT_HELP)
            continue
        if lowered == "/reset":
            conversation.reset()
            registry.pending = None
            print("[session history cleared; long-term memory kept]")
            continue
        if answer_confirmation(registry, conversation, text, speech):
            continue
        turn_text[0] = text
        conversation.system_prompt = system_prompt()
        # Keys are watched only while Jarvis thinks/speaks, never while the mic is open,
        # and the mic stream is closed during replies so Jarvis never hears itself.
        with KeyWatcher(speech.stop if speech else None, keys) as watcher:
            try:
                respond(brain, conversation, text, speech, registry)
            except KeyboardInterrupt:
                print("\n[cancelled]")
        listen_now = watcher.listen_requested

    print("Jarvis: Goodbye, sir.")
    if speech:
        try:
            speech.say_stream(["Goodbye, sir."])
        except Exception:
            log.warning("goodbye speech failed")
    log.info("session ended turns=%s", conversation.turn_count)
    if store:
        store.close()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(run())
    except Exception:
        # Without this a crash only shows in the console window, which may be closed.
        log.exception("crashed")
        raise
