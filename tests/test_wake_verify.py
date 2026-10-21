import threading

import numpy as np
import pytest

from app import voice_input as vi
from app.voice_input import BLOCK, EndpointConfig, Microphone
from app.wake_word import make_verifier, mentions_wake_word

SPEECH, SILENCE = 0.2, 0.0


class FakeStream:
    """Plays back a scripted sequence of block levels, then silence forever."""

    def __init__(self, levels: list[float]) -> None:
        self.levels = levels
        self.reads = 0

    def __enter__(self) -> "FakeStream":
        return self

    def __exit__(self, *exc: object) -> None:
        pass

    def read(self, n: int) -> tuple[np.ndarray, bool]:
        level = self.levels[self.reads] if self.reads < len(self.levels) else SILENCE
        self.reads += 1
        return np.full((n, 1), level, dtype=np.float32), False


class ScriptedWake:
    """Fires on the given read numbers (1-based, counted across resets)."""

    def __init__(self, fire_on: set[int]) -> None:
        self.fire_on, self.count = fire_on, 0

    def reset(self) -> None:
        pass

    def feed(self, block: vi.Audio) -> bool:
        self.count += 1
        return self.count in self.fire_on


def make_mic(stream: FakeStream, monkeypatch: pytest.MonkeyPatch) -> Microphone:
    mic = Microphone("", EndpointConfig(end_silence_s=0.3, no_speech_timeout_s=1.0))
    monkeypatch.setattr(mic, "_open", lambda: stream)
    # speech probability straight from the block level, so no real audio is needed
    monkeypatch.setattr(mic, "_vad", lambda block: 0.9 if block[0] > 0.1 else 0.0)
    mic._vad.reset = lambda: None  # type: ignore[attr-defined]
    return mic


def script(*parts: tuple[float, int]) -> list[float]:
    return [level for level, n in parts for _ in range(n)]


def test_rejected_wake_is_ignored_and_next_confirmed_wake_records(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # "Hey Travis, ..." -> wake fires, verifier rejects; later "Hey Jarvis, ..." -> confirmed.
    levels = script((SPEECH, 10), (SILENCE, 60), (SPEECH, 10), (SPEECH, 20), (SILENCE, 30))
    stream = FakeStream(levels)
    mic = make_mic(stream, monkeypatch)
    verdicts = iter([False, True])
    wakes: list[int] = []
    checked = threading.Event()

    def verify(audio: vi.Audio) -> bool:
        checked.set()
        return next(verdicts)

    rec = mic.wait_for_wake_then_record(ScriptedWake({8, 78}), lambda: wakes.append(1), verify)
    assert checked.is_set()
    assert wakes == [1]  # chime only for the confirmed wake
    assert rec is not None
    assert int(np.sum(rec.audio.reshape(-1, BLOCK)[:, 0] == np.float32(SPEECH))) >= 20


def test_confirmed_wake_records_command(monkeypatch: pytest.MonkeyPatch) -> None:
    stream = FakeStream(script((SPEECH, 10), (SPEECH, 25), (SILENCE, 30)))
    mic = make_mic(stream, monkeypatch)
    wakes: list[int] = []
    rec = mic.wait_for_wake_then_record(ScriptedWake({10}), lambda: wakes.append(1), lambda a: True)
    assert wakes == [1]
    assert rec is not None and rec.duration_s > 0.5


def test_verifier_crash_fails_open(monkeypatch: pytest.MonkeyPatch) -> None:
    stream = FakeStream(script((SPEECH, 10), (SPEECH, 25), (SILENCE, 30)))
    mic = make_mic(stream, monkeypatch)

    def broken(audio: vi.Audio) -> bool:
        raise RuntimeError("boom")

    assert mic.wait_for_wake_then_record(ScriptedWake({10}), None, broken) is not None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Hey Jarvis", True),
        ("Hey Jarvis, what time is it?", True),
        ("Jarvis's turn", True),
        ("Hey Travis", False),
        ("Hey Travis, how are you?", False),
        ("Harvest season", False),
        ("", False),
    ],
)
def test_mentions_wake_word(text: str, expected: bool) -> None:
    assert mentions_wake_word(text) is expected


def test_make_verifier_uses_transcript() -> None:
    assert make_verifier(lambda a: "Hey Jarvis")(np.zeros(10, dtype=np.float32))
    assert not make_verifier(lambda a: "Hey Travis")(np.zeros(10, dtype=np.float32))
