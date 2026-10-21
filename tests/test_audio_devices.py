import pytest

from app import audio_devices as ad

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
    monkeypatch.setattr(ad.sd, "query_hostapis", lambda: FAKE_APIS)
    monkeypatch.setattr(ad.sd, "query_devices", lambda: FAKE_DEVICES)


def test_find_device_prefers_wasapi(fake_devices: None) -> None:
    idx, extra = ad.find_device("realtek", "input")
    assert idx == 2
    assert extra is not None


def test_find_device_falls_back_to_other_api(fake_devices: None) -> None:
    assert ad.find_device("Speakers", "output") == (1, None)


def test_find_device_unknown_name_lists_available(fake_devices: None) -> None:
    with pytest.raises(ad.AudioDeviceError, match="Available: Microphone"):
        ad.find_device("Blue Yeti", "input")


def test_empty_name_means_windows_default() -> None:
    assert ad.find_device("", "input") == (None, None)
