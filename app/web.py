"""Web search via the Tavily API (https://docs.tavily.com). Queries leave this PC.

The API key comes from the TAVILY_API_KEY environment variable and is never logged,
printed or stored in Settings. Set it without it appearing in shell history:
    uv run python -m app.web --set-key
Try a search:
    uv run python -m app.web --search "weather in Belize City"
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ValidationError

SEARCH_URL = "https://api.tavily.com/search"
KEY_ENV = "TAVILY_API_KEY"
MAX_RESULTS = 5
MAX_SNIPPET_CHARS = 500
Topic = Literal["general", "news"]


class SearchError(Exception):
    """Search failed. Message is safe to show the user (never contains the key)."""


@dataclass(frozen=True)
class SearchResult:
    title: str
    url: str
    content: str
    published: str | None = None

    @property
    def site(self) -> str:
        host = urlsplit(self.url).hostname or ""
        return host.removeprefix("www.")


# Response models: the API's JSON is untrusted input, so only these fields are read.
class _Result(BaseModel):
    title: str = ""
    url: str
    content: str = ""
    published_date: str | None = None


class _Response(BaseModel):
    results: list[_Result] = []


ERRORS = {
    401: "The Tavily API key is missing or invalid. Run: uv run python -m app.web --set-key",
    429: "The search service is rate-limiting requests. Try again in a minute.",
    432: "This month's free search quota is used up.",
    433: "The pay-as-you-go search limit has been reached.",
}


class TavilyClient:
    def __init__(self, api_key: str, http: httpx.Client | None = None) -> None:
        if not api_key:
            raise SearchError(ERRORS[401])
        self._key = api_key
        self._http = http or httpx.Client(timeout=15)

    def __repr__(self) -> str:  # never expose the key in tracebacks or logs
        return "TavilyClient(key=***)"

    def search(
        self, query: str, topic: Topic = "general", include_domains: list[str] | None = None
    ) -> list[SearchResult]:
        body: dict[str, object] = {
            "query": query,
            "topic": topic,
            "search_depth": "basic",  # 1 credit; "advanced" costs 2
            "max_results": MAX_RESULTS,
            "include_answer": False,  # Jarvis answers from the sources itself
            "include_raw_content": False,
        }
        if include_domains:
            body["include_domains"] = include_domains  # restrict mode is the API default
        try:
            resp = self._http.post(
                SEARCH_URL, json=body, headers={"Authorization": f"Bearer {self._key}"}
            )
        except httpx.TimeoutException as exc:
            raise SearchError("The search service took too long to answer.") from exc
        except httpx.HTTPError as exc:
            raise SearchError("Couldn't reach the search service. Is the internet up?") from exc
        if resp.status_code != 200:
            raise SearchError(
                ERRORS.get(resp.status_code, f"Search failed (HTTP {resp.status_code}).")
            )
        try:
            data = _Response.model_validate(resp.json())
        except (ValueError, ValidationError) as exc:
            raise SearchError("The search service sent an unreadable reply.") from exc
        results = []
        for r in data.results[:MAX_RESULTS]:
            if urlsplit(r.url).scheme not in ("http", "https"):
                continue
            snippet = " ".join(r.content.split())[:MAX_SNIPPET_CHARS]
            results.append(SearchResult(r.title.strip()[:150], r.url, snippet, r.published_date))
        return results


def client_from_env() -> TavilyClient | None:
    key = os.environ.get(KEY_ENV, "").strip()
    return TavilyClient(key) if key else None


def _set_user_env(name: str, value: str) -> None:
    """Persist a per-user environment variable (HKCU\\Environment), like setx, without
    the value passing through a shell command line or history."""
    import ctypes
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)
    # Tell Explorer so newly started terminals see it.
    hwnd_broadcast, wm_settingchange, smto_abortifhung = 0xFFFF, 0x001A, 0x0002
    ctypes.windll.user32.SendMessageTimeoutW(
        hwnd_broadcast, wm_settingchange, 0, "Environment", smto_abortifhung, 2000, None
    )


def main(argv: list[str]) -> int:
    if argv[:1] == ["--set-key"]:
        import getpass

        key = getpass.getpass("Paste your Tavily API key (input hidden): ").strip()
        if not key.startswith("tvly-"):
            print("That doesn't look like a Tavily key (they start with 'tvly-'). Not saved.")
            return 1
        _set_user_env(KEY_ENV, key)
        print(f"Saved as user environment variable {KEY_ENV}. Open a NEW terminal to use it.")
        return 0
    if argv[:1] == ["--search"] and len(argv) == 2:
        client = client_from_env()
        if client is None:
            print(f"{KEY_ENV} is not set. Run: uv run python -m app.web --set-key")
            return 1
        try:
            for i, r in enumerate(client.search(argv[1]), 1):
                print(f"[{i}] {r.title} ({r.site}, {r.published or 'no date'})\n    {r.content}")
        except SearchError as exc:
            print(f"[error] {exc}")
            return 1
        return 0
    print('usage: python -m app.web --set-key | --search "query"')
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
