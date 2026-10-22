"""Start Jarvis when you log in to Windows (opt-in), via a .cmd file in your Startup folder.

    uv run python -m app.startup enable --wake            # hands-free ("Hey Jarvis")
    uv run python -m app.startup enable --push-to-talk    # press Enter to speak
    uv run python -m app.startup status
    uv run python -m app.startup disable

Per-user only: no admin rights, no scheduled task, no registry Run key. Remove it any time
with `disable`, or delete Jarvis.cmd from the Startup folder (Win+R, shell:startup).
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

from app.config import PROJECT_ROOT

MARKER = "rem Created by Jarvis (python -m app.startup)."
FILE_NAME = "Jarvis.cmd"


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


def start_now(target: Path) -> None:
    """Launch the startup script in its own console window, as Windows would at login."""
    os.startfile(target)  # Windows-only API


def enable(wake: bool, folder: Path | None = None, uv: Path | None = None) -> Path:
    folder = folder or startup_dir()
    uv_path = uv or Path(shutil.which("uv") or "")
    if not uv_path.is_file():
        raise StartupError("uv was not found on PATH.")
    target = folder / FILE_NAME
    if target.exists() and MARKER not in target.read_text(encoding="utf-8", errors="replace"):
        raise StartupError(f"{target} exists and wasn't created by Jarvis; not overwriting it.")
    folder.mkdir(parents=True, exist_ok=True)
    target.write_text(script(uv_path, PROJECT_ROOT, wake), encoding="utf-8", newline="")
    return target


def disable(folder: Path | None = None) -> bool:
    target = (folder or startup_dir()) / FILE_NAME
    if not target.exists():
        return False
    if MARKER not in target.read_text(encoding="utf-8", errors="replace"):
        raise StartupError(f"{target} wasn't created by Jarvis; not deleting it.")
    target.unlink()
    return True


def status(folder: Path | None = None) -> str:
    target = (folder or startup_dir()) / FILE_NAME
    if not target.exists():
        return "Jarvis does not start with Windows."
    mode = (
        "hands-free (--wake)"
        if "--wake" in target.read_text(encoding="utf-8")
        else ("push-to-talk")
    )
    return f"Jarvis starts with Windows, {mode}: {target}"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.startup")
    sub = parser.add_subparsers(dest="cmd", required=True)
    en = sub.add_parser("enable", help="start Jarvis at Windows login")
    mode = en.add_mutually_exclusive_group(required=True)
    mode.add_argument("--wake", action="store_true", help="hands-free; mic stays open")
    mode.add_argument("--push-to-talk", action="store_true", help="press Enter to speak")
    en.add_argument("--no-start", action="store_true", help="don't also start Jarvis now")
    sub.add_parser("disable", help="stop starting Jarvis at login")
    sub.add_parser("status", help="show whether Jarvis starts at login")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "enable":
            path = enable(wake=args.wake)
            print(f"Enabled: Jarvis will start each time you sign in ({path}).")
            if args.wake:
                print(
                    "Note: the microphone will be open (wake-word only) whenever you're logged in."
                )
            if not args.no_start:
                start_now(path)
                print("Started Jarvis now in a new window (if it was already running, that")
                print("window just says so and closes).")
        elif args.cmd == "disable":
            print("Disabled." if disable() else "It wasn't enabled.")
        else:
            print(status())
    except StartupError as exc:
        print(f"[error] {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
