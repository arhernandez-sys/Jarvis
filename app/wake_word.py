"""Wake-word detection ("Hey Jarvis") with openWakeWord, run locally on ONNX Runtime.

Privacy: while waiting for the wake word the microphone is open, but each audio frame is
scored in memory and discarded. Nothing is recorded to disk or sent anywhere; only wake
events (time and score) are logged.

Note: the pretrained hey_jarvis model is CC BY-NC-SA 4.0 (non-commercial use only).

Live score meter for tuning:  uv run python -m app.wake_word
"""

from __future__ import annotations

import argparse
import logging
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

import numpy as np
import numpy.typing as npt
import sounddevice as sd

from app.audio_devices import AudioDeviceError, find_device
from app.config import Settings

log = logging.getLogger(__name__)

Audio = npt.NDArray[np.float32]
FRAME = 1280  # openWakeWord expects 80 ms frames of 16 kHz int16 audio


class WakeWordError(Exception):
    """Wake-word setup failure. Message is safe to show the user."""


class _Predictor(Protocol):
    def predict(self, x: npt.NDArray[np.int16]) -> dict[str, float]: ...
    def reset(self) -> None: ...


def load_model(models_dir: Path, model_name: str) -> _Predictor:
    from openwakeword.model import Model

    base = models_dir / "openwakeword"
    paths = {
        "wakeword": base / f"{model_name}.onnx",
        "melspec": base / "melspectrogram.onnx",
        "embedding": base / "embedding_model.onnx",
    }
    missing = [p.name for p in paths.values() if not p.exists()]
    if missing:
        raise WakeWordError(
            f"Wake-word model files missing ({', '.join(missing)}). "
            "Run: uv run python scripts/download_models.py"
        )
    model: _Predictor = Model(
        wakeword_models=[str(paths["wakeword"])],
        inference_framework="onnx",
        melspec_model_path=str(paths["melspec"]),
        embedding_model_path=str(paths["embedding"]),
    )
    return model


class WakeWordDetector:
    """Feeds arbitrary-sized float32 blocks to openWakeWord in 80 ms int16 frames."""

    def __init__(self, model: _Predictor, threshold: float = 0.7) -> None:
        if not 0.0 < threshold < 1.0:
            raise WakeWordError(f"Wake threshold must be between 0 and 1, got {threshold}")
        self._model = model
        self.threshold = threshold
        self.last_score = 0.0
        self._buf = np.zeros(0, dtype=np.int16)

    def reset(self) -> None:
        """Clear audio and model state, e.g. after Jarvis has spoken."""
        self._model.reset()
        self._buf = np.zeros(0, dtype=np.int16)
        self.last_score = 0.0

    def feed(self, block: Audio) -> bool:
        """Return True if the wake word was detected in the audio so far."""
        pcm = (np.clip(block, -1.0, 1.0) * 32767).astype(np.int16)
        self._buf = np.concatenate([self._buf, pcm])
        while len(self._buf) >= FRAME:
            frame, self._buf = self._buf[:FRAME], self._buf[FRAME:]
            scores = self._model.predict(frame)
            self.last_score = float(max(scores.values())) if scores else 0.0
            if self.last_score >= self.threshold:
                log.info("wake word detected score=%.2f", self.last_score)
                self.reset()
                return True
        return False


# Accepted spellings when Whisper re-checks a wake. Deliberately not fuzzy: "travis" is
# one letter from "jarvis".
WAKE_WORDS = {"jarvis", "jervis", "javis"}


def mentions_wake_word(text: str) -> bool:
    return any(w in WAKE_WORDS for w in re.sub(r"[^a-z ]", " ", text.lower()).split())


def make_verifier(transcribe: Callable[[Audio], str]) -> Callable[[Audio], bool]:
    """Second-stage check: does a transcript of the wake audio actually contain "Jarvis"?

    openWakeWord scores sound similarity, so rhymes like "Hey Travis" can pass it.
    Transcripts here are ambient speech and are never logged.
    """

    def verify(audio: Audio) -> bool:
        ok = mentions_wake_word(transcribe(audio))
        log.info("wake %s by verifier", "confirmed" if ok else "rejected")
        return ok

    return verify


def detector_from_settings(settings: Settings) -> WakeWordDetector:
    return WakeWordDetector(
        load_model(settings.models_dir, settings.wake_model), settings.wake_threshold
    )


# --- acknowledgement chime --------------------------------------------------------------

CHIME_RATE = 24_000


def chime_audio() -> Audio:
    """Two short rising tones (~180 ms) with soft edges so they don't click."""
    tones = []
    for freq, dur in ((880.0, 0.08), (1320.0, 0.1)):
        t = np.arange(int(CHIME_RATE * dur)) / CHIME_RATE
        env = np.minimum(1.0, np.minimum(t, dur - t) / 0.01)  # 10 ms fade in/out
        tones.append(0.25 * np.sin(2 * np.pi * freq * t) * env)
    return np.concatenate(tones).astype(np.float32)


def play_chime(device_name: str = "") -> None:
    """Play the chime without blocking. Failures are logged, never raised."""
    try:
        device, extra = find_device(device_name, "output")
        sd.play(chime_audio(), CHIME_RATE, device=device, extra_settings=extra)
    except (sd.PortAudioError, AudioDeviceError) as exc:
        log.warning("chime failed: %s", exc)


# --- live score meter -------------------------------------------------------------------


def _cli() -> int:
    from collections import deque

    from app.voice_input import BLOCK, BLOCK_S, SAMPLE_RATE, WAKE_WINDOW_S, Transcriber

    parser = argparse.ArgumentParser(description="Live wake-word score meter")
    parser.add_argument("--threshold", type=float, help="override JARVIS_WAKE_THRESHOLD")
    args = parser.parse_args()
    settings = Settings.from_env()
    try:
        detector = detector_from_settings(settings)
        device, extra = find_device(settings.input_device, "input")
    except (WakeWordError, AudioDeviceError) as exc:
        print(f"[error] {exc}")
        return 1
    if args.threshold:
        detector.threshold = args.threshold
    stt = Transcriber(settings.stt_model, settings.stt_device, settings.stt_compute_type)
    recent: deque[Audio] = deque(maxlen=round(WAKE_WINDOW_S / BLOCK_S))
    print(
        f"Say 'Hey Jarvis' (threshold {detector.threshold}). Also try similar phrases to "
        "check for false wakes. Ctrl+C to quit. Audio is not stored."
    )
    peak, last_print = 0.0, 0.0
    try:
        with sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="float32",
            blocksize=BLOCK,
            device=device,
            extra_settings=extra,
        ) as stream:
            while True:
                data, _ = stream.read(BLOCK)
                block = data[:, 0].copy()
                recent.append(block)
                woke = detector.feed(block)
                peak = max(peak, detector.last_score)
                if woke:
                    heard = stt.transcribe(np.concatenate(recent), bias=False).text
                    confirmed = mentions_wake_word(heard)
                    if confirmed:
                        play_chime(settings.output_device)
                    verdict = "WAKE     " if confirmed else "REJECTED "
                    print(f"\r  {verdict} score {peak:.2f}  heard: {heard!r}{'':<20}")
                    peak = 0.0
                elif time.monotonic() - last_print > 0.1:
                    bar = "#" * int(detector.last_score * 40)
                    print(f"\r  score {detector.last_score:.2f} |{bar:<40}|", end="", flush=True)
                    last_print = time.monotonic()
    except KeyboardInterrupt:
        print()
        return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
