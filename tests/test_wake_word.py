import numpy as np
import numpy.typing as npt
import pytest

from app.main import is_sleep_command
from app.wake_word import FRAME, WakeWordDetector, WakeWordError, chime_audio


class FakeModel:
    """Returns a scripted score per 80 ms frame."""

    def __init__(self, scores: list[float]) -> None:
        self.scores = scores
        self.frames: list[npt.NDArray[np.int16]] = []
        self.resets = 0

    def predict(self, x: npt.NDArray[np.int16]) -> dict[str, float]:
        self.frames.append(x)
        return {"hey_jarvis": self.scores.pop(0) if self.scores else 0.0}

    def reset(self) -> None:
        self.resets += 1


def blocks(n_samples: int, size: int = 512) -> list[npt.NDArray[np.float32]]:
    return [np.full(size, 0.1, dtype=np.float32) for _ in range(-(-n_samples // size))]


def test_audio_is_regrouped_into_80ms_int16_frames() -> None:
    model = FakeModel([0.0] * 10)
    det = WakeWordDetector(model, threshold=0.7)
    for b in blocks(FRAME * 3):  # 512-sample blocks in, 1280-sample frames out
        det.feed(b)
    assert len(model.frames) == 3
    assert all(f.dtype == np.int16 and len(f) == FRAME for f in model.frames)
    assert model.frames[0][0] == int(0.1 * 32767)


def test_detects_when_score_reaches_threshold_and_resets() -> None:
    model = FakeModel([0.1, 0.69, 0.95])
    det = WakeWordDetector(model, threshold=0.7)
    results = [det.feed(b) for b in blocks(FRAME * 3)]
    assert results.count(True) == 1
    assert model.resets == 1  # state cleared after a detection so it doesn't re-fire


def test_near_miss_below_threshold_does_not_wake() -> None:
    det = WakeWordDetector(FakeModel([0.59] * 5), threshold=0.7)  # "Hey Travis" scored 0.59
    assert not any(det.feed(b) for b in blocks(FRAME * 5))


def test_invalid_threshold_rejected() -> None:
    with pytest.raises(WakeWordError):
        WakeWordDetector(FakeModel([]), threshold=1.5)


def test_chime_is_short_and_not_clipping() -> None:
    audio = chime_audio()
    assert 0.1 < len(audio) / 24_000 < 0.3
    assert float(np.max(np.abs(audio))) <= 0.3
    assert abs(float(audio[0])) < 0.01  # fades in, so no click


@pytest.mark.parametrize(
    "text", ["Go to sleep.", "Jarvis, stop listening.", "Hey Jarvis, go to sleep", "Goodbye!"]
)
def test_sleep_commands(text: str) -> None:
    assert is_sleep_command(text)


@pytest.mark.parametrize("text", ["How do I sleep better?", "Say goodbye to the client email"])
def test_not_sleep_commands(text: str) -> None:
    assert not is_sleep_command(text)
