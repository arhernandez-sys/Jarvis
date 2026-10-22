"""Allow only one Jarvis per Windows session (two would fight over the mic and speakers)."""

from __future__ import annotations

import ctypes
from ctypes import wintypes

ERROR_ALREADY_EXISTS = 183
DEFAULT_NAME = "Local\\JarvisVoiceAssistant"  # Local\ = this login session only

_held: list[int] = []  # handles kept open for the life of the process


def acquire(name: str = DEFAULT_NAME) -> bool:
    """True if this is the only Jarvis. Windows releases the mutex when the process exits,
    even after a crash, so a stale lock can't block the next start."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    handle = kernel32.CreateMutexW(None, False, name)
    if not handle:
        return True  # can't tell; don't block startup over it
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return False
    _held.append(handle)
    return True
