import pytest

from app.tools.media_tools import VK, CoreAudio, build_media_tools
from app.tools.registry import Registry


class FakeAudio:
    def __init__(self, level: int = 50, muted: bool = False, broken: bool = False) -> None:
        self.level, self.muted, self.broken = level, muted, broken

    def _ok(self) -> None:
        if self.broken:
            raise OSError("no audio device")

    def get_level(self) -> int:
        self._ok()
        return self.level

    def set_level(self, level: int) -> None:
        self._ok()
        self.level = level

    def get_mute(self) -> bool:
        self._ok()
        return self.muted

    def set_mute(self, mute: bool) -> None:
        self._ok()
        self.muted = mute


def make(audio: FakeAudio, pressed: list[int] | None = None) -> Registry:
    keys = pressed if pressed is not None else []
    return Registry(build_media_tools(audio, press=keys.append))


@pytest.mark.parametrize("action", ["play_pause", "next", "previous", "stop"])
def test_media_keys(action: str) -> None:
    pressed: list[int] = []
    result = make(FakeAudio(), pressed).execute("media_key", {"action": action})
    assert result.ok and pressed == [VK[action]]
    assert "can't see what's playing" in result.content


def test_unknown_media_action_rejected() -> None:
    pressed: list[int] = []
    assert not make(FakeAudio(), pressed).execute("media_key", {"action": "eject"}).ok
    assert pressed == []


def test_set_volume() -> None:
    audio = FakeAudio()
    assert make(audio).execute("set_volume", {"level": 30}).content == (
        "Volume changed from 50% to 30%. Say 30%."
    )
    assert audio.level == 30
    assert not make(audio).execute("set_volume", {"level": 150}).ok
    assert audio.level == 30


def test_adjust_volume_clamps() -> None:
    audio = FakeAudio(level=95)
    assert "to 100%" in make(audio).execute("adjust_volume", {"by": 10}).content
    audio.level = 5
    assert "from 5% to 0%" in make(audio).execute("adjust_volume", {"by": -20}).content


def test_mute_warns_that_replies_go_silent() -> None:
    audio = FakeAudio()
    reg = make(audio)
    assert "won't hear your spoken replies" in reg.execute("set_mute", {"mute": True}).content
    assert audio.muted
    assert "while muted" not in reg.execute("set_volume", {"level": 40}).content
    assert "Sound is muted" in reg.execute("set_volume", {"level": 40}).content
    assert reg.execute("set_mute", {"mute": False}).content == "Unmuted. Volume is 40%."
    assert reg.execute("get_volume", {}).content == "Volume is 40%."


def test_audio_errors_become_tool_errors() -> None:
    result = make(FakeAudio(broken=True)).execute("set_volume", {"level": 10})
    assert not result.ok and "isn't available" in result.content


def test_only_one_capability_line_for_volume() -> None:
    summaries = [t.summary for t in build_media_tools(FakeAudio()) if t.summary]
    assert len(summaries) == 2


def test_core_audio_reads_the_real_device() -> None:
    """Read-only check against the real default playback device."""
    audio = CoreAudio()
    level = audio.get_level()
    assert 0 <= level <= 100
    assert isinstance(audio.get_mute(), bool)
