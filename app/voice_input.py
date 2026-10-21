"""Microphone capture and local speech recognition (faster-whisper).

Speech start/end is detected with the Silero VAD model bundled with faster-whisper,
run live on 32 ms windows. Audio stays in memory; nothing is written to disk or sent anywhere.

Manual test:  uv run python -m app.voice_input [--list-devices] [--playback] [--file x.wav]
"""

from __future__ import annotations

import argparse
import logging
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from typing import Protocol

import numpy as np
import numpy.typing as npt
import sounddevice as sd
from faster_whisper import WhisperModel
from faster_whisper.vad import get_vad_model

from app.audio_devices import AudioDeviceError, describe_devices, find_device
from app.config import Settings

log = logging.getLogger(__name__)

Audio = npt.NDArray[np.float32]

SAMPLE_RATE = 16_000  # what Whisper and Silero expect
BLOCK = 512  # Silero VAD window size at 16 kHz
BLOCK_S = BLOCK / SAMPLE_RATE  # 32 ms


class VoiceInputError(Exception):
    """Microphone or speech-recognition failure. Message is safe to show the user."""


# --- voice activity detection ------------------------------------------------------------


class SileroVAD:
    """Streaming wrapper around faster-whisper's bundled Silero ONNX model (~0.1 ms/window)."""

    _CONTEXT = 64  # samples of the previous window the model expects as left context

    def __init__(self) -> None:
        self._session = get_vad_model().session
        self.reset()

    def reset(self) -> None:
        self._h = np.zeros((1, 1, 128), dtype=np.float32)
        self._c = np.zeros((1, 1, 128), dtype=np.float32)
        self._ctx = np.zeros(self._CONTEXT, dtype=np.float32)

    def __call__(self, block: Audio) -> float:
        """Probability (0-1) that this 512-sample block contains speech."""
        x = np.concatenate([self._ctx, block])[None, :]
        out, self._h, self._c = self._session.run(None, {"input": x, "h": self._h, "c": self._c})
        self._ctx = block[-self._CONTEXT :]
        return float(np.asarray(out).reshape(-1)[0])


# --- endpointing (pure logic, unit-tested) ---------------------------------------------


class Status(Enum):
    WAITING = "waiting"  # no speech yet
    SPEAKING = "speaking"
    DONE = "done"  # utterance complete
    TIMEOUT = "timeout"  # nobody spoke


@dataclass(frozen=True)
class EndpointConfig:
    start_prob: float = 0.5
    # Lower bar to *stay* in speech (hysteresis) so trailing-off words don't end the turn.
    continue_prob: float = 0.35
    start_blocks: int = 2  # consecutive speech windows (~64 ms) needed to start
    end_silence_s: float = 1.2
    no_speech_timeout_s: float = 6.0
    max_duration_s: float = 20.0
    preroll_s: float = 0.4  # audio kept from just before speech was detected


def rms(block: Audio) -> float:
    return float(np.sqrt(np.mean(np.square(block, dtype=np.float64))))


@dataclass
class Endpointer:
    """Detects the start and end of one utterance from per-block speech probabilities."""

    cfg: EndpointConfig
    _preroll: deque[Audio] = field(init=False)
    _frames: list[Audio] = field(default_factory=list, init=False)
    _speech_levels: list[float] = field(default_factory=list, init=False)
    _elapsed: float = field(default=0.0, init=False)
    _run: int = field(default=0, init=False)
    _silence: float = field(default=0.0, init=False)
    _started: bool = field(default=False, init=False)

    def __post_init__(self) -> None:
        self._preroll = deque(
            maxlen=max(self.cfg.start_blocks, round(self.cfg.preroll_s / BLOCK_S))
        )

    def feed(self, block: Audio, speech_prob: float) -> Status:
        self._elapsed += BLOCK_S

        if not self._started:
            self._preroll.append(block)
            self._run = self._run + 1 if speech_prob >= self.cfg.start_prob else 0
            if self._run >= self.cfg.start_blocks:
                self._started = True
                self._frames = list(self._preroll)
                self._speech_levels.append(rms(block))
                return Status.SPEAKING
            if self._elapsed >= self.cfg.no_speech_timeout_s:
                return Status.TIMEOUT
            return Status.WAITING

        self._frames.append(block)
        if speech_prob >= self.cfg.continue_prob:
            self._silence = 0.0
            self._speech_levels.append(rms(block))
        else:
            self._silence += BLOCK_S
        if self._silence >= self.cfg.end_silence_s or self._elapsed >= self.cfg.max_duration_s:
            return Status.DONE
        return Status.SPEAKING

    def audio(self) -> Audio:
        if not self._frames:
            return np.zeros(0, dtype=np.float32)
        # Trim most of the trailing silence; keep 0.2 s so the last word isn't clipped.
        keep = len(self._frames) - max(0, round((self._silence - 0.2) / BLOCK_S))
        return np.concatenate(self._frames[:keep]).astype(np.float32, copy=False)

    @property
    def speech_level(self) -> float:
        """Median RMS of speech blocks; useful to spot a mic gain that is too low."""
        return float(np.median(self._speech_levels)) if self._speech_levels else 0.0


# --- microphone -------------------------------------------------------------------------


class WakeDetector(Protocol):
    def reset(self) -> None: ...
    def feed(self, block: Audio) -> bool: ...


@dataclass(frozen=True)
class Recording:
    audio: Audio
    speech_level: float

    @property
    def duration_s(self) -> float:
        return len(self.audio) / SAMPLE_RATE


WAKE_WINDOW_S = 2.0  # audio re-checked by the wake verifier


class _WakeRejected(Exception):
    pass


class _BackgroundCheck:
    """Runs a wake verifier in a thread; poll() raises _WakeRejected once it says no."""

    def __init__(
        self, verify: Callable[[Audio], bool], audio: Audio, on_wake: Callable[[], None] | None
    ) -> None:
        self._result: bool | None = None
        self._on_wake = on_wake
        self._announced = False
        self._thread = threading.Thread(target=self._run, args=(verify, audio), daemon=True)
        self._thread.start()

    def _run(self, verify: Callable[[Audio], bool], audio: Audio) -> None:
        try:
            self._result = verify(audio)
        except Exception:  # a broken verifier must not make Jarvis deaf; fail open
            log.exception("wake verifier failed; accepting wake")
            self._result = True

    def poll(self) -> None:
        if self._result is None:
            return
        if not self._result:
            raise _WakeRejected
        self._announce()

    def wait(self) -> bool:
        """Block until the verdict is in; announce the wake if confirmed."""
        self._thread.join()
        if self._result:
            self._announce()
        return bool(self._result)

    def _announce(self) -> None:
        if not self._announced:
            self._announced = True
            if self._on_wake:
                self._on_wake()


class Microphone:
    def __init__(self, device_name: str, cfg: EndpointConfig | None = None) -> None:
        self.cfg = cfg or EndpointConfig()
        try:
            self.device, self._extra = find_device(device_name, "input")
        except AudioDeviceError as exc:
            raise VoiceInputError(str(exc)) from exc
        self._vad = SileroVAD()

    def record_utterance(self, on_listening: Callable[[], None] | None = None) -> Recording | None:
        """Record until the speaker pauses. Returns None if nobody spoke before the timeout."""
        try:
            with self._open() as stream:
                if on_listening:
                    on_listening()
                return self._capture(stream)
        except sd.PortAudioError as exc:
            raise self._mic_error(exc) from exc

    def wait_for_wake_then_record(
        self,
        wake: WakeDetector,
        on_wake: Callable[[], None] | None = None,
        verify: Callable[[Audio], bool] | None = None,
    ) -> Recording | None:
        """Block until the wake word is heard, then record the command from the same stream.

        Using one stream means a command spoken straight after the wake word isn't lost.
        If `verify` is given it re-checks the ~2 s of audio around each detection in a
        background thread while the command is already being recorded; rejected wakes are
        dropped and waiting continues. on_wake runs once a wake is confirmed.
        Returns None if no command followed the wake word. The stream is closed on return,
        so nothing is captured while Jarvis replies.
        """
        try:
            with self._open() as stream:
                while True:
                    window = self._wait_for_wake(stream, wake)
                    if verify is None:
                        if on_wake:
                            on_wake()
                        return self._capture(stream)
                    check = _BackgroundCheck(verify, window, on_wake)
                    try:
                        rec = self._capture(stream, check.poll)
                    except _WakeRejected:
                        continue
                    if check.wait():
                        return rec
        except sd.PortAudioError as exc:
            raise self._mic_error(exc) from exc

    def _wait_for_wake(self, stream: sd.InputStream, wake: WakeDetector) -> Audio:
        """Read until the wake word fires; return the last WAKE_WINDOW_S of audio."""
        wake.reset()
        recent: deque[Audio] = deque(maxlen=round(WAKE_WINDOW_S / BLOCK_S))
        while True:
            block = self._read(stream)
            recent.append(block)
            if wake.feed(block):
                return np.concatenate(recent)

    def _open(self) -> sd.InputStream:
        return sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="float32",
            blocksize=BLOCK,
            device=self.device,
            extra_settings=self._extra,
        )

    def _capture(
        self, stream: sd.InputStream, check: Callable[[], None] | None = None
    ) -> Recording | None:
        self._vad.reset()
        ep = Endpointer(self.cfg)
        while True:
            if check:
                check()  # may raise _WakeRejected to abandon this capture
            block = self._read(stream)
            status = ep.feed(block, self._vad(block))
            if status is Status.TIMEOUT:
                return None
            if status is Status.DONE:
                return Recording(ep.audio(), ep.speech_level)

    @staticmethod
    def _mic_error(exc: Exception) -> VoiceInputError:
        log.warning("microphone error: %s", exc)
        return VoiceInputError(
            f"Microphone error: {exc}. Check the headset is plugged in and that "
            "microphone access is allowed in Windows Settings > Privacy > Microphone."
        )

    @staticmethod
    def _read(stream: sd.InputStream) -> Audio:
        data, overflowed = stream.read(BLOCK)
        if overflowed:
            log.debug("input overflow")
        block: Audio = data[:, 0].copy()
        return block


def play(audio: Audio, device_name: str = "") -> None:
    try:
        device, extra = find_device(device_name, "output")
        sd.play(audio, SAMPLE_RATE, device=device, extra_settings=extra, blocking=True)
    except (sd.PortAudioError, AudioDeviceError) as exc:
        raise VoiceInputError(f"Playback error: {exc}") from exc


# --- speech recognition -----------------------------------------------------------------


@dataclass(frozen=True)
class Transcript:
    text: str
    audio_s: float
    elapsed_s: float


# Phrases Whisper is known to invent from noise or breaths (it was trained on subtitles).
# Only dropped when they are the *entire* transcript.
_HALLUCINATIONS = {
    "you",
    "thank you",
    "thanks",
    "thank you very much",
    "thanks for watching",
    "thank you for watching",
    "bye",
    "okay",
    "so",
    "uh",
    "um",
    "hmm",
}


def is_hallucination(text: str) -> bool:
    normalized = re.sub(r"[^a-z ]", "", text.lower()).strip()
    return normalized in _HALLUCINATIONS


def _load_whisper(model: str, device: str, compute_type: str, cpu_threads: int) -> WhisperModel:
    """Load from the local cache without contacting Hugging Face; download only if missing."""
    kwargs = {"device": device, "compute_type": compute_type, "cpu_threads": cpu_threads}
    try:
        return WhisperModel(model, local_files_only=True, **kwargs)
    except Exception:  # not cached yet (huggingface_hub raises several error types)
        log.info("whisper model %s not cached; downloading", model)
        return WhisperModel(model, **kwargs)


class Transcriber:
    def __init__(
        self,
        model: str,
        device: str,
        compute_type: str,
        hotwords: str = "",
        cpu_threads: int = 8,
    ) -> None:
        self.hotwords = hotwords or None
        try:
            self._model = _load_whisper(model, device, compute_type, cpu_threads)
            self.device = device
        except (RuntimeError, ValueError) as exc:
            if device == "cpu":
                raise VoiceInputError(f"Could not load Whisper model {model!r}: {exc}") from exc
            log.warning("whisper on %s failed (%s); falling back to CPU", device, exc)
            self._model = _load_whisper(model, "cpu", "int8", cpu_threads)
            self.device = "cpu"

    def transcribe(self, audio: Audio | str, bias: bool = True) -> Transcript:
        """Transcribe speech. bias=False disables hotwords (used to verify the wake word,
        where biasing toward "Jarvis" would turn "Travis" into "Jarvis")."""
        t0 = time.perf_counter()
        segments, info = self._model.transcribe(
            audio,
            language="en",
            beam_size=1,
            vad_filter=True,  # drops non-speech so Whisper doesn't hallucinate on silence
            condition_on_previous_text=False,
            without_timestamps=True,  # ~25% faster; we don't use timestamps
            hotwords=self.hotwords if bias else None,
        )
        text = " ".join(s.text.strip() for s in segments if s.no_speech_prob < 0.6).strip()
        if is_hallucination(text):
            log.info("dropped likely hallucinated transcript")
            text = ""
        return Transcript(text, float(info.duration), time.perf_counter() - t0)


def transcriber_from_settings(settings: Settings) -> Transcriber:
    return Transcriber(
        settings.stt_model,
        settings.stt_device,
        settings.stt_compute_type,
        settings.stt_hotwords,
        settings.stt_cpu_threads,
    )


def microphone_from_settings(settings: Settings) -> Microphone:
    cfg = EndpointConfig(
        start_prob=settings.vad_threshold,
        continue_prob=min(settings.vad_threshold, 0.35),
        end_silence_s=settings.end_silence_s,
    )
    return Microphone(settings.input_device, cfg)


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
    print(
        f"Mic device index: {mic.device} (None = Windows default). "
        f"VAD start={mic.cfg.start_prob} end_silence={mic.cfg.end_silence_s}s. Ctrl+C to quit."
    )
    while True:
        try:
            input("\nPress Enter, then speak. ")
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
        quiet = (
            "  <- low; raise mic level in Windows Sound settings" if rec.speech_level < 0.02 else ""
        )
        print(f"Recorded {rec.duration_s:.1f}s (speech level {rec.speech_level:.3f}){quiet}")
        if args.playback:
            print("Playing back...")
            play(rec.audio)
        t = stt.transcribe(rec.audio)
        print(f"[{t.elapsed_s:.2f}s] You said: {t.text!r}" if t.text else "[nothing recognized]")


if __name__ == "__main__":
    raise SystemExit(_cli())
