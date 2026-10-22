"""What's playing, via Windows media sessions (SMTC): Spotify, browsers, other players.

Local only: Windows already knows the title/artist each player publishes (the same info as
the volume flyout). Control (pause/play/skip) goes to a specific session, so results can
say what actually happened instead of blindly toggling a media key.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any, Literal

Action = Literal["pause", "play", "next", "previous", "stop"]
# Windows.Media.Control.GlobalSystemMediaTransportControlsSessionPlaybackStatus
STATUS = {0: "closed", 1: "opened", 2: "changing", 3: "stopped", 4: "playing", 5: "paused"}
APP_NAMES = (
    ("spotify", "Spotify"), ("msedge", "Edge"), ("chrome", "Chrome"), ("firefox", "Firefox"),
    ("brave", "Brave"), ("opera", "Opera"), ("vlc", "VLC"), ("zunemusic", "Media Player"),
    ("microsoft.media", "Media Player"),
)  # fmt: skip
BROWSERS = {"Edge", "Chrome", "Firefox", "Brave", "Opera"}


@dataclass(frozen=True)
class MediaSession:
    app_id: str  # Windows app user model ID, used to find the session again
    app: str  # friendly name, e.g. "Spotify"
    title: str
    artist: str
    album: str
    status: str  # playing / paused / stopped / ...
    current: bool  # the session Windows considers current (the volume flyout one)


def friendly_app(app_id: str) -> str:
    lowered = app_id.lower()
    for needle, name in APP_NAMES:
        if needle in lowered:
            return name
    return app_id.rsplit("!", 1)[-1].removesuffix(".exe") or "Unknown app"


class SmtcMedia:
    """Windows media sessions. Each call opens the manager fresh (sessions come and go)."""

    def sessions(self) -> list[MediaSession]:
        return asyncio.run(self._sessions())

    def act(self, app_id: str, action: Action) -> bool:
        return asyncio.run(self._act(app_id, action))

    @staticmethod
    async def _manager() -> Any:
        from winrt.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as Manager,
        )

        return await Manager.request_async()

    async def _sessions(self) -> list[MediaSession]:
        mgr = await self._manager()
        current = mgr.get_current_session()
        current_id = current.source_app_user_model_id if current else ""
        out = []
        for s in mgr.get_sessions():
            props = await s.try_get_media_properties_async()
            status = STATUS.get(int(s.get_playback_info().playback_status), "unknown")
            app_id = s.source_app_user_model_id
            out.append(
                MediaSession(
                    app_id, friendly_app(app_id), props.title or "", props.artist or "",
                    props.album_title or "", status, app_id == current_id,
                )
            )  # fmt: skip
        out.sort(key=lambda m: (not m.current, m.status != "playing"))
        return out

    async def _act(self, app_id: str, action: Action) -> bool:
        mgr = await self._manager()
        for s in mgr.get_sessions():
            if s.source_app_user_model_id == app_id:
                op = {
                    "pause": s.try_pause_async, "play": s.try_play_async,
                    "next": s.try_skip_next_async, "previous": s.try_skip_previous_async,
                    "stop": s.try_stop_async,
                }[action]  # fmt: skip
                return bool(await op())
        return False


def settle(seconds: float = 0.6) -> None:
    """Give the player a moment to update its published state after a command."""
    time.sleep(seconds)
