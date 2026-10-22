"""YouTube: open a search results page, or find and open a specific video.

URLs are always built in code. A video found by web search is reduced to its 11-character
ID and a canonical watch URL is rebuilt, so no URL from the web is opened as given.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, quote_plus, urlsplit

from pydantic import BaseModel, ConfigDict, Field

from app.memory import looks_secret
from app.tools.builtin import Opener
from app.tools.registry import Tool, ToolError
from app.tools.web_tools import Searcher
from app.web import SearchError

RESULTS_URL = "https://www.youtube.com/results?search_query="
WATCH_URL = "https://www.youtube.com/watch?v="
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}


class YouTubeArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(
        min_length=2,
        max_length=100,
        description="What to look for on YouTube, e.g. 'lofi hip hop' or 'MKBHD latest video'",
    )


def video_id(url: str) -> str | None:
    """The video ID from a youtube.com/watch?v=, youtu.be/ or /shorts/ URL, else None."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https"):
        return None
    candidate = ""
    if host in YOUTUBE_HOSTS and parts.path == "/watch":
        candidate = (parse_qs(parts.query).get("v") or [""])[0]
    elif host in YOUTUBE_HOSTS and parts.path.startswith("/shorts/"):
        candidate = parts.path.split("/")[2]
    elif host == "youtu.be":
        candidate = parts.path.lstrip("/").split("/")[0]
    return candidate if VIDEO_ID.fullmatch(candidate) else None


def build_youtube_tools(opener: Opener, searcher: Searcher | None) -> list[Tool]:
    def check(query: str) -> None:
        if looks_secret(query):
            raise ToolError("That query looks like it contains private data; not sent.")

    def youtube_search(args: Any) -> str:
        check(args.query)
        opener(RESULTS_URL + quote_plus(args.query))
        return f"Opened YouTube search results for {args.query!r} in the browser."

    tools = [
        Tool(
            "youtube_search",
            "Open YouTube's search results for a query in the browser, so the user can pick.",
            "Search YouTube in the browser (youtube_search).",
            YouTubeArgs,
            youtube_search,
            log_args=False,
            sends_external=True,
        )
    ]
    if searcher is None:
        return tools

    def play_youtube(args: Any) -> str:
        check(args.query)
        try:
            results = searcher.search(args.query, include_domains=["youtube.com"])
        except SearchError as exc:
            raise ToolError(str(exc)) from exc
        for r in results:
            vid = video_id(r.url)
            if vid:
                opener(WATCH_URL + vid)
                # The title is web content; keep it short and fenced.
                return (
                    "Opened this YouTube video in the browser (autoplay depends on the "
                    f"browser): <<<WEB {r.title[:100]} WEB>>>"
                )
        opener(RESULTS_URL + quote_plus(args.query))
        return "No single matching video was found, so YouTube search results were opened."

    tools.append(
        Tool(
            "play_youtube",
            "Find the best-matching YouTube video for a request and open it in the browser. "
            "Use when the user wants to watch or play something specific.",
            "Find and open a specific YouTube video (play_youtube); it may not be the exact "
            "one meant, and playback can't be controlled.",
            YouTubeArgs,
            play_youtube,
            log_args=False,
            sends_external=True,
        )
    )
    return tools
