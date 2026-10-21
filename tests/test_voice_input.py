import numpy as np
import pytest

from app import voice_input as vi
from app.voice_input import BLOCK, BLOCK_S, EndpointConfig, Endpointer, Status

CFG = EndpointConfig(
    start_prob=0.5,
    continue_prob=0.35,
    start_blocks=2,
    end_silence_s=0.3,
    no_speech_timeout_s=1.0,
    max_duration_s=2.0,
    preroll_s=0.4,
)
SPEECH, SILENCE = 0.2, 0.0  # sample values marking speech vs silence blocks


def block(level: float) -> vi.Audio:
    return np.full(BLOCK, level, dtype=np.float32)


def feed_all(ep: Endpointer, steps: list[tuple[float, float]]) -> Status:
    """steps: (sample level, speech probability) per block."""
    status = Status.WAITING
    for level, prob in steps:
        status = ep.feed(block(level), prob)
        if status in (Status.DONE, Status.TIMEOUT):
            break
    return status


def test_detects_utterance_and_keeps_all_speech() -> None:
    ep = Endpointer(CFG)
    steps = [(SILENCE, 0.0)] * 5 + [(SPEECH, 0.9)] * 20 + [(SILENCE, 0.0)] * 50
    assert feed_all(ep, steps) is Status.DONE
    blocks = ep.audio().reshape(-1, BLOCK)[:, 0]
    assert int(np.sum(blocks == SPEECH)) == 20  # nothing clipped at the start (preroll)
    trailing = len(blocks) - int(np.max(np.nonzero(blocks == SPEECH))) - 1
    assert trailing * BLOCK_S <= 0.25  # trailing silence trimmed to ~0.2 s


def test_hysteresis_keeps_quieter_speech() -> None:
    ep = Endpointer(CFG)
    # Starts confidently, then trails off to 0.4 (below start, above continue threshold).
    steps = [(SPEECH, 0.9)] * 5 + [(SPEECH, 0.4)] * 20
    assert feed_all(ep, steps) is Status.SPEAKING


def test_single_blip_does_not_trigger() -> None:
    ep = Endpointer(CFG)
    assert feed_all(ep, [(SPEECH, 0.9)] + [(SILENCE, 0.0)] * 60) is Status.TIMEOUT
    assert len(ep.audio()) == 0


def test_timeout_when_nobody_speaks() -> None:
    assert feed_all(Endpointer(CFG), [(SILENCE, 0.1)] * 100) is Status.TIMEOUT


def test_continuous_speech_stops_at_max_duration() -> None:
    ep = Endpointer(CFG)
    assert feed_all(ep, [(SPEECH, 0.9)] * 500) is Status.DONE
    assert len(ep.audio()) / vi.SAMPLE_RATE <= CFG.max_duration_s + 0.1


def test_speech_level_reports_median_rms() -> None:
    ep = Endpointer(CFG)
    feed_all(ep, [(SPEECH, 0.9)] * 10 + [(SILENCE, 0.0)] * 20)
    assert ep.speech_level == pytest.approx(SPEECH, rel=1e-3)


def test_silero_vad_rejects_noise() -> None:
    vad = vi.SileroVAD()
    noise = np.random.default_rng(0).normal(0, 0.02, BLOCK * 60).astype(np.float32)
    probs = [vad(noise[i : i + BLOCK]) for i in range(0, len(noise), BLOCK)]
    assert max(probs) < 0.5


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
