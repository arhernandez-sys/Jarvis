"""Local text-to-speech with Kokoro, played through the selected output device.

Synthesis runs sentence by sentence while the previous sentence plays, so speech starts
after the first sentence is ready rather than after the whole reply.

Manual test:  uv run python -m app.voice_output [--voices] [--say TEXT] [--voice V] [--speed S]
"""

from __future__ import annotations

import argparse
import logging
import queue
import re
import threading
import time
from pathlib import Path

import numpy as np
import numpy.typing as npt
import sounddevice as sd
from kokoro_onnx import Kokoro

from app.audio_devices import AudioDeviceError, find_device
from app.config import Settings

log = logging.getLogger(__name__)

Audio = npt.NDArray[np.float32]

SAMPLE_RATE = 24_000  # Kokoro output rate
CHUNK = SAMPLE_RATE // 10  # write 100 ms at a time so stop() takes effect quickly
MODEL_FILE = "kokoro-v1.0.onnx"
VOICES_FILE = "voices-v1.0.bin"


class VoiceOutputError(Exception):
    """Speech output failure. Message is safe to show the user."""


# --- text preparation (pure logic, unit-tested) -----------------------------------------

_EMOJI = re.compile("[\U0001f300-\U0001faff☀-➿️]")
_MARKDOWN = re.compile(r"(\*\*|__|`+|^#+\s*|^\s*[-*]\s+|^\s*\d+\.\s+)", re.M)
_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def clean_for_speech(text: str) -> str:
    """Strip markdown, links and emoji that would otherwise be read out or mispronounced."""
    text = _LINK.sub(r"\1", text)
    text = _MARKDOWN.sub("", text)
    text = _EMOJI.sub("", text)
    text = text.replace("—", ", ").replace("–", ", ")  # em/en dashes as pauses
    return re.sub(r"\s+", " ", text).strip()


def split_sentences(text: str, min_chars: int = 20) -> list[str]:
    """Split into sentences, merging very short ones so each synthesis call is worthwhile."""
    parts = [p.strip() for p in _SENTENCE_END.split(text) if p.strip()]
    merged: list[str] = []
    for part in parts:
        if merged and len(merged[-1]) < min_chars:
            merged[-1] = f"{merged[-1]} {part}"
        else:
            merged.append(part)
    return merged


# --- speaker ----------------------------------------------------------------------------


class Speaker:
    def __init__(
        self,
        models_dir: Path,
        voice: str,
        speed: float = 1.0,
        lang: str = "en-gb",
        device_name: str = "",
    ) -> None:
        model, voices = models_dir / "kokoro" / MODEL_FILE, models_dir / "kokoro" / VOICES_FILE
        if not model.exists() or not voices.exists():
            raise VoiceOutputError(
                "Kokoro model files are missing. Run: uv run python scripts/download_models.py"
            )
        if not 0.5 <= speed <= 2.0:
            raise VoiceOutputError(f"Speech speed must be between 0.5 and 2.0, got {speed}")
        self._tts = Kokoro(str(model), str(voices))
        self.voices = self._tts.get_voices()
        if voice not in self.voices:
            raise VoiceOutputError(f"Unknown voice {voice!r}. Available: {', '.join(self.voices)}")
        try:
            self.device, self._extra = find_device(device_name, "output")
        except AudioDeviceError as exc:
            raise VoiceOutputError(str(exc)) from exc
        self.voice, self.speed, self.lang = voice, speed, lang
        self._stop = threading.Event()
        self._error: Exception | None = None

    def synthesize(self, text: str, voice: str | None = None) -> Audio:
        audio, _ = self._tts.create(
            text, voice=voice or self.voice, speed=self.speed, lang=self.lang
        )
        return audio.astype(np.float32, copy=False)

    def say(self, text: str, voice: str | None = None) -> bool:
        """Speak text and block until done. Ctrl+C stops speech. Returns False if stopped."""
        sentences = split_sentences(clean_for_speech(text))
        if not sentences:
            return True
        self._stop.clear()
        self._error = None
        pending: queue.Queue[Audio | None] = queue.Queue()
        player = threading.Thread(target=self._play, args=(pending,), daemon=True)
        t0 = time.perf_counter()
        player.start()
        try:
            for i, sentence in enumerate(sentences):
                if self._stop.is_set() or self._error:
                    break
                pending.put(self.synthesize(sentence, voice))
                if i == 0:
                    log.info("tts first_audio=%.2fs", time.perf_counter() - t0)
            pending.put(None)
            while player.is_alive():
                player.join(timeout=0.1)
        except KeyboardInterrupt:
            self.stop()
            player.join(timeout=1)
            return False
        if self._error:
            raise VoiceOutputError(f"Audio playback failed: {self._error}") from self._error
        return not self._stop.is_set()

    def stop(self) -> None:
        self._stop.set()

    def _play(self, pending: queue.Queue[Audio | None]) -> None:
        try:
            with sd.OutputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="float32",
                device=self.device,
                extra_settings=self._extra,
            ) as stream:
                while not self._stop.is_set():
                    try:
                        audio = pending.get(timeout=0.1)
                    except queue.Empty:
                        continue
                    if audio is None:
                        return  # leaving the context drains buffered audio
                    for start in range(0, len(audio), CHUNK):
                        if self._stop.is_set():
                            stream.abort()  # discard buffered audio for an immediate stop
                            return
                        stream.write(audio[start : start + CHUNK].reshape(-1, 1))
        except sd.PortAudioError as exc:
            log.warning("playback error: %s", exc)
            self._error = exc


def speaker_from_settings(settings: Settings) -> Speaker:
    return Speaker(
        settings.models_dir,
        settings.tts_voice,
        settings.tts_speed,
        settings.tts_lang,
        settings.output_device,
    )


# --- manual test CLI --------------------------------------------------------------------

SAMPLE = "Good evening, sir. All systems are online, and I'm ready when you are."


def _cli() -> int:
    parser = argparse.ArgumentParser(description="Text-to-speech test")
    parser.add_argument("--voices", action="store_true", help="audition the British voices")
    parser.add_argument("--say", default=SAMPLE, help="text to speak")
    parser.add_argument("--voice", help="voice name, e.g. bm_george, bm_lewis")
    parser.add_argument("--speed", type=float, help="0.5-2.0")
    args = parser.parse_args()

    settings = Settings.from_env()
    try:
        speaker = Speaker(
            settings.models_dir,
            args.voice or settings.tts_voice,
            args.speed or settings.tts_speed,
            settings.tts_lang,
            settings.output_device,
        )
    except VoiceOutputError as exc:
        print(f"[error] {exc}")
        return 1
    print(f"Output device index: {speaker.device} (None = Windows default). Ctrl+C stops.")

    voices = [v for v in speaker.voices if v.startswith(("bm_", "bf_"))] if args.voices else []
    try:
        for v in voices or [speaker.voice]:
            print(f"Speaking with {v} at speed {speaker.speed}...")
            if not speaker.say(f"This is {v.split('_')[1]}. {args.say}" if voices else args.say, v):
                print("[stopped]")
                return 0
    except VoiceOutputError as exc:
        print(f"[error] {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
