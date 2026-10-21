"""Microphone capture and local speech recognition (faster-whisper).

Audio stays in memory; nothing is written to disk or sent anywhere.

Manual test:  uv run python -m app.voice_input [--list-devices] [--playback] [--file x.wav]
"""

from __future__ import annotations

import argparse
import logging
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

import numpy as np
import numpy.typing as npt
import sounddevice as sd
from faster_whisper import WhisperModel

from app.config import Settings

log = logging.getLogger(__name__)

Audio = npt.NDArray[np.float32]

SAMPLE_RATE = 16_000  # what Whisper expects
BLOCK_S = 0.03
BLOCK = int(SAMPLE_RATE * BLOCK_S)


class VoiceInputError(Exception):
    """Microphone or speech-recognition failure. Message is safe to show the user."""


# --- endpointing (pure logic, unit-tested) ---------------------------------------------


class Status(Enum):
    WAITING = "waiting"  # no speech yet
    SPEAKING = "speaking"
    DONE = "done"  # utterance complete
    TIMEOUT = "timeout"  # nobody spoke


@dataclass(frozen=True)
class EndpointConfig:
    calibration_s: float = 0.3
    threshold_ratio: float = 2.5
    min_threshold: float = 0.01
    start_blocks: int = 3  # consecutive loud blocks (~90 ms) needed to count as speech
    end_silence_s: float = 0.8
    no_speech_timeout_s: float = 5.0
    max_duration_s: float = 15.0
    preroll_s: float = 0.3  # audio kept from just before speech was detected


def rms(block: Audio) -> float:
    return float(np.sqrt(np.mean(np.square(block, dtype=np.float64))))


def threshold_from_noise(noise_blocks: list[Audio], cfg: EndpointConfig) -> tuple[float, float]:
    """Return (noise_floor, speech_threshold) from blocks recorded before the user speaks."""
    floor = float(np.median([rms(b) for b in noise_blocks])) if noise_blocks else 0.0
    return floor, max(cfg.min_threshold, floor * cfg.threshold_ratio)


@dataclass
class Endpointer:
    """Detects the start and end of one utterance from fixed-size audio blocks."""

    cfg: EndpointConfig
    threshold: float
    _preroll: deque[Audio] = field(init=False)
    _frames: list[Audio] = field(default_factory=list, init=False)
    _elapsed: float = field(default=0.0, init=False)
    _loud_run: int = field(default=0, init=False)
    _silence: float = field(default=0.0, init=False)
    _started: bool = field(default=False, init=False)

    def __post_init__(self) -> None:
        self._preroll = deque(maxlen=max(self.cfg.start_blocks, int(self.cfg.preroll_s / BLOCK_S)))

    def feed(self, block: Audio) -> Status:
        dur = len(block) / SAMPLE_RATE
        self._elapsed += dur
        loud = rms(block) > self.threshold

        if not self._started:
            self._preroll.append(block)
            self._loud_run = self._loud_run + 1 if loud else 0
            if self._loud_run >= self.cfg.start_blocks:
                self._started = True
                self._frames = list(self._preroll)
                return Status.SPEAKING
            if self._elapsed >= self.cfg.no_speech_timeout_s:
                return Status.TIMEOUT
            return Status.WAITING

        self._frames.append(block)
        self._silence = 0.0 if loud else self._silence + dur
        if self._silence >= self.cfg.end_silence_s or self._elapsed >= self.cfg.max_duration_s:
            return Status.DONE
        return Status.SPEAKING

    def audio(self) -> Audio:
        if not self._frames:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(self._frames).astype(np.float32, copy=False)


# --- devices ----------------------------------------------------------------------------


def find_device(name: str, kind: str = "input") -> tuple[int | None, Any]:
    """Resolve a device by name substring, preferring WASAPI. Returns (index, extra_settings).

    An empty name means the Windows default device (index None).
    """
    if not name:
        return None, None
    channels_key = "max_input_channels" if kind == "input" else "max_output_channels"
    apis = sd.query_hostapis()
    matches: list[tuple[int, str]] = []
    for idx, dev in enumerate(sd.query_devices()):
        if dev[channels_key] > 0 and name.lower() in dev["name"].lower():
            matches.append((idx, apis[dev["hostapi"]]["name"]))
    if not matches:
        available = sorted({d["name"] for d in sd.query_devices() if d[channels_key] > 0})
        raise VoiceInputError(
            f"No {kind} device matching {name!r}. Available: {', '.join(available)}"
        )
    for idx, api in matches:
        if api == "Windows WASAPI":
            # Shared-mode WASAPI only runs at the device's native rate unless we ask
            # Windows to resample to 16 kHz for us.
            return idx, sd.WasapiSettings(auto_convert=True)
    return matches[0][0], None


def describe_devices() -> str:
    apis = sd.query_hostapis()
    lines = []
    for idx, d in enumerate(sd.query_devices()):
        io = f"in={d['max_input_channels']} out={d['max_output_channels']}"
        lines.append(f"{idx:3} {apis[d['hostapi']]['name']:<20} {d['name']}  ({io})")
    return "\n".join(lines)


# --- microphone -------------------------------------------------------------------------


@dataclass(frozen=True)
class Recording:
    audio: Audio
    noise_floor: float
    threshold: float

    @property
    def duration_s(self) -> float:
        return len(self.audio) / SAMPLE_RATE


class Microphone:
    def __init__(self, device_name: str, cfg: EndpointConfig | None = None) -> None:
        self.cfg = cfg or EndpointConfig()
        self.device, self._extra = find_device(device_name, "input")

    def record_utterance(self, on_listening: Callable[[], None] | None = None) -> Recording | None:
        """Calibrate on background noise, then record until the speaker pauses.

        Returns None if nobody spoke before the timeout.
        """
        try:
            with sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="float32",
                blocksize=BLOCK,
                device=self.device,
                extra_settings=self._extra,
            ) as stream:
                n_cal = max(1, int(self.cfg.calibration_s / BLOCK_S))
                noise = [self._read(stream) for _ in range(n_cal)]
                floor, threshold = threshold_from_noise(noise, self.cfg)
                if on_listening:
                    on_listening()
                ep = Endpointer(self.cfg, threshold)
                while True:
                    status = ep.feed(self._read(stream))
                    if status is Status.TIMEOUT:
                        return None
                    if status is Status.DONE:
                        return Recording(ep.audio(), floor, threshold)
        except sd.PortAudioError as exc:
            log.warning("microphone error: %s", exc)
            raise VoiceInputError(
                f"Microphone error: {exc}. Check the headset is plugged in and that "
                "microphone access is allowed in Windows Settings > Privacy > Microphone."
            ) from exc

    @staticmethod
    def _read(stream: sd.InputStream) -> Audio:
        data, overflowed = stream.read(BLOCK)
        if overflowed:
            log.debug("input overflow")
        block: Audio = data[:, 0].copy()
        return block


def play(audio: Audio, device_name: str = "") -> None:
    device, extra = find_device(device_name, "output")
    try:
        sd.play(audio, SAMPLE_RATE, device=device, extra_settings=extra, blocking=True)
    except sd.PortAudioError as exc:
        raise VoiceInputError(f"Playback error: {exc}") from exc


# --- speech recognition -----------------------------------------------------------------


@dataclass(frozen=True)
class Transcript:
    text: str
    audio_s: float
    elapsed_s: float


class Transcriber:
    def __init__(self, model: str, device: str, compute_type: str, hotwords: str = "") -> None:
        self.hotwords = hotwords or None
        try:
            self._model = WhisperModel(model, device=device, compute_type=compute_type)
            self.device = device
        except (RuntimeError, ValueError) as exc:
            if device == "cpu":
                raise VoiceInputError(f"Could not load Whisper model {model!r}: {exc}") from exc
            log.warning("whisper on %s failed (%s); falling back to CPU", device, exc)
            self._model = WhisperModel(model, device="cpu", compute_type="int8")
            self.device = "cpu"

    def transcribe(self, audio: Audio | str) -> Transcript:
        t0 = time.perf_counter()
        segments, info = self._model.transcribe(
            audio,
            language="en",
            beam_size=1,
            vad_filter=True,  # drops non-speech so Whisper doesn't hallucinate on silence
            condition_on_previous_text=False,
            hotwords=self.hotwords,
        )
        text = " ".join(s.text.strip() for s in segments if s.no_speech_prob < 0.6).strip()
        return Transcript(text, float(info.duration), time.perf_counter() - t0)


def transcriber_from_settings(settings: Settings) -> Transcriber:
    return Transcriber(
        settings.stt_model, settings.stt_device, settings.stt_compute_type, settings.stt_hotwords
    )


def microphone_from_settings(settings: Settings) -> Microphone:
    return Microphone(
        settings.input_device, EndpointConfig(threshold_ratio=settings.vad_threshold_ratio)
    )


# --- manual test CLI --------------------------------------------------------------------


def _cli() -> int:
    parser = argparse.ArgumentParser(description="Microphone + speech recognition test")
    parser.add_argument("--list-devices", action="store_true")
    parser.add_argument("--playback", action="store_true", help="play each recording back")
    parser.add_argument("--file", help="transcribe an audio file instead of the mic")
    args = parser.parse_args()

    if args.list_devices:
        print(describe_devices())
        return 0

    settings = Settings.from_env()
    print(f"Loading Whisper {settings.stt_model} on {settings.stt_device}...")
    stt = transcriber_from_settings(settings)

    if args.file:
        t = stt.transcribe(args.file)
        print(f"[{t.elapsed_s:.2f}s for {t.audio_s:.1f}s audio] {t.text!r}")
        return 0

    try:
        mic = microphone_from_settings(settings)
    except VoiceInputError as exc:
        print(f"[error] {exc}")
        return 1
    print(f"Mic device index: {mic.device} (None = Windows default). Ctrl+C to quit.")
    while True:
        try:
            input("\nPress Enter, wait for 'Listening...', then speak. ")
            rec = mic.record_utterance(lambda: print("Listening...", flush=True))
        except (KeyboardInterrupt, EOFError):
            print()
            return 0
        except VoiceInputError as exc:
            print(f"[error] {exc}")
            continue
        if rec is None:
            print("[no speech detected]")
            continue
        print(
            f"Recorded {rec.duration_s:.1f}s (noise floor {rec.noise_floor:.4f}, "
            f"threshold {rec.threshold:.4f})"
        )
        if args.playback:
            print("Playing back...")
            play(rec.audio)
        t = stt.transcribe(rec.audio)
        print(f"[{t.elapsed_s:.2f}s] You said: {t.text!r}" if t.text else "[nothing recognized]")


if __name__ == "__main__":
    raise SystemExit(_cli())
