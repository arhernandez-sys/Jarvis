import ctypes
import sys
import time

import pytest

from app import console_keys
from app.console_keys import Key, KeyWatcher


class FakeKeys:
    def __init__(self, presses: list[Key | None]) -> None:
        self.presses = presses
        self.flushed = False

    def flush(self) -> None:
        self.flushed = True

    def poll(self) -> Key | None:
        return self.presses.pop(0) if self.presses else None


def wait_for(cond: object, timeout: float = 1.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end and not cond():  # type: ignore[operator]
        time.sleep(0.01)


def test_enter_stops_speech_and_requests_listening() -> None:
    stopped: list[bool] = []
    source = FakeKeys([None, None, "enter"])
    with KeyWatcher(lambda: stopped.append(True), source, interval=0.001) as w:
        wait_for(lambda: stopped)
    assert source.flushed  # stale input (e.g. the Enter key-up) is discarded first
    assert stopped == [True]
    assert w.listen_requested is True


def test_esc_stops_speech_without_listening() -> None:
    stopped: list[bool] = []
    with KeyWatcher(lambda: stopped.append(True), FakeKeys(["esc"]), interval=0.001) as w:
        wait_for(lambda: stopped)
    assert stopped == [True]
    assert w.listen_requested is False


def test_no_keys_means_no_stop_and_no_listen() -> None:
    stopped: list[bool] = []
    with KeyWatcher(lambda: stopped.append(True), FakeKeys([]), interval=0.001) as w:
        time.sleep(0.05)
    assert stopped == []
    assert w.listen_requested is False


def test_watcher_is_inert_without_key_source_or_speech() -> None:
    with KeyWatcher(None, FakeKeys(["enter"])) as w:
        time.sleep(0.02)
    assert w.listen_requested is False
    with KeyWatcher(lambda: None, None) as w:
        time.sleep(0.02)
    assert w.listen_requested is False


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 console API")
def test_input_record_layout_matches_win32() -> None:
    # INPUT_RECORD is 20 bytes: WORD EventType + padding + 16-byte event union.
    assert ctypes.sizeof(console_keys._InputRecord) == 20
    assert console_keys._InputRecord.Event.offset == 4


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 console API")
def test_default_source_is_none_without_a_console(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_console() -> None:
        raise OSError("stdin is not an interactive console")

    monkeypatch.setattr(console_keys, "Win32ConsoleKeys", no_console)
    assert console_keys.default_key_source() is None
