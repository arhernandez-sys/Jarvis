"""Spotify Web API: search and play, your playlists, like the current song.

Requires Spotify Premium (Spotify's rule for developer apps since February 2026) and your
own app at https://developer.spotify.com/dashboard with the redirect URI below.

    uv run python -m app.spotify setup     # paste your Client ID, then log in once
    uv run python -m app.spotify status
    uv run python -m app.spotify logout    # deletes the stored token

Auth is Authorization Code + PKCE (no client secret). The refresh token is encrypted with
Windows DPAPI (only your Windows account can decrypt it) and never logged or printed.
"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import hmac
import http.server
import json
import secrets
import sys
import time
import webbrowser
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

from app.config import PROJECT_ROOT

AUTH_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
API = "https://api.spotify.com/v1"
PORT = 8765
REDIRECT_URI = f"http://127.0.0.1:{PORT}/callback"  # Spotify allows http only for loopback
SCOPES = (
    "user-read-playback-state user-modify-playback-state user-read-currently-playing "
    "playlist-read-private user-library-modify"
)
DATA = PROJECT_ROOT / "data"
CONFIG_FILE = DATA / "spotify.json"  # client ID only (not a secret)
TOKEN_FILE = DATA / "spotify_token.bin"  # DPAPI-encrypted refresh token


class SpotifyError(Exception):
    """Message is safe to show the user (never contains tokens)."""


# --- DPAPI (CryptProtectData) ------------------------------------------------------------


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data: bytes, protect: bool) -> bytes:
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32")
    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = _Blob()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    # (in, description, entropy, reserved, prompt, flags=UI_FORBIDDEN, out)
    if not fn(ctypes.byref(blob_in), None, None, None, None, 0x1, ctypes.byref(blob_out)):
        raise SpotifyError("Windows couldn't decrypt the Spotify login; run setup again.")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def protect(data: bytes) -> bytes:
    return _dpapi(data, True)


def unprotect(data: bytes) -> bytes:
    return _dpapi(data, False)


# --- PKCE login --------------------------------------------------------------------------


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:128]  # 43-128 chars of [A-Za-z0-9_-]
    return verifier, pkce_challenge(verifier)


def pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def authorize_url(client_id: str, challenge: str, state: str) -> str:
    return AUTH_URL + "?" + urlencode(
        {
            "client_id": client_id, "response_type": "code", "redirect_uri": REDIRECT_URI,
            "code_challenge_method": "S256", "code_challenge": challenge, "state": state,
            "scope": SCOPES,
        }
    )  # fmt: skip


def wait_for_code(state: str, timeout_s: float = 180) -> str:
    """Serve one OAuth callback on 127.0.0.1 and return the code (state must match)."""
    result: dict[str, str] = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            url = urlsplit(self.path)
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            ok = url.path == "/callback" and hmac.compare_digest(q.get("state", ""), state)
            if ok and "code" in q:
                result["code"] = q["code"]
                msg = "Jarvis is connected to Spotify. You can close this tab."
            elif ok:
                result["error"] = q.get("error", "unknown error")
                msg = "Spotify login was cancelled or failed. You can close this tab."
            else:
                msg = "Invalid request."
            body = f"<html><body><p>{msg}</p></body></html>".encode()
            self.send_response(200 if ok else 400)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: Any) -> None:  # the URL contains the code: don't log
            pass

    server = http.server.HTTPServer(("127.0.0.1", PORT), Handler)
    server.timeout = 1
    deadline = time.monotonic() + timeout_s
    try:
        while not result and time.monotonic() < deadline:
            server.handle_request()
    finally:
        server.server_close()
    if "code" not in result:
        raise SpotifyError(f"Spotify login didn't complete ({result.get('error', 'timed out')}).")
    return result["code"]


# --- token store + API client ------------------------------------------------------------


@dataclass
class Store:
    config_file: Path = CONFIG_FILE
    token_file: Path = TOKEN_FILE

    def client_id(self) -> str:
        try:
            return str(json.loads(self.config_file.read_text(encoding="utf-8"))["client_id"])
        except (OSError, ValueError, KeyError) as exc:
            raise SpotifyError("Spotify isn't set up. Run: python -m app.spotify setup") from exc

    def save_client_id(self, client_id: str) -> None:
        self.config_file.parent.mkdir(parents=True, exist_ok=True)
        self.config_file.write_text(json.dumps({"client_id": client_id}), encoding="utf-8")

    def refresh_token(self) -> str:
        try:
            return unprotect(self.token_file.read_bytes()).decode("utf-8")
        except OSError as exc:
            raise SpotifyError(
                "Not logged in to Spotify. Run: python -m app.spotify setup"
            ) from exc

    def save_refresh_token(self, token: str) -> None:
        self.token_file.parent.mkdir(parents=True, exist_ok=True)
        self.token_file.write_bytes(protect(token.encode("utf-8")))

    def logged_in(self) -> bool:
        return self.config_file.exists() and self.token_file.exists()

    def logout(self) -> bool:
        existed = self.token_file.exists()
        self.token_file.unlink(missing_ok=True)
        return existed


ERRORS = {
    "PREMIUM_REQUIRED": "Spotify says this needs a Premium account.",
    "NO_ACTIVE_DEVICE": "No Spotify device is active. Open Spotify and try again.",
}


class SpotifyClient:
    def __init__(self, store: Store | None = None, http: httpx.Client | None = None) -> None:
        self._store = store or Store()
        self._http = http or httpx.Client(timeout=15)
        self._access = ""
        self._expires = 0.0

    def __repr__(self) -> str:
        return "SpotifyClient(tokens=***)"

    def _token(self, force: bool = False) -> str:
        if self._access and not force and time.monotonic() < self._expires - 60:
            return self._access
        data = self._token_request(
            {"grant_type": "refresh_token", "refresh_token": self._store.refresh_token(),
             "client_id": self._store.client_id()}
        )  # fmt: skip
        self._access = str(data["access_token"])
        self._expires = time.monotonic() + float(data.get("expires_in", 3600))
        if data.get("refresh_token"):  # Spotify may rotate it; keep the newest
            self._store.save_refresh_token(str(data["refresh_token"]))
        return self._access

    def _token_request(self, form: dict[str, str]) -> dict[str, Any]:
        try:
            resp = self._http.post(TOKEN_URL, data=form)
        except httpx.HTTPError as exc:
            raise SpotifyError("Couldn't reach Spotify. Is the internet up?") from exc
        if resp.status_code != 200:
            raise SpotifyError(
                "Spotify rejected the login (it may have been revoked). Run setup again."
            )
        data = resp.json()
        if not isinstance(data, dict) or "access_token" not in data:
            raise SpotifyError("Spotify sent an unreadable login reply.")
        return data

    def exchange_code(self, code: str, verifier: str) -> None:
        data = self._token_request(
            {"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT_URI,
             "client_id": self._store.client_id(), "code_verifier": verifier}
        )  # fmt: skip
        if not data.get("refresh_token"):
            raise SpotifyError("Spotify didn't return a refresh token.")
        self._store.save_refresh_token(str(data["refresh_token"]))

    def request(self, method: str, path: str, **kw: Any) -> Any:
        for attempt in (0, 1):
            try:
                resp = self._http.request(
                    method, API + path,
                    headers={"Authorization": f"Bearer {self._token(force=attempt == 1)}"}, **kw,
                )  # fmt: skip
            except httpx.HTTPError as exc:
                raise SpotifyError("Couldn't reach Spotify. Is the internet up?") from exc
            if resp.status_code == 401 and attempt == 0:
                continue  # access token expired early: refresh once
            break
        if resp.status_code == 429:
            raise SpotifyError("Spotify is rate-limiting requests; try again in a minute.")
        if resp.status_code >= 400:
            reason = ""
            try:
                err = resp.json().get("error", {})
                reason = err.get("reason", "") if isinstance(err, dict) else ""
            except ValueError:
                pass
            raise SpotifyError(
                ERRORS.get(reason, f"Spotify returned an error ({resp.status_code}).")
            )
        if resp.status_code == 204 or not resp.content:
            return None
        try:
            return resp.json()
        except ValueError as exc:
            raise SpotifyError("Spotify sent an unreadable reply.") from exc


# --- CLI -------------------------------------------------------------------------------------


def login(store: Store) -> None:
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(24)
    url = authorize_url(store.client_id(), challenge, state)
    print("Opening Spotify in your browser to approve access...")
    webbrowser.open(url)
    code = wait_for_code(state)
    SpotifyClient(store).exchange_code(code, verifier)


def main(argv: list[str]) -> int:
    store = Store()
    cmd = argv[0] if argv else "status"
    try:
        if cmd == "setup":
            print("1. Open https://developer.spotify.com/dashboard and create an app.")
            print(f"2. Redirect URI: {REDIRECT_URI}   API: Web API.")
            print("3. Copy the app's Client ID (not the secret; Jarvis doesn't need it).")
            client_id = input("Client ID: ").strip()
            if not (len(client_id) == 32 and all(c in "0123456789abcdef" for c in client_id)):
                print("That doesn't look like a Spotify Client ID (32 hex characters).")
                return 1
            store.save_client_id(client_id)
            login(store)
            me = SpotifyClient(store).request("GET", "/me")
            print(f"Connected as {me.get('display_name') or 'your Spotify account'}.")
            print("Restart Jarvis to use it: uv run python -m app.startup stop; ... start")
        elif cmd == "logout":
            print("Logged out." if store.logout() else "Wasn't logged in.")
        elif cmd == "status":
            if not store.logged_in():
                print("Spotify is not connected. Run: uv run python -m app.spotify setup")
            else:
                me = SpotifyClient(store).request("GET", "/me")
                print(f"Connected as {me.get('display_name') or 'your Spotify account'}.")
        else:
            print("usage: python -m app.spotify setup | status | logout")
            return 2
    except SpotifyError as exc:
        print(f"[error] {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
