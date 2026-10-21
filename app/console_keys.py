"""Detect Enter/Esc presses while Jarvis is talking, without blocking or stealing input.

Diagnostic:  uv run python -m app.console_keys

Uses the Win32 console input API directly. msvcrt.kbhit() proved unreliable: non-key
console events (focus, mouse, the key-up of the Enter that submitted the prompt) can make
it report a key, and the following getwch() then blocks and swallows the next real press.
"""

from __future__ import annotations

import ctypes
import logging
import sys
import threading
import time
from collections.abc import Callable
from types import TracebackType
from typing import Literal, Protocol

log = logging.getLogger(__name__)

Key = Literal["enter", "esc"]


class KeySource(Protocol):
    def flush(self) -> None: ...
    def poll(self) -> Key | None: ...


if sys.platform == "win32":
    from ctypes import wintypes

    _KEY_EVENT = 0x0001
    _VK = {0x0D: "enter", 0x1B: "esc"}

    class _KeyEventRecord(ctypes.Structure):
        _fields_ = [
            ("bKeyDown", wintypes.BOOL),
            ("wRepeatCount", wintypes.WORD),
            ("wVirtualKeyCode", wintypes.WORD),
            ("wVirtualScanCode", wintypes.WORD),
            ("uChar", wintypes.WCHAR),
            ("dwControlKeyState", wintypes.DWORD),
        ]

    class _EventUnion(ctypes.Union):
        _fields_ = [("KeyEvent", _KeyEventRecord), ("_pad", ctypes.c_byte * 16)]

    class _InputRecord(ctypes.Structure):
        _fields_ = [("EventType", wintypes.WORD), ("Event", _EventUnion)]

    class Win32ConsoleKeys:
        """Non-blocking reader of key-down events from the attached console."""

        def __init__(self) -> None:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            self._k32 = k32
            self._handle = k32.GetStdHandle(-10)  # STD_INPUT_HANDLE
            count = wintypes.DWORD()
            if not k32.GetNumberOfConsoleInputEvents(self._handle, ctypes.byref(count)):
                raise OSError("stdin is not an interactive console")

        def flush(self) -> None:
            self._k32.FlushConsoleInputBuffer(self._handle)

        def poll(self) -> Key | None:
            """Consume pending console events; return the first Enter/Esc key-down, if any."""
            count, read = wintypes.DWORD(), wintypes.DWORD()
            rec = _InputRecord()
            while (
                self._k32.GetNumberOfConsoleInputEvents(self._handle, ctypes.byref(count))
                and count.value
            ):
                if not self._k32.ReadConsoleInputW(
                    self._handle, ctypes.byref(rec), 1, ctypes.byref(read)
                ):
                    return None
                if rec.EventType == _KEY_EVENT and rec.Event.KeyEvent.bKeyDown:
                    key = _VK.get(rec.Event.KeyEvent.wVirtualKeyCode)
                    if key:
                        return key  # type: ignore[return-value]
            return None


def default_key_source() -> KeySource | None:
    """The console key reader, or None when there is no interactive Windows console."""
    if sys.platform != "win32":
        return None
    try:
        return Win32ConsoleKeys()
    except OSError as exc:
        log.info("key interrupts disabled: %s", exc)
        return None


class KeyWatcher:
    """While active, Enter or Esc calls stop(); Enter also sets listen_requested.

    Activate it only around thinking/speaking, never while the mic is recording.
    """

    def __init__(
        self, stop: Callable[[], None] | None, source: KeySource | None, interval: float = 0.03
    ) -> None:
        self._stop_speech = stop
        self._source = source
        self._interval = interval
        self._done = threading.Event()
        self._thread: threading.Thread | None = None
        self.listen_requested = False
        self.pressed: Key | None = None

    def __enter__(self) -> KeyWatcher:
        if self._stop_speech and self._source:
            # Drop anything already queued, e.g. the key-up of the Enter that started this turn.
            self._source.flush()
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._done.set()
        if self._thread:
            self._thread.join(timeout=1)

    def _run(self) -> None:
        assert self._source and self._stop_speech
        while not self._done.is_set():
            try:
                key = self._source.poll()
            except OSError:
                log.warning("console key polling failed; interrupts disabled for this turn")
                return
            if key:
                self.pressed = key
                self.listen_requested = key == "enter"
                self._stop_speech()
                return
            time.sleep(self._interval)


def _cli() -> int:
    """Diagnostic: report Enter/Esc presses for 15 seconds."""
    source = default_key_source()
    if source is None:
        print("No interactive Windows console detected; key interrupts are disabled.")
        return 1
    source.flush()
    print("Press Enter or Esc (other keys are ignored). Listening for 15 seconds...")
    end = time.monotonic() + 15
    while time.monotonic() < end:
        key = source.poll()
        if key:
            print(f"  detected: {key}")
        time.sleep(0.03)
    print("Done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
