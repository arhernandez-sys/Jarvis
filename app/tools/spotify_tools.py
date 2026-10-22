"""Spotify tools: play something, play one of your playlists, like the current song."""

from __future__ import annotations

import difflib
import os
import time
from collections.abc import Callable
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from app.memory import looks_secret
from app.spotify import SpotifyError
from app.tools.registry import Tool, ToolError

MAX_PLAYLISTS = 200


class Api(Protocol):
    def request(self, method: str, path: str, **kw: Any) -> Any: ...


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PlayArgs(_Args):
    query: str = Field(
        min_length=1, max_length=100, description="e.g. 'Bad Bunny' or 'Tití Me Preguntó'"
    )
    kind: Literal["track", "artist", "album", "playlist"] = Field(
        default="track", description="track = a song; artist plays their top music"
    )


class PlaylistArgs(_Args):
    name: str = Field(min_length=1, max_length=100, description="Name of the user's own playlist")


class NoArgs(_Args):
    pass


def open_spotify_app() -> None:
    os.startfile("spotify:")  # Windows-only API; the spotify: URI opens the desktop app


def _fence(text: str) -> str:
    return f"<<<SPOTIFY\n{text}\nSPOTIFY>>>"  # titles/names are third-party text


def build_spotify_tools(
    api: Api,
    open_app: Callable[[], None] = open_spotify_app,
    sleep: Callable[[float], None] = time.sleep,
) -> list[Tool]:
    def call(method: str, path: str, **kw: Any) -> Any:
        try:
            return api.request(method, path, **kw)
        except SpotifyError as exc:
            raise ToolError(str(exc)) from exc

    def device_id() -> str:
        """An active device, else this PC's Spotify app (started if needed)."""
        for attempt in range(6):
            devices = (call("GET", "/me/player/devices") or {}).get("devices", [])
            active = [d for d in devices if d.get("is_active")]
            computer = [d for d in devices if d.get("type") == "Computer"]
            chosen = (active or computer or devices or [None])[0]
            if chosen and chosen.get("id"):
                return str(chosen["id"])
            if attempt == 0:
                open_app()
            sleep(2)
        raise ToolError("Spotify isn't open on any device, and it didn't start in time.")

    def start(body: dict[str, Any], what: str) -> str:
        call("PUT", "/me/player/play", params={"device_id": device_id()}, json=body)
        return f"Playing on Spotify: {_fence(what)}"

    def spotify_play(args: Any) -> str:
        if looks_secret(args.query):
            raise ToolError("That query looks like it contains private data; not sent.")
        found = call("GET", "/search", params={"q": args.query, "type": args.kind, "limit": 1})
        items = ((found or {}).get(f"{args.kind}s") or {}).get("items") or []
        item = next((i for i in items if isinstance(i, dict) and i.get("uri")), None)
        if item is None:
            return f"Spotify found no {args.kind} for {args.query!r}."
        name = str(item.get("name", "?"))[:100]
        if args.kind == "track":
            artists = ", ".join(a.get("name", "") for a in item.get("artists", [])[:2])
            return start({"uris": [item["uri"]]}, f"'{name}' by {artists}")
        return start({"context_uri": item["uri"]}, f"{args.kind} '{name}'")

    def spotify_play_my_playlist(args: Any) -> str:
        playlists: list[dict[str, Any]] = []
        offset = 0
        while len(playlists) < MAX_PLAYLISTS:
            page = call("GET", "/me/playlists", params={"limit": 50, "offset": offset}) or {}
            items = [p for p in page.get("items", []) if isinstance(p, dict) and p.get("uri")]
            playlists += items
            if not page.get("next") or not items:
                break
            offset += 50
        if not playlists:
            return "The user has no playlists on Spotify."
        # Matched here on this PC: playlist names never go into a search query.
        names = {str(p.get("name", "")).lower(): p for p in playlists}
        match = difflib.get_close_matches(args.name.lower(), list(names), n=1, cutoff=0.5)
        if not match:
            return f"No playlist matches {args.name!r}."
        playlist = names[match[0]]
        real = str(playlist["name"])[:100]
        played = start({"context_uri": playlist["uri"]}, f"playlist '{real}'")
        return played + " It is the closest match to what was asked; call it by its real name."

    def spotify_like_current(_: Any) -> str:
        now = call("GET", "/me/player/currently-playing") or {}
        item = now.get("item") or {}
        if not item.get("uri") or item.get("type") != "track":
            return "Nothing is playing on Spotify right now."
        call("PUT", "/me/library", json={"uris": [item["uri"]]})
        return f"Added to Liked Songs: {_fence(repr(str(item.get('name', '?'))[:100]))}"

    return [
        Tool(
            "spotify_play",
            "Search Spotify and start playing a song, artist, album or public playlist. "
            "For the user's OWN playlists use spotify_play_my_playlist.",
            "Play songs, artists, albums and the user's playlists on Spotify, and like the "
            "current song (spotify_play, spotify_play_my_playlist, spotify_like_current).",
            PlayArgs,
            spotify_play,
            log_args=False,
            sends_external=True,  # the search text goes to Spotify
        ),
        Tool(
            "spotify_play_my_playlist",
            "Play one of the user's own Spotify playlists by name ('my workout playlist').",
            "",
            PlaylistArgs,
            spotify_play_my_playlist,
            log_args=False,
            reads_private=True,  # the user's playlist names
        ),
        Tool(
            "spotify_like_current",
            "Add the song playing on Spotify to the user's Liked Songs.",
            "",
            NoArgs,
            spotify_like_current,
        ),
    ]
