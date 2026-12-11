"""open_app / is_app_running / close_app for any installed app (the Start-menu catalog),
with the [apps] allowlist in tools.local.toml checked first."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.tools.app_catalog import AppCatalog, StartApp, launch_start_app
from app.tools.builtin import Allowlist, App, Launcher
from app.tools.registry import Tool, ToolError
from app.tools.windows import app_windows, close_windows


class AppArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    app: str = Field(
        min_length=1, max_length=60, description="The app's name as the user said it, e.g. 'Excel'"
    )


def _norm(name: str) -> str:
    return name.strip().lower().replace(" ", "-")


def build_app_tools(
    allow: Allowlist,
    catalog: AppCatalog,
    *,
    launcher: Launcher,
    start_app: Callable[[StartApp], None] = launch_start_app,
    windows: Callable[[], list[tuple[int, str]]] = app_windows,
    closer: Callable[[Callable[[str], bool]], int] = close_windows,
    is_running: Callable[[str], bool] | None = None,
) -> list[Tool]:
    def configured(spoken: str) -> tuple[str, App] | None:
        key = _norm(spoken).removeprefix("open-")
        return (key, allow.apps[key]) if key in allow.apps else None

    def resolve(spoken: str) -> tuple[str, App | StartApp]:
        hit = configured(spoken)
        if hit:
            return hit
        try:
            match = catalog.find(spoken)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            raise ToolError("The list of installed apps couldn't be read.") from exc
        if match.blocked:
            raise ToolError(
                f"{match.blocked.name} is blocked for safety (shells, admin tools and "
                "uninstallers can't be opened by voice). The user can allow it in "
                "tools.local.toml under [launcher] allow."
            )
        if match.candidates:
            names = ", ".join(a.name for a in match.candidates)
            raise ToolError(f"More than one app matches: {names}. Ask the user which one.")
        if match.app is None:
            raise ToolError(f"No installed app called {spoken!r} was found.")
        return match.app.name, match.app

    def path_matcher(app: App | StartApp) -> Callable[[str], bool]:
        if isinstance(app, App):
            image = app.process.lower()
            return lambda path: path.rsplit("\\", 1)[-1] == image
        return app.matches_path

    def open_app(args: Any) -> str:
        name, app = resolve(args.app)
        try:
            if isinstance(app, App):
                launcher([str(app.path), *app.args])
            else:
                start_app(app)
        except OSError as exc:
            raise ToolError(f"{name} could not be started ({exc.strerror}).") from exc
        return f"Started {name}."

    def app_running(args: Any) -> str:
        name, app = resolve(args.app)
        if isinstance(app, StartApp) and not app.closable:
            raise ToolError(f"I can't tell whether {name} is running.")
        try:
            matches = path_matcher(app)
            if any(matches(path) for _, path in windows()):
                return f"{name} is open (it has a window on screen)."
            if isinstance(app, App) and is_running and is_running(app.process):
                return f"{name} has no open window; only background processes are running."
        except OSError as exc:
            raise ToolError("The open windows could not be read.") from exc
        return f"{name} has no open window."

    def ask_close(args: Any) -> str:
        name, app = resolve(args.app)
        if isinstance(app, StartApp) and not app.closable:
            raise ToolError(f"I can't close {name} automatically.")
        if not any(path_matcher(app)(path) for _, path in windows()):
            raise ToolError(f"{name} has no open window to close.")
        return f"Shall I close {name}? It may ask you to save first."

    def close_app(args: Any) -> str:
        name, app = resolve(args.app)
        asked = closer(path_matcher(app))
        if not asked:
            return f"{name} has no open window, so nothing was closed."
        return (
            # Spoken to the user as is when they confirm, so it addresses them directly.
            f"Closing {name}, sir. If it asks whether to save, you'll need to answer it."
        )

    return [
        Tool(
            "open_app",
            "Open any app installed on this PC by name (Excel, Discord, Settings, Blender...). "
            "Always call it when asked to open an app, even if it was opened earlier.",
            "Open any installed app by name, check whether it's open, and close it after the "
            "user confirms (open_app, is_app_running, close_app). Shells, admin tools and "
            "uninstallers are blocked.",
            AppArgs,
            open_app,
        ),
        Tool(
            "is_app_running",
            "Check right now whether an app has a window open.",
            "",
            AppArgs,
            app_running,
        ),
        Tool(
            "close_app",
            "Close an app's windows (the user is asked to confirm first; unsaved work may "
            "prompt). Never force-kills.",
            "",
            AppArgs,
            close_app,
            confirm=ask_close,
        ),
    ]
