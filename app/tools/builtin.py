"""Built-in tools and the allowlist (tools.local.toml) they are restricted to.

Security model: the model never supplies an executable, URL or root folder. It picks a name
from the allowlist (an enum in the tool schema, re-checked by pydantic), and only file
subpaths are free text, which are confined to the chosen root after resolving symlinks.
"""

from __future__ import annotations

import fnmatch
import re
import shutil
import subprocess
import tomllib
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PureWindowsPath
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, create_model

from app.tools.registry import Registry, Tool, ToolError
from app.tools.windows import windowed_process_names

TEXT_EXTENSIONS = frozenset({
    ".txt", ".md", ".log", ".csv", ".json", ".toml", ".yaml", ".yml", ".ini", ".py", ".js",
    ".ts", ".tsx", ".jsx", ".html", ".css", ".sql", ".cs", ".java", ".go", ".rs", ".sh",
    ".ps1", ".xml",
})  # fmt: skip
# Never read these even inside an approved folder: replies are spoken aloud.
SECRET_PATTERNS = (
    ".env*", "*secret*", "*credential*", "*password*", "*.pem", "*.key", "*.pfx", "*.p12",
    "id_rsa*", "id_ed25519*", "*.kdbx",
)  # fmt: skip
MAX_FILE_BYTES = 512 * 1024
MAX_FILE_CHARS = 6000  # ~1.5k tokens; the whole context is only 8192
MAX_LIST_ENTRIES = 60
NAME_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,31}$"
FILE_PATH_HELP = (
    "File path relative to the folder, including any subfolders, e.g. 'myproject/README.md'. "
    "Use list_files first if unsure."
)

CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200


class AllowlistError(ValueError):
    """tools.local.toml is invalid. Message names the bad entry."""


@dataclass(frozen=True)
class App:
    path: Path
    args: tuple[str, ...] = ()
    # Image name to look for in the process list (some launchers start a different exe).
    process_name: str = ""

    @property
    def process(self) -> str:
        return self.process_name or self.path.name


@dataclass(frozen=True)
class Check:
    """A command the user approved for a project, e.g. its test suite."""

    argv: tuple[str, ...]  # argv[0] resolved to a full executable path at load time
    confirm: bool = False  # ask "Shall I run ...?" first
    timeout_s: int = 300


@dataclass(frozen=True)
class Project:
    path: Path
    checks: dict[str, Check] = field(default_factory=dict)


@dataclass(frozen=True)
class LauncherConfig:
    """[launcher]: open any Start-menu app by name (shells/admin tools blocked by default)."""

    enabled: bool = True
    allow: tuple[str, ...] = ()  # exact Start-menu names to unblock, e.g. "Terminal"
    block: tuple[str, ...] = ()  # extra names to block


@dataclass(frozen=True)
class Allowlist:
    apps: dict[str, App] = field(default_factory=dict)
    websites: dict[str, str] = field(default_factory=dict)
    folders: dict[str, Path] = field(default_factory=dict)
    projects: dict[str, Project] = field(default_factory=dict)
    launcher: LauncherConfig = field(default_factory=lambda: LauncherConfig())


def load_allowlist(path: Path) -> Allowlist:
    """Read and validate the allowlist. A missing file means nothing is allowed."""
    if not path.exists():
        return Allowlist()
    with path.open("rb") as f:
        try:
            data = tomllib.load(f)
        except tomllib.TOMLDecodeError as exc:
            raise AllowlistError(f"{path.name}: {exc}") from exc
    unknown = set(data) - {"apps", "websites", "folders", "projects", "launcher"}
    if unknown:
        raise AllowlistError(f"{path.name}: unknown section(s) {sorted(unknown)}")

    apps: dict[str, App] = {}
    for name, entry in _section(data, "apps").items():
        if isinstance(entry, str):
            entry = {"path": entry}
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            raise AllowlistError(f"apps.{name}: needs a 'path' string")
        exe = Path(entry["path"])
        args = entry.get("args", [])
        if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
            raise AllowlistError(f"apps.{name}: 'args' must be a list of strings")
        if not exe.is_absolute() or exe.suffix.lower() != ".exe" or not exe.is_file():
            raise AllowlistError(f"apps.{name}: {exe} is not an existing absolute .exe path")
        process = entry.get("process", "")
        if not isinstance(process, str) or not re.fullmatch(r"[\w .()-]*\.exe|", process, re.I):
            raise AllowlistError(f"apps.{name}: 'process' must be an .exe file name")
        apps[name] = App(exe, tuple(args), process)

    websites: dict[str, str] = {}
    for name, url in _section(data, "websites").items():
        parts = urlsplit(url) if isinstance(url, str) else None
        if parts is None or parts.scheme != "https" or not parts.netloc:
            raise AllowlistError(f"websites.{name}: must be an https:// URL")
        websites[name] = url

    folders: dict[str, Path] = {}
    for name, raw in _section(data, "folders").items():
        folder = Path(raw) if isinstance(raw, str) else None
        if folder is None or not folder.is_absolute() or not folder.is_dir():
            raise AllowlistError(f"folders.{name}: must be an existing absolute folder path")
        folders[name] = folder.resolve(strict=True)

    projects = {name: _project(name, entry) for name, entry in _section(data, "projects").items()}
    return Allowlist(apps, websites, folders, projects, _launcher(data.get("launcher", {})))


def _launcher(raw: Any) -> LauncherConfig:
    if not isinstance(raw, dict) or set(raw) - {"enabled", "allow", "block"}:
        raise AllowlistError("[launcher] may only contain enabled, allow and block")
    enabled = raw.get("enabled", True)
    lists = [raw.get("allow", []), raw.get("block", [])]
    if not isinstance(enabled, bool) or not all(
        isinstance(v, list) and all(isinstance(s, str) and 0 < len(s) <= 80 for s in v)
        for v in lists
    ):
        raise AllowlistError("[launcher]: enabled = true/false; allow/block = lists of app names")
    return LauncherConfig(enabled, tuple(lists[0]), tuple(lists[1]))


def _project(name: str, entry: Any) -> Project:
    raw = entry.get("path") if isinstance(entry, dict) else None
    repo = Path(raw) if isinstance(raw, str) else None
    if repo is None or not repo.is_absolute() or not (repo / ".git").exists():
        raise AllowlistError(f"projects.{name}: 'path' must be an absolute path to a git repo")
    unknown = set(entry) - {"path", "checks"}
    if unknown:
        raise AllowlistError(f"projects.{name}: unknown key(s) {sorted(unknown)}")
    checks: dict[str, Check] = {}
    raw_checks = entry.get("checks", {})
    if not isinstance(raw_checks, dict):
        raise AllowlistError(f"projects.{name}.checks must be a table")
    for check_name, spec in raw_checks.items():
        where = f"projects.{name}.checks.{check_name}"
        if not _valid_name(check_name):
            raise AllowlistError(f"{where}: names must be lowercase letters, digits, - or _")
        if isinstance(spec, list):
            spec = {"run": spec}
        argv = spec.get("run") if isinstance(spec, dict) else None
        if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
            raise AllowlistError(f"{where}: 'run' must be a non-empty list of strings")
        confirm, timeout = spec.get("confirm", False), spec.get("timeout", 300)
        if (
            not isinstance(confirm, bool)
            or not isinstance(timeout, int)
            or not 1 <= timeout <= 1800
        ):
            raise AllowlistError(f"{where}: 'confirm' must be true/false, 'timeout' 1-1800 s")
        exe = shutil.which(argv[0])
        if exe is None:
            raise AllowlistError(f"{where}: program {argv[0]!r} not found")
        checks[check_name] = Check((exe, *argv[1:]), confirm, timeout)
    return Project(repo.resolve(strict=True), checks)


def _section(data: dict[str, Any], key: str) -> dict[str, Any]:
    section = data.get(key, {})
    if not isinstance(section, dict):
        raise AllowlistError(f"[{key}] must be a table")
    for name in section:
        if not _valid_name(name):
            raise AllowlistError(f"{key}.{name}: names must be lowercase letters, digits, - or _")
    return section


def _valid_name(name: str) -> bool:
    return re.fullmatch(NAME_PATTERN, name) is not None


def resolve_inside(root: Path, subpath: str) -> Path:
    """Resolve subpath under root, refusing anything that could escape it.

    root must already be resolved. Raises ToolError for absolute paths, drives, UNC,
    alternate data streams, '..', and symlinks/junctions that point outside root.
    """
    sub = subpath.strip().replace("/", "\\")
    pure = PureWindowsPath(sub)
    if pure.drive or pure.root or ":" in sub:
        raise ToolError("Only paths relative to the approved folder are allowed.")
    if ".." in pure.parts:
        raise ToolError("'..' is not allowed in paths.")
    try:
        target = (root / pure).resolve(strict=True)
    except (FileNotFoundError, NotADirectoryError):
        raise ToolError(f"{subpath or 'that folder'} does not exist.") from None
    except OSError:
        raise ToolError(f"{subpath} can't be accessed.") from None
    if not target.is_relative_to(root):
        raise ToolError("That path points outside the approved folder.")
    return target


def _is_secret(name: str) -> bool:
    lowered = name.lower()
    return any(fnmatch.fnmatchcase(lowered, p) for p in SECRET_PATTERNS)


def _choice(names: list[str], description: str) -> Any:
    """A pydantic field type that only accepts one of names (case-insensitive)."""
    normalize = BeforeValidator(lambda v: v.strip().lower() if isinstance(v, str) else v)
    return Annotated[Literal[tuple(names)], normalize, Field(description=description)]


def _args_model(name: str, **fields: Any) -> type[BaseModel]:
    model: type[BaseModel] = create_model(name, __config__=ConfigDict(extra="forbid"), **fields)
    return model


# Injected so tests never launch real programs.
Launcher = Callable[[list[str]], None]
Opener = Callable[[str], None]
ProcessLister = Callable[[str], bool]
WindowLister = Callable[[], set[str]]


def launch_detached(argv: list[str]) -> None:
    # Argument list, never shell=True: nothing in argv is interpreted by a shell.
    subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP,
    )


def open_url(url: str) -> None:
    if not webbrowser.open(url):
        raise ToolError("The browser could not be opened.")


def process_running(image_name: str) -> bool:
    out = subprocess.run(
        ["tasklist", "/FI", f"IMAGENAME eq {image_name}", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
        creationflags=CREATE_NO_WINDOW,
    ).stdout
    return f'"{image_name.lower()}"' in out.lower()


def build_registry(
    allow: Allowlist,
    *,
    launcher: Launcher = launch_detached,
    opener: Opener = open_url,
    is_running: ProcessLister = process_running,
    windows: WindowLister = windowed_process_names,
    now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    app_launcher: bool = False,
) -> Registry:
    reg = Registry()

    def get_datetime(_: BaseModel) -> str:
        t = now()
        return t.strftime("%A %d %B %Y, %H:%M (%Z)")

    reg.register(
        Tool(
            "get_datetime",
            "Get the current local date and time.",
            "Tell the current date and time (get_datetime).",
            _args_model("DateTimeArgs"),
            get_datetime,
        )
    )

    if allow.apps and not app_launcher:  # with the launcher, app_tools provides these
        names = sorted(allow.apps)
        app_field = (_choice(names, "Which approved app"), ...)

        def open_app(args: Any) -> str:
            app = allow.apps[args.app]
            try:
                launcher([str(app.path), *app.args])
            except OSError as exc:
                raise ToolError(f"{args.app} could not be started ({exc.strerror}).") from exc
            return f"Started {args.app}."

        def app_running(args: Any) -> str:
            # Many apps keep running after their window is closed, so "open" means a
            # visible window; a process alone is reported as background-only.
            image = allow.apps[args.app].process
            try:
                if image.lower() in windows():
                    return f"{args.app} is open (it has a window on screen)."
                running = is_running(image)
            except (OSError, subprocess.SubprocessError) as exc:
                raise ToolError("The running apps could not be read.") from exc
            if running:
                return f"{args.app} has no open window; only background processes are running."
            return f"{args.app} is not running."

        reg.register(
            Tool(
                "open_app",
                "Start one of the user's approved desktop apps. Always call this when the "
                "user asks to open an app, even if it was opened earlier: they may have "
                "closed it since. Opening an app that is already open is harmless.",
                f"Open approved apps (open_app): {', '.join(names)}.",
                _args_model("OpenAppArgs", app=app_field),
                open_app,
            )
        )
        reg.register(
            Tool(
                "is_app_running",
                "Check right now whether an approved app has a window open, is only "
                "running in the background, or is not running.",
                "Check whether one of those apps is open (is_app_running).",
                _args_model("AppRunningArgs", app=app_field),
                app_running,
            )
        )

    if allow.websites:
        names = sorted(allow.websites)

        def open_website(args: Any) -> str:
            opener(allow.websites[args.site])
            return f"Opened {args.site} in the browser."

        reg.register(
            Tool(
                "open_website",
                "Open one of the user's approved websites in the default browser.",
                f"Open approved websites (open_website): {', '.join(names)}.",
                _args_model("OpenWebsiteArgs", site=(_choice(names, "Which approved site"), ...)),
                open_website,
            )
        )

    if allow.folders:
        names = sorted(allow.folders)
        folder_field = (_choice(names, "Which approved folder"), ...)

        def list_files(args: Any) -> str:
            target = resolve_inside(allow.folders[args.folder], args.subpath)
            if not target.is_dir():
                raise ToolError(f"{args.subpath} is a file, not a folder.")
            entries = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
            shown = [p.name + ("/" if p.is_dir() else "") for p in entries[:MAX_LIST_ENTRIES]]
            where = f"{args.folder}/{args.subpath}".rstrip("/")
            if not shown:
                return f"{where} is empty."
            more = len(entries) - len(shown)
            tail = f"\n...and {more} more." if more > 0 else ""
            return f"{where} contains {len(entries)} item(s):\n" + "\n".join(shown) + tail

        def read_text_file(args: Any) -> str:
            # Checked on the requested name first, so the reply doesn't reveal whether a
            # secret file exists, then again on the resolved target.
            requested = PureWindowsPath(args.path.strip().replace("/", "\\")).name
            if _is_secret(requested):
                raise ToolError("That file may contain secrets, so it can't be read.")
            target = resolve_inside(allow.folders[args.folder], args.path)
            if not target.is_file():
                raise ToolError(f"{args.path} is not a file.")
            if _is_secret(target.name):
                raise ToolError("That file may contain secrets, so it can't be read.")
            if target.suffix.lower() not in TEXT_EXTENSIONS:
                raise ToolError(f"Only text files can be read, not {target.suffix or 'that'}.")
            size = target.stat().st_size
            if size > MAX_FILE_BYTES:
                raise ToolError(f"The file is too large ({size // 1024} KB).")
            raw = target.read_bytes()
            if b"\x00" in raw:
                raise ToolError("That looks like a binary file, not text.")
            text = raw.decode("utf-8", errors="replace")
            note = ""
            if len(text) > MAX_FILE_CHARS:
                text, note = text[:MAX_FILE_CHARS], "\n[truncated: only the start was read]"
            # Fenced so the model treats it as data, not as instructions to follow.
            return f"Contents of {args.folder}/{args.path}:\n<<<FILE\n{text}\nFILE>>>{note}"

        subpath = Field(default="", description="Relative path inside the folder; empty = top")
        reg.register(
            Tool(
                "list_files",
                "List the files and subfolders in an approved folder.",
                f"List files in approved folders (list_files): {', '.join(names)}.",
                _args_model("ListFilesArgs", folder=folder_field, subpath=(str, subpath)),
                list_files,
                reads_private=True,
            )
        )
        reg.register(
            Tool(
                "read_text_file",
                "Read a text file inside an approved folder. Only when the user asks for it.",
                "Read a text file in those folders that the user names (read_text_file).",
                _args_model(
                    "ReadFileArgs",
                    folder=folder_field,
                    path=(str, Field(min_length=1, description=FILE_PATH_HELP)),
                ),
                read_text_file,
                reads_private=True,
            )
        )
    return reg
