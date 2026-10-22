from dataclasses import replace

import pytest

from app.now_playing import MediaSession, friendly_app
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


class FakeMedia:
    """Players that change state when commanded, like real sessions."""

    def __init__(self, sessions: list[MediaSession]) -> None:
        self.list = sessions
        self.acted: list[tuple[str, str]] = []

    def sessions(self) -> list[MediaSession]:
        return list(self.list)

    def act(self, app_id: str, action: str) -> bool:
        self.acted.append((app_id, action))
        new = {"pause": "paused", "play": "playing", "stop": "stopped"}.get(action)
        self.list = [replace(m, status=new) if new and m.app_id == app_id else m for m in self.list]
        return True


SPOTIFY = MediaSession("Spotify.exe", "Spotify", "CRAZYZ", "Fuerza Regida", "", "paused", True)
YOUTUBE = MediaSession("Chrome", "Chrome", "Lofi beats", "Lofi Girl", "", "playing", False)


def make(
    audio: FakeAudio, pressed: list[int] | None = None, media: FakeMedia | None = None
) -> Registry:
    keys = pressed if pressed is not None else []
    return Registry(
        build_media_tools(audio, press=keys.append, media=media or FakeMedia([]), wait=lambda: None)
    )


def test_pause_targets_what_is_actually_playing() -> None:
    media = FakeMedia([SPOTIFY, YOUTUBE])
    result = make(FakeAudio(), media=media).execute("media_control", {"action": "pause"})
    assert media.acted == [("Chrome", "pause")]
    assert "Sent pause to Chrome. Now:" in result.content
    assert "'Lofi beats' by Lofi Girl (paused)" in result.content and "<<<MEDIA" in result.content


def test_resume_prefers_the_paused_current_player() -> None:
    media = FakeMedia([SPOTIFY, YOUTUBE])
    result = make(FakeAudio(), media=media).execute("media_control", {"action": "play"})
    assert media.acted == [("Spotify.exe", "play")]
    assert "Spotify: 'CRAZYZ' by Fuerza Regida (playing)" in result.content


def test_pause_when_nothing_plays_does_nothing() -> None:
    media = FakeMedia([SPOTIFY])
    result = make(FakeAudio(), media=media).execute("media_control", {"action": "pause"})
    assert result.content.startswith("Nothing was playing.") and media.acted == []


def test_app_filter() -> None:
    media = FakeMedia([YOUTUBE])
    reg = make(FakeAudio(), media=media)
    assert (
        "No spotify player is open"
        in reg.execute("media_control", {"action": "next", "app": "spotify"}).content
    )
    reg.execute("media_control", {"action": "next", "app": "browser"})
    assert media.acted == [("Chrome", "next")]


@pytest.mark.parametrize(("action", "key"), [("pause", "play_pause"), ("next", "next")])
def test_falls_back_to_media_keys_without_sessions(action: str, key: str) -> None:
    pressed: list[int] = []
    result = make(FakeAudio(), pressed).execute("media_control", {"action": action})
    assert pressed == [VK[key]] and "don't claim a result" in result.content


def test_unknown_media_action_rejected() -> None:
    pressed: list[int] = []
    assert not make(FakeAudio(), pressed).execute("media_control", {"action": "eject"}).ok
    assert pressed == []


def test_now_playing() -> None:
    reg = make(FakeAudio(), media=FakeMedia([SPOTIFY, YOUTUBE]))
    content = reg.execute("now_playing", {}).content
    assert "Spotify: 'CRAZYZ' by Fuerza Regida (paused)" in content
    assert "Chrome: 'Lofi beats' by Lofi Girl (playing)" in content
    assert "Nothing is playing" in make(FakeAudio()).execute("now_playing", {}).content


def test_broken_media_backend_degrades_to_keys() -> None:
    class Broken(FakeMedia):
        def sessions(self) -> list[MediaSession]:
            raise OSError("WinRT unavailable")

    pressed: list[int] = []
    reg = make(FakeAudio(), pressed, media=Broken([]))
    assert reg.execute("media_control", {"action": "next"}).ok and pressed == [VK["next"]]


def test_friendly_app_names() -> None:
    assert friendly_app("SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify") == "Spotify"
    assert friendly_app("MSEdge") == "Edge"
    assert friendly_app("Chrome") == "Chrome"
    assert friendly_app("SomeVendor.Player!App") == "App"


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
    tools = build_media_tools(FakeAudio(), media=FakeMedia([]))
    summaries = [t.summary for t in tools if t.summary]
    assert len(summaries) == 2


def test_core_audio_reads_the_real_device() -> None:
    """Read-only check against the real default playback device."""
    audio = CoreAudio()
    level = audio.get_level()
    assert 0 <= level <= 100
    assert isinstance(audio.get_mute(), bool)
