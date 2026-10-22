"""Start Jarvis when you sign in to Windows (opt-in), with or without a console window.

    uv run python -m app.startup enable --wake --hidden   # background, no window (hands-free)
    uv run python -m app.startup enable --wake            # in a console window
    uv run python -m app.startup enable --push-to-talk    # console window, press Enter to speak
    uv run python -m app.startup start | stop | status
    uv run python -m app.startup disable

Per-user only: a file in your Startup folder (Win+R, shell:startup). No admin rights, no
Windows service (services run in an isolated session without your mic, speakers or
desktop), no scheduled task, no registry Run key.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

from app.config import PROJECT_ROOT

MARKER = "rem Created by Jarvis (python -m app.startup)."
LNK_MARKER = "Created by Jarvis (python -m app.startup)"
FILE_NAME = "Jarvis.cmd"  # console-window mode
LNK_NAME = "Jarvis.lnk"  # hidden mode (shortcut to pythonw.exe)
PID_FILE = PROJECT_ROOT / "data" / "jarvis.pid"
PYTHONW = PROJECT_ROOT / ".venv" / "Scripts" / "pythonw.exe"
CREATE_NO_WINDOW = 0x08000000


class StartupError(Exception):
    pass


def startup_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    if not appdata:
        raise StartupError("APPDATA is not set; can't find the Startup folder.")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def _safe_for_cmd(path: Path) -> str:
    text = str(path)
    # Inside double quotes cmd still expands %VAR% and can't escape '"'; refuse rather than
    # write a script that runs something other than intended.
    if any(c in text for c in '"%^\r\n'):
        raise StartupError(f"Path contains characters cmd.exe can't quote safely: {text}")
    return text


def script(uv: Path, project: Path, wake: bool) -> str:
    args = "--wake" if wake else ""
    return (
        "@echo off\r\n"
        f"{MARKER} Remove with: uv run python -m app.startup disable\r\n"
        "title Jarvis\r\n"
        f'cd /d "{_safe_for_cmd(project)}"\r\n'
        f'"{_safe_for_cmd(uv)}" run python -m app.main {args}'.rstrip()
        + "\r\n"
        # Keep the window open after an error so the message can be read.
        + "if errorlevel 1 pause\r\n"
    )


# --- shortcuts (hidden mode), via PowerShell's WScript.Shell COM object -------------------


def _ps_quote(value: str) -> str:
    """A PowerShell single-quoted literal: nothing inside is expanded."""
    return "'" + value.replace("'", "''") + "'"


def _powershell(command: str) -> str:
    out = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True,
        text=True,
        timeout=30,
        creationflags=CREATE_NO_WINDOW,
    )
    if out.returncode != 0:
        raise StartupError(f"PowerShell failed: {out.stderr.strip()[:300]}")
    return out.stdout.strip()


def write_shortcut(link: Path, target: Path, args: str, workdir: Path) -> None:
    _powershell(
        f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut({_ps_quote(str(link))}); "
        f"$s.TargetPath = {_ps_quote(str(target))}; "
        f"$s.Arguments = {_ps_quote(args)}; "
        f"$s.WorkingDirectory = {_ps_quote(str(workdir))}; "
        f"$s.Description = {_ps_quote(LNK_MARKER)}; "
        "$s.WindowStyle = 7; "  # minimized (pythonw has no window anyway)
        "$s.Save()"
    )


def shortcut_description(link: Path) -> str:
    return _powershell(
        f"(New-Object -ComObject WScript.Shell).CreateShortcut({_ps_quote(str(link))}).Description"
    )


# --- enable / disable ----------------------------------------------------------------------


def _ours(path: Path) -> bool:
    if path.suffix == ".lnk":
        return shortcut_description(path) == LNK_MARKER
    return MARKER in path.read_text(encoding="utf-8", errors="replace")


def _remove_ours(path: Path) -> bool:
    if not path.exists():
        return False
    if not _ours(path):
        raise StartupError(f"{path} wasn't created by Jarvis; not deleting it.")
    path.unlink()
    return True


def enable(
    wake: bool,
    folder: Path | None = None,
    uv: Path | None = None,
    hidden: bool = False,
    pythonw: Path = PYTHONW,
) -> Path:
    if hidden and not wake:
        raise StartupError("Hidden mode needs --wake (push-to-talk needs a console window).")
    folder = folder or startup_dir()
    cmd_file, lnk_file = folder / FILE_NAME, folder / LNK_NAME
    target = lnk_file if hidden else cmd_file
    if target.exists() and not _ours(target):
        raise StartupError(f"{target} exists and wasn't created by Jarvis; not overwriting it.")
    folder.mkdir(parents=True, exist_ok=True)
    if hidden:
        if not pythonw.is_file():
            raise StartupError(f"{pythonw} not found. Run `uv sync` first.")
        write_shortcut(lnk_file, pythonw, "-m app.main --background", PROJECT_ROOT)
        _remove_ours(cmd_file)  # switching modes: only one way of starting
    else:
        uv_path = uv or Path(shutil.which("uv") or "")
        if not uv_path.is_file():
            raise StartupError("uv was not found on PATH.")
        cmd_file.write_text(script(uv_path, PROJECT_ROOT, wake), encoding="utf-8", newline="")
        _remove_ours(lnk_file)
    return target


def disable(folder: Path | None = None) -> bool:
    folder = folder or startup_dir()
    removed = [_remove_ours(folder / name) for name in (FILE_NAME, LNK_NAME)]
    return any(removed)


def enabled_file(folder: Path | None = None) -> Path | None:
    folder = folder or startup_dir()
    for name in (LNK_NAME, FILE_NAME):
        if (folder / name).exists():
            return folder / name
    return None


# --- running instance ----------------------------------------------------------------------


def running_pid(pid_file: Path = PID_FILE) -> int | None:
    """PID of the running Jarvis, if its PID file points at a live python process."""
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    out = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
        creationflags=CREATE_NO_WINDOW,
    ).stdout.lower()
    # Only trust it if that PID is still a Python process (PIDs get reused).
    return pid if ('"python.exe"' in out or '"pythonw.exe"' in out) else None


def stop(pid_file: Path = PID_FILE) -> bool:
    pid = running_pid(pid_file)
    if pid is None:
        pid_file.unlink(missing_ok=True)
        return False
    # /F: a windowless process can't be asked to close politely. The mic is released by
    # Windows when the process ends.
    subprocess.run(
        ["taskkill", "/F", "/PID", str(pid)], capture_output=True, creationflags=CREATE_NO_WINDOW
    )
    pid_file.unlink(missing_ok=True)
    return True


def start_now(target: Path) -> None:
    """Launch the startup file (shortcut or script) just as Windows would at sign-in."""
    os.startfile(target)  # Windows-only API


def status(folder: Path | None = None, pid_file: Path = PID_FILE) -> str:
    target = enabled_file(folder)
    if target is None:
        start = "Jarvis does not start with Windows."
    elif target.name == LNK_NAME:
        start = f"Jarvis starts with Windows, hidden in the background (hands-free): {target}"
    else:
        hands_free = "--wake" in target.read_text(encoding="utf-8")
        mode = "hands-free (--wake)" if hands_free else "push-to-talk"
        start = f"Jarvis starts with Windows in a console window, {mode}: {target}"
    pid = running_pid(pid_file)
    running = f"Running now (PID {pid})." if pid else "Not running now."
    return f"{start}\n{running}"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.startup")
    sub = parser.add_subparsers(dest="cmd", required=True)
    en = sub.add_parser("enable", help="start Jarvis at Windows sign-in")
    mode = en.add_mutually_exclusive_group(required=True)
    mode.add_argument("--wake", action="store_true", help="hands-free; mic stays open")
    mode.add_argument("--push-to-talk", action="store_true", help="press Enter to speak")
    en.add_argument("--hidden", action="store_true", help="no window (needs --wake)")
    en.add_argument("--no-start", action="store_true", help="don't also start Jarvis now")
    sub.add_parser("disable", help="stop starting Jarvis at sign-in")
    sub.add_parser("start", help="start Jarvis now, the way it starts at sign-in")
    sub.add_parser("stop", help="stop the running Jarvis")
    sub.add_parser("status", help="show startup mode and whether Jarvis is running")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "enable":
            path = enable(wake=args.wake, hidden=args.hidden)
            print(f"Enabled: Jarvis will start each time you sign in ({path}).")
            if args.wake:
                print(
                    "Note: the microphone will be open (wake-word only) whenever you're logged in."
                )
            if args.hidden:
                print("Hidden mode: no window. The taskbar mic icon shows it's listening;")
                print(
                    "it says 'Jarvis online' when ready. Stop it with: python -m app.startup stop"
                )
            if not args.no_start:
                if running_pid():
                    print("Jarvis is already running; restart it to switch modes:")
                    print("  uv run python -m app.startup stop; uv run python -m app.startup start")
                else:
                    start_now(path)
                    print("Started Jarvis now.")
        elif args.cmd == "disable":
            print(
                "Disabled (a running Jarvis keeps running)." if disable() else "It wasn't enabled."
            )
        elif args.cmd == "start":
            target = enabled_file()
            if target is None:
                print("Not enabled. Run: uv run python -m app.startup enable --wake --hidden")
                return 1
            if running_pid():
                print("Jarvis is already running.")
            else:
                start_now(target)
                print("Started Jarvis.")
        elif args.cmd == "stop":
            print("Stopped Jarvis." if stop() else "Jarvis wasn't running.")
        else:
            print(status())
    except StartupError as exc:
        print(f"[error] {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
