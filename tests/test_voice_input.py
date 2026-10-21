import numpy as np
import pytest

from app import voice_input as vi
from app.voice_input import BLOCK, EndpointConfig, Endpointer, Status, threshold_from_noise

CFG = EndpointConfig(
    start_blocks=3, end_silence_s=0.3, no_speech_timeout_s=1.0, max_duration_s=2.0, preroll_s=0.09
)
THRESHOLD = 0.05


def block(level: float) -> vi.Audio:
    return np.full(BLOCK, level, dtype=np.float32)


def feed_all(ep: Endpointer, levels: list[float]) -> Status:
    status = Status.WAITING
    for lvl in levels:
        status = ep.feed(block(lvl))
        if status in (Status.DONE, Status.TIMEOUT):
            break
    return status


def test_detects_utterance_and_ends_after_silence() -> None:
    ep = Endpointer(CFG, THRESHOLD)
    status = feed_all(ep, [0.0] * 5 + [0.2] * 20 + [0.0] * 20)
    assert status is Status.DONE
    # 20 speech blocks + ~10 silence blocks (0.3 s); quiet lead-in before preroll is dropped
    n_blocks = len(ep.audio()) // BLOCK
    assert 28 <= n_blocks <= 32
    assert ep.audio()[0] == pytest.approx(0.2)


def test_short_click_does_not_trigger() -> None:
    ep = Endpointer(CFG, THRESHOLD)
    assert feed_all(ep, [0.2, 0.2] + [0.0] * 40) is Status.TIMEOUT
    assert len(ep.audio()) == 0


def test_timeout_when_nobody_speaks() -> None:
    assert feed_all(Endpointer(CFG, THRESHOLD), [0.0] * 100) is Status.TIMEOUT


def test_continuous_speech_stops_at_max_duration() -> None:
    ep = Endpointer(CFG, THRESHOLD)
    assert feed_all(ep, [0.2] * 200) is Status.DONE
    assert len(ep.audio()) / vi.SAMPLE_RATE <= CFG.max_duration_s + 0.1


def test_threshold_scales_with_noise_but_has_minimum() -> None:
    floor, thr = threshold_from_noise([block(0.04)] * 5, EndpointConfig(threshold_ratio=2.5))
    assert floor == pytest.approx(0.04)
    assert thr == pytest.approx(0.1)
    _, thr_quiet = threshold_from_noise([block(0.0)] * 5, EndpointConfig(min_threshold=0.01))
    assert thr_quiet == pytest.approx(0.01)


FAKE_APIS = [{"name": "MME"}, {"name": "Windows WASAPI"}]
FAKE_DEVICES = [
    {
        "name": "Microphone (Realtek(R) Audio)",
        "hostapi": 0,
        "max_input_channels": 2,
        "max_output_channels": 0,
    },
    {"name": "Speakers (Realtek)", "hostapi": 0, "max_input_channels": 0, "max_output_channels": 2},
    {
        "name": "Microphone (Realtek(R) Audio)",
        "hostapi": 1,
        "max_input_channels": 2,
        "max_output_channels": 0,
    },
]


@pytest.fixture
def fake_devices(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(vi.sd, "query_hostapis", lambda: FAKE_APIS)
    monkeypatch.setattr(vi.sd, "query_devices", lambda: FAKE_DEVICES)


def test_find_device_prefers_wasapi(fake_devices: None) -> None:
    idx, extra = vi.find_device("realtek", "input")
    assert idx == 2
    assert extra is not None


def test_find_device_falls_back_to_other_api(fake_devices: None) -> None:
    assert vi.find_device("Speakers", "output") == (1, None)


def test_find_device_unknown_name_lists_available(fake_devices: None) -> None:
    with pytest.raises(vi.VoiceInputError, match="Available: Microphone"):
        vi.find_device("Blue Yeti", "input")


def test_empty_name_means_windows_default() -> None:
    assert vi.find_device("", "input") == (None, None)
