"""Media keys and master volume (Windows), with no extra dependencies.

Media keys go to whichever app Windows routes them to (the browser tab or player that last
played). Jarvis can't see what's playing, so results say which key was sent, not "paused".
Volume uses the Core Audio IAudioEndpointVolume COM interface through ctypes.
"""

from __future__ import annotations

import ctypes
import logging
from ctypes import POINTER, byref, c_float, c_int, c_uint, c_void_p
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from app.now_playing import BROWSERS, Action, MediaSession, SmtcMedia, settle
from app.tools.registry import Tool, ToolError

log = logging.getLogger(__name__)
VK = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2}
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP = 0x0001, 0x0002


class Audio(Protocol):
    def get_level(self) -> int: ...  # 0-100
    def set_level(self, level: int) -> None: ...
    def get_mute(self) -> bool: ...
    def set_mute(self, mute: bool) -> None: ...


def press_media_key(vk: int) -> None:
    user32 = ctypes.WinDLL("user32")
    user32.keybd_event(vk, 0, KEYEVENTF_EXTENDEDKEY, 0)
    user32.keybd_event(vk, 0, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP, 0)


# --- Core Audio via raw COM vtables -------------------------------------------------------


class _GUID(ctypes.Structure):
    _fields_ = [("d1", c_uint), ("d2", ctypes.c_ushort), ("d3", ctypes.c_ushort),
                ("d4", ctypes.c_ubyte * 8)]  # fmt: skip

    @classmethod
    def parse(cls, text: str) -> _GUID:
        g = cls()
        ole32 = ctypes.WinDLL("ole32")
        if ole32.CLSIDFromString(ctypes.c_wchar_p("{" + text + "}"), byref(g)) != 0:
            raise ValueError(text)
        return g


CLSID_MMDeviceEnumerator = "BCDE0395-E52F-467C-8E3D-C4579291692E"
IID_IMMDeviceEnumerator = "A95664D2-9614-4F35-A746-DE8DB63617E6"
IID_IAudioEndpointVolume = "5CDF2C82-841E-4546-9722-0CF74078229A"
CLSCTX_ALL = 0x17
E_RENDER, E_MULTIMEDIA = 0, 1
COINIT_APARTMENTTHREADED = 0x2
RPC_E_CHANGED_MODE = -2147417850

# vtable slots (IUnknown takes 0-2)
_RELEASE = 2
_ENUM_GET_DEFAULT = 4  # IMMDeviceEnumerator::GetDefaultAudioEndpoint
_DEVICE_ACTIVATE = 3  # IMMDevice::Activate
_VOL_SET_SCALAR = 7  # IAudioEndpointVolume::SetMasterVolumeLevelScalar
_VOL_GET_SCALAR = 9
_VOL_SET_MUTE = 14
_VOL_GET_MUTE = 15


def _call(obj: c_void_p, slot: int, restype: Any, argtypes: list[Any], *args: Any) -> Any:
    vtable = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
    fn = ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)(vtable[slot])
    return fn(obj, *args)


def _check(hr: int, what: str) -> None:
    if hr < 0:
        raise OSError(f"{what} failed (HRESULT 0x{hr & 0xFFFFFFFF:08X})")


class CoreAudio:
    """Master volume of the default playback device. Opens the COM objects per call:
    the default device can change (headset plugged in) between requests."""

    def _with_volume(self, action: Any) -> Any:
        ole32 = ctypes.WinDLL("ole32")
        hr = ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
        initialized = hr >= 0  # S_OK or S_FALSE: must be balanced by CoUninitialize
        if hr < 0 and hr != RPC_E_CHANGED_MODE:
            _check(hr, "CoInitializeEx")
        enum, device, volume = c_void_p(), c_void_p(), c_void_p()
        try:
            _check(
                ole32.CoCreateInstance(
                    byref(_GUID.parse(CLSID_MMDeviceEnumerator)), None, CLSCTX_ALL,
                    byref(_GUID.parse(IID_IMMDeviceEnumerator)), byref(enum),
                ),
                "CoCreateInstance",
            )  # fmt: skip
            _check(
                _call(enum, _ENUM_GET_DEFAULT, c_int, [c_int, c_int, POINTER(c_void_p)],
                      E_RENDER, E_MULTIMEDIA, byref(device)),
                "GetDefaultAudioEndpoint",
            )  # fmt: skip
            _check(
                _call(device, _DEVICE_ACTIVATE, c_int,
                      [POINTER(_GUID), c_uint, c_void_p, POINTER(c_void_p)],
                      byref(_GUID.parse(IID_IAudioEndpointVolume)), CLSCTX_ALL, None,
                      byref(volume)),
                "Activate",
            )  # fmt: skip
            return action(volume)
        finally:
            for obj in (volume, device, enum):
                if obj.value:
                    _call(obj, _RELEASE, c_uint, [])
            if initialized:
                ole32.CoUninitialize()

    def get_level(self) -> int:
        def get(vol: c_void_p) -> int:
            level = c_float()
            _check(_call(vol, _VOL_GET_SCALAR, c_int, [POINTER(c_float)], byref(level)), "get")
            return round(level.value * 100)

        return int(self._with_volume(get))

    def set_level(self, level: int) -> None:
        self._with_volume(
            lambda vol: _check(
                _call(vol, _VOL_SET_SCALAR, c_int, [c_float, c_void_p], level / 100, None), "set"
            )
        )

    def get_mute(self) -> bool:
        def get(vol: c_void_p) -> bool:
            muted = c_int()
            _check(_call(vol, _VOL_GET_MUTE, c_int, [POINTER(c_int)], byref(muted)), "get mute")
            return bool(muted.value)

        return bool(self._with_volume(get))

    def set_mute(self, mute: bool) -> None:
        self._with_volume(
            lambda vol: _check(
                _call(vol, _VOL_SET_MUTE, c_int, [c_int, c_void_p], int(mute), None), "mute"
            )
        )


# --- tools ---------------------------------------------------------------------------------


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MediaControlArgs(_Args):
    action: Literal["pause", "play", "next", "previous", "stop"] = Field(
        description="pause; play (= resume/unpause); next (= skip); previous (= go back); stop"
    )
    app: Literal["any", "spotify", "browser"] = Field(
        default="any", description="Which player; 'any' = the one Windows considers current"
    )


class MediaBackend(Protocol):
    def sessions(self) -> list[MediaSession]: ...
    def act(self, app_id: str, action: Action) -> bool: ...


class SetVolumeArgs(_Args):
    level: int = Field(ge=0, le=100, description="Volume percent, 0-100")


class AdjustVolumeArgs(_Args):
    by: int = Field(ge=-100, le=100, description="Change in percent, e.g. 10 or -20")


class MuteArgs(_Args):
    mute: bool = Field(description="true to mute, false to unmute")


class NoArgs(_Args):
    pass


def _describe_session(s: MediaSession) -> str:
    what = f"'{s.title}'" + (f" by {s.artist}" if s.artist else "") if s.title else "something"
    return f"{s.app}: {what} ({s.status})"


def build_media_tools(
    audio: Audio | None = None,
    press: Any = press_media_key,
    media: MediaBackend | None = None,
    wait: Any = settle,
) -> list[Tool]:
    vol: Audio = audio or CoreAudio()
    players: MediaBackend = media or SmtcMedia()

    def sessions() -> list[MediaSession]:
        try:
            return players.sessions()
        except Exception as exc:  # WinRT errors surface as OSError or RuntimeError
            log.warning("media sessions unavailable: %s", type(exc).__name__)
            return []

    def pick(found: list[MediaSession], app: str, action: str) -> MediaSession | None:
        if app == "spotify":
            found = [s for s in found if s.app == "Spotify"]
        elif app == "browser":
            found = [s for s in found if s.app in BROWSERS]
        if action == "pause":  # pause what is actually playing, if anything is
            playing = [s for s in found if s.status == "playing"]
            found = playing or found
        elif action == "play":  # resume something paused rather than the current one
            paused = [s for s in found if s.status == "paused"]
            found = [s for s in paused if s.current] or paused or found
        return found[0] if found else None

    def fenced(text: str) -> str:
        # Titles come from websites/players: untrusted text.
        return f"<<<MEDIA\n{text}\nMEDIA>>>"

    def media_control(args: Any) -> str:
        found = sessions()
        target = pick(found, args.app, args.action)
        if target is None:
            if args.app != "any" or found:
                return f"No {args.app} player is open, so nothing was done."
            key = {"pause": "play_pause", "play": "play_pause"}.get(args.action, args.action)
            press(VK[key])
            return (
                "No media session was found, so the play/pause/skip media key was sent "
                "instead. Nothing confirms what happened; don't claim a result."
            )
        if args.action == "pause" and target.status != "playing":
            return f"Nothing was playing. {fenced(_describe_session(target))}"
        if args.action == "play" and target.status == "playing":
            return f"It was already playing. {fenced(_describe_session(target))}"
        if not players.act(target.app_id, args.action):
            return f"{target.app} refused the {args.action} command."
        wait()
        now = next((s for s in sessions() if s.app_id == target.app_id), None)
        state = _describe_session(now) if now else f"{target.app}: closed"
        return f"Sent {args.action} to {target.app}. Now: {fenced(state)}"

    def now_playing(_: Any) -> str:
        found = [s for s in sessions() if s.status in ("playing", "paused", "changing")]
        if not found:
            return "Nothing is playing (no media session is open)."
        return "Media players right now, current first:\n" + fenced(
            "\n".join(_describe_session(s) for s in found)
        )

    vol_tools = _volume_tools(vol)
    return [
        Tool(
            "media_control",
            "Pause, resume (play), skip (next), go back (previous) or stop media in Spotify, a "
            "browser tab (YouTube) or another player. Reports what is playing afterwards.",
            "Pause/resume/skip media in Spotify, YouTube or other players, and say what's "
            "playing (media_control, now_playing).",
            MediaControlArgs,
            media_control,
        ),
        Tool(
            "now_playing",
            "What song or video is playing or paused right now, in which app.",
            "",
            NoArgs,
            now_playing,
        ),
        *vol_tools,
    ]


def _volume_tools(vol: Audio) -> list[Tool]:

    def describe() -> str:
        try:
            level, muted = vol.get_level(), vol.get_mute()
        except OSError as exc:
            raise ToolError(f"The volume control isn't available ({exc}).") from exc
        return f"Volume is {level}%" + (" and MUTED" if muted else "") + "."

    def guarded(fn: Any) -> Any:
        def run(args: Any) -> str:
            try:
                return str(fn(args))
            except OSError as exc:
                raise ToolError(f"The volume control isn't available ({exc}).") from exc

        return run

    def changed(before: int) -> str:
        # Spell out both numbers: given only the new level, the model sometimes re-applied
        # the change itself and announced the wrong figure.
        after = vol.get_level()
        return f"Volume changed from {before}% to {after}%. Say {after}%." + _mute_note(vol)

    def set_volume(args: Any) -> str:
        before = vol.get_level()
        vol.set_level(args.level)
        return changed(before)

    def adjust_volume(args: Any) -> str:
        before = vol.get_level()
        vol.set_level(max(0, min(100, before + args.by)))
        return changed(before)

    def set_mute(args: Any) -> str:
        vol.set_mute(args.mute)
        if args.mute:
            return "Muted. The user won't hear your spoken replies until they unmute."
        return "Unmuted. " + describe()

    def get_volume(_: Any) -> str:
        return describe()

    return [
        Tool(
            "set_volume",
            "Set the computer's master volume to a percentage.",
            "Set, raise, lower, mute or check the system volume (set_volume, adjust_volume, "
            "set_mute, get_volume).",
            SetVolumeArgs,
            guarded(set_volume),
        ),
        Tool(
            "adjust_volume",
            "Raise or lower the master volume by some percent ('turn it up' = 10).",
            "",
            AdjustVolumeArgs,
            guarded(adjust_volume),
        ),
        Tool("set_mute", "Mute or unmute the computer's sound.", "", MuteArgs, guarded(set_mute)),
        Tool("get_volume", "Report the current master volume.", "", NoArgs, guarded(get_volume)),
    ]


def _mute_note(vol: Audio) -> str:
    return " (Sound is muted, so the new level is silent until unmuted.)" if vol.get_mute() else ""
