import json
import re
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from app.spotify import (
    PORT,
    REDIRECT_URI,
    TOKEN_URL,
    SpotifyClient,
    SpotifyError,
    Store,
    authorize_url,
    pkce_challenge,
    pkce_pair,
    protect,
    unprotect,
    wait_for_code,
)
from app.tools.registry import Registry
from app.tools.spotify_tools import build_spotify_tools

CLIENT_ID = "0123456789abcdef0123456789abcdef"
FAKE_REFRESH = "refresh-" + "token-value-123"
FAKE_ACCESS = "access-" + "token-value-456"


# --- PKCE / auth URL ------------------------------------------------------------------


def test_pkce_matches_rfc7636_example() -> None:
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    assert pkce_challenge(verifier) == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"


def test_pkce_pair_is_valid_and_random() -> None:
    v1, c1 = pkce_pair()
    v2, _ = pkce_pair()
    assert 43 <= len(v1) <= 128 and re.fullmatch(r"[A-Za-z0-9_\-]+", v1)
    assert v1 != v2 and c1 == pkce_challenge(v1)


def test_authorize_url() -> None:
    q = parse_qs(urlsplit(authorize_url(CLIENT_ID, "chal", "st8")).query)
    assert q["redirect_uri"] == [REDIRECT_URI] and REDIRECT_URI.startswith("http://127.0.0.1:")
    assert q["code_challenge_method"] == ["S256"] and q["state"] == ["st8"]
    assert "client_secret" not in q


# --- DPAPI + store -------------------------------------------------------------------------


def test_dpapi_round_trip() -> None:
    blob = protect(b"secret refresh token")
    assert b"secret" not in blob
    assert unprotect(blob) == b"secret refresh token"


def test_store_encrypts_refresh_token(tmp_path: Path) -> None:
    store = Store(tmp_path / "spotify.json", tmp_path / "token.bin")
    assert not store.logged_in()
    with pytest.raises(SpotifyError, match="setup"):
        store.client_id()
    store.save_client_id(CLIENT_ID)
    store.save_refresh_token(FAKE_REFRESH)
    assert FAKE_REFRESH.encode() not in (tmp_path / "token.bin").read_bytes()
    assert store.refresh_token() == FAKE_REFRESH and store.logged_in()
    assert store.logout() and not store.logged_in()


# --- OAuth callback server (real socket) ------------------------------------------------


def _hit(path: str, results: list[int]) -> None:
    for _ in range(50):  # wait for the server to start listening
        try:
            results.append(httpx.get(f"http://127.0.0.1:{PORT}{path}", timeout=2).status_code)
            return
        except httpx.ConnectError:
            time.sleep(0.05)


def test_callback_rejects_wrong_state_then_accepts_right_one() -> None:
    statuses: list[int] = []

    def client() -> None:
        _hit("/callback?code=EVIL&state=wrong", statuses)
        _hit("/callback?code=GOOD&state=right-state", statuses)

    t = threading.Thread(target=client)
    t.start()
    code = wait_for_code("right-state", timeout_s=10)
    t.join()
    assert code == "GOOD" and statuses == [400, 200]


def test_callback_reports_denied_login() -> None:
    t = threading.Thread(target=_hit, args=("/callback?error=access_denied&state=s", []))
    t.start()
    with pytest.raises(SpotifyError, match="access_denied"):
        wait_for_code("s", timeout_s=10)
    t.join()


# --- API client --------------------------------------------------------------------------


def make_client(tmp_path: Path, handler: Any) -> tuple[SpotifyClient, Store]:
    store = Store(tmp_path / "spotify.json", tmp_path / "token.bin")
    store.save_client_id(CLIENT_ID)
    store.save_refresh_token(FAKE_REFRESH)
    http = httpx.Client(transport=httpx.MockTransport(handler))
    return SpotifyClient(store, http), store


def test_refresh_then_call_and_rotation(tmp_path: Path) -> None:
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if str(req.url) == TOKEN_URL:
            form = parse_qs(req.content.decode())
            assert form["grant_type"] == ["refresh_token"]
            assert form["refresh_token"] == [FAKE_REFRESH] and form["client_id"] == [CLIENT_ID]
            assert "client_secret" not in form
            return httpx.Response(
                200,
                json={"access_token": FAKE_ACCESS, "expires_in": 3600, "refresh_token": "new-r"},
            )
        seen.append(req.headers["Authorization"])
        return httpx.Response(200, json={"display_name": "Arturo"})

    client, store = make_client(tmp_path, handler)
    assert client.request("GET", "/me") == {"display_name": "Arturo"}
    client.request("GET", "/me")  # cached access token, no second refresh
    assert seen == [f"Bearer {FAKE_ACCESS}"] * 2
    assert store.refresh_token() == "new-r"
    assert FAKE_ACCESS not in repr(client)


def test_401_triggers_one_refresh_and_retry(tmp_path: Path) -> None:
    calls = {"token": 0, "api": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        if str(req.url) == TOKEN_URL:
            calls["token"] += 1
            return httpx.Response(200, json={"access_token": f"a{calls['token']}"})
        calls["api"] += 1
        return httpx.Response(401 if calls["api"] == 1 else 204)

    client, _ = make_client(tmp_path, handler)
    assert client.request("PUT", "/me/player/play") is None
    assert calls == {"token": 2, "api": 2}


@pytest.mark.parametrize(
    ("status", "body", "message"),
    [
        (403, {"error": {"status": 403, "reason": "PREMIUM_REQUIRED"}}, "Premium"),
        (404, {"error": {"status": 404, "reason": "NO_ACTIVE_DEVICE"}}, "No Spotify device"),
        (429, {}, "rate-limiting"),
        (500, {}, "error \\(500\\)"),
    ],
)
def test_api_errors(tmp_path: Path, status: int, body: dict[str, Any], message: str) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if str(req.url) == TOKEN_URL:
            return httpx.Response(200, json={"access_token": FAKE_ACCESS})
        return httpx.Response(status, json=body)

    client, _ = make_client(tmp_path, handler)
    with pytest.raises(SpotifyError, match=message) as exc:
        client.request("GET", "/me")
    assert FAKE_ACCESS not in str(exc.value) and FAKE_REFRESH not in str(exc.value)


def test_revoked_refresh_token(tmp_path: Path) -> None:
    client, _ = make_client(tmp_path, lambda req: httpx.Response(400, json={"error": "x"}))
    with pytest.raises(SpotifyError, match="setup again"):
        client.request("GET", "/me")


# --- tools -------------------------------------------------------------------------------


class FakeApi:
    def __init__(self, responses: dict[tuple[str, str], Any]) -> None:
        self.responses = responses
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def request(self, method: str, path: str, **kw: Any) -> Any:
        self.calls.append((method, path, kw))
        value = self.responses.get((method, path))
        return value(len(self.calls)) if callable(value) else value


PC = {"id": "pc1", "type": "Computer", "is_active": False, "name": "ARTHD-PC"}
TRACK = {"uri": "spotify:track:1", "name": "Tití Me Preguntó", "artists": [{"name": "Bad Bunny"}]}


def tools(api: FakeApi, opened: list[int] | None = None) -> Registry:
    o = opened if opened is not None else []
    reg = Registry(build_spotify_tools(api, open_app=lambda: o.append(1), sleep=lambda s: None))
    reg.begin_turn()
    return reg


def test_play_track_on_this_pc() -> None:
    api = FakeApi({
        ("GET", "/search"): {"tracks": {"items": [TRACK]}},
        ("GET", "/me/player/devices"): {"devices": [PC]},
    })  # fmt: skip
    result = tools(api).execute("spotify_play", {"query": "titi me pregunto"})
    assert result.ok and "'Tití Me Preguntó' by Bad Bunny" in result.content
    method, path, kw = api.calls[-1]
    assert (method, path) == ("PUT", "/me/player/play")
    assert kw == {"params": {"device_id": "pc1"}, "json": {"uris": ["spotify:track:1"]}}
    assert api.calls[0][2]["params"] == {"q": "titi me pregunto", "type": "track", "limit": 1}


def test_artist_plays_as_context() -> None:
    artist = {"uri": "spotify:artist:9", "name": "Bad Bunny"}
    api = FakeApi({
        ("GET", "/search"): {"artists": {"items": [artist]}},
        ("GET", "/me/player/devices"): {"devices": [PC]},
    })  # fmt: skip
    tools(api).execute("spotify_play", {"query": "Bad Bunny", "kind": "artist"})
    assert api.calls[-1][2]["json"] == {"context_uri": "spotify:artist:9"}


def test_opens_spotify_when_no_device() -> None:
    api = FakeApi({
        ("GET", "/search"): {"tracks": {"items": [TRACK]}},
        ("GET", "/me/player/devices"): lambda n: {"devices": [PC] if n >= 4 else []},
    })  # fmt: skip
    opened: list[int] = []
    assert tools(api, opened).execute("spotify_play", {"query": "x"}).ok
    assert opened == [1]


def test_gives_up_if_spotify_never_appears() -> None:
    api = FakeApi({
        ("GET", "/search"): {"tracks": {"items": [TRACK]}},
        ("GET", "/me/player/devices"): {"devices": []},
    })  # fmt: skip
    result = tools(api).execute("spotify_play", {"query": "x"})
    assert not result.ok and "didn't start" in result.content


def test_nothing_found_and_secret_query() -> None:
    api = FakeApi({("GET", "/search"): {"tracks": {"items": []}}})
    assert "found no track" in tools(api).execute("spotify_play", {"query": "zzqx"}).content
    reg = tools(FakeApi({}))
    assert not reg.execute("spotify_play", {"query": "my password is hunter2"}).ok


def test_my_playlist_is_matched_locally() -> None:
    playlists = [
        {"uri": "spotify:playlist:a", "name": "Gym Workout 2026"},
        {"uri": "spotify:playlist:b", "name": "Chill Sunday"},
    ]
    api = FakeApi({
        ("GET", "/me/playlists"): {"items": playlists, "next": None},
        ("GET", "/me/player/devices"): {"devices": [PC]},
    })  # fmt: skip
    result = tools(api).execute("spotify_play_my_playlist", {"name": "workout"})
    assert result.ok and "Gym Workout 2026" in result.content
    assert api.calls[-1][2]["json"] == {"context_uri": "spotify:playlist:a"}
    sent = json.dumps([c[2] for c in api.calls])
    assert "workout" not in sent.lower().replace("gym workout 2026", "")  # name never sent


def test_like_current_uses_library_endpoint() -> None:
    api = FakeApi({("GET", "/me/player/currently-playing"): {"item": {**TRACK, "type": "track"}}})
    result = tools(api).execute("spotify_like_current", {})
    assert result.ok and "Liked Songs" in result.content
    assert api.calls[-1] == ("PUT", "/me/library", {"json": {"uris": ["spotify:track:1"]}})
    nothing = FakeApi({("GET", "/me/player/currently-playing"): None})
    assert "Nothing is playing" in tools(nothing).execute("spotify_like_current", {}).content


def test_spotify_errors_become_tool_errors() -> None:
    class Failing(FakeApi):
        def request(self, method: str, path: str, **kw: Any) -> Any:
            raise SpotifyError("Spotify says this needs a Premium account.")

    result = tools(Failing({})).execute("spotify_play", {"query": "x"})
    assert not result.ok and "Premium" in result.content


def test_search_counts_as_external() -> None:
    by_name = {t.name: t for t in build_spotify_tools(FakeApi({}))}
    assert by_name["spotify_play"].sends_external
    assert by_name["spotify_play_my_playlist"].reads_private
