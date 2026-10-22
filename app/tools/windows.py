"""Which processes have a visible window on the desktop (Win32, via ctypes).

A process can keep running after its window is closed (Edge startup boost, Chrome
background apps, Steam in the tray), so "is it open?" has to look at windows, not just
at the process list.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
GW_OWNER = 4
DWMWA_CLOAKED = 14
# Store (UWP) apps draw inside a window owned by this host process.
FRAME_HOST = "applicationframehost.exe"

_EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _user32() -> ctypes.WinDLL:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.EnumWindows.argtypes = [_EnumProc, wintypes.LPARAM]
    user32.EnumChildWindows.argtypes = [wintypes.HWND, _EnumProc, wintypes.LPARAM]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetWindow.restype = wintypes.HWND
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    return user32


def _image_name(kernel32: ctypes.WinDLL, pid: int) -> str:
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return ""
        return buf.value.rsplit("\\", 1)[-1].lower()
    finally:
        kernel32.CloseHandle(handle)


def windowed_process_names() -> set[str]:
    """Lowercase image names (e.g. 'code.exe') of processes with a visible app window."""
    user32 = _user32()
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
    ]  # fmt: skip
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    dwmapi = ctypes.WinDLL("dwmapi")

    def pid_of(hwnd: int) -> int:
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value

    def cloaked(hwnd: int) -> bool:
        # Suspended Store apps and windows on other virtual desktops are "cloaked".
        value = wintypes.DWORD()
        hr = dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd), DWMWA_CLOAKED, ctypes.byref(value), ctypes.sizeof(value)
        )
        return hr == 0 and value.value != 0

    names: set[str] = set()

    def on_window(hwnd: int, _: int) -> bool:
        if (
            not user32.IsWindowVisible(hwnd)
            or user32.GetWindow(hwnd, GW_OWNER)
            or not user32.GetWindowTextLengthW(hwnd)
            or cloaked(hwnd)
        ):
            return True
        host_pid = pid_of(hwnd)
        name = _image_name(kernel32, host_pid)
        if name == FRAME_HOST:
            # The app itself owns a child window of the frame.
            def on_child(child: int, _: int) -> bool:
                pid = pid_of(child)
                if pid != host_pid:
                    names.add(_image_name(kernel32, pid))
                return True

            user32.EnumChildWindows(hwnd, _EnumProc(on_child), 0)
        elif name:
            names.add(name)
        return True

    user32.EnumWindows(_EnumProc(on_window), 0)
    names.discard("")
    return names


if __name__ == "__main__":
    for n in sorted(windowed_process_names()):
        print(n)
