"""Every app in the Start menu, so "open Excel" works without listing it in tools.local.toml.

Apps are found with PowerShell's Get-StartApps (name + AppID) and launched exactly like the
Start menu does: `explorer.exe shell:AppsFolder\\<AppID>`, with no arguments. The model only
supplies a name to match; the AppID always comes from Windows.

Blocked by default: shells and terminals, the Registry Editor, admin consoles, database and
language prompts, and uninstallers. A misheard word or a malicious web page shouldn't be
one step away from a command line. Unblock one in tools.local.toml: [launcher] allow = [...].
"""

from __future__ import annotations

import difflib
import json
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field

CREATE_NO_WINDOW = 0x08000000
REFRESH_AFTER_S = 600

# Matched against the lowercased name.
BLOCKED_NAME_PARTS = (
    "command prompt", "powershell", "terminal", "registry editor", "uninstall", "bash",
    "wsl", "ubuntu", "debian", "kali", "python", "idle (", "node.js", "windows tools",
    "computer management", "services", "task scheduler", "group policy", "security policy",
    "disk management", "recovery drive", "system configuration", "hyper-v", "sql shell",
    "command line", "mysql client", "installer", "psql", "mongosh", "git cmd",
    "developer command", "developer powershell", "azure command", "event viewer",
    "resource monitor", "odbc", "iscsi", "print management",
)  # fmt: skip
# Spoken names that don't resemble the Start-menu name.
ALIASES = {
    "vs code": "visual studio code", "vscode": "visual studio code", "code": "visual studio code",
    "explorer": "file explorer", "files": "file explorer", "chrome": "google chrome",
    "control panel": "control panel", "store": "microsoft store",
}  # fmt: skip
LEADING_VERBS = re.compile(r"^(please\s+)?(open|launch|start|run|load|bring up)\s+(the\s+|my\s+)?")
# Matched against the executable at the end of a desktop AppID.
BLOCKED_EXES = {
    "cmd.exe", "powershell.exe", "pwsh.exe", "powershell_ise.exe", "wt.exe", "regedit.exe",
    "mmc.exe", "wsl.exe", "bash.exe", "msconfig.exe", "python.exe", "pythonw.exe", "node.exe",
    "unins000.exe", "uninstall.exe", "taskschd.msc",
}  # fmt: skip
BLOCKED_APP_ID_PARTS = ("windowsterminal", "microsoft.powershell")


@dataclass(frozen=True)
class StartApp:
    name: str
    app_id: str

    @property
    def exe(self) -> str:
        """The program's file name if the AppID reveals it (desktop apps, Office), else ''."""
        if self.app_id.lower().endswith(".exe"):
            return self.app_id.replace("/", "\\").rsplit("\\", 1)[-1]
        office = re.fullmatch(r"Microsoft\.Office\.(\w+\.EXE)\.\d+", self.app_id, re.IGNORECASE)
        return office.group(1) if office else ""

    def matches_path(self, path: str) -> bool:
        """Is this lowercase program path one of this app's processes?"""
        if self.exe:
            return path.rsplit("\\", 1)[-1] == self.exe.lower()
        if "!" in self.app_id:  # Store app: ...\WindowsApps\<name>_<version>__<publisher>\
            family = self.app_id.split("!", 1)[0].lower()
            name, _, publisher = family.rpartition("_")
            return bool(name) and f"\\windowsapps\\{name}_" in path and f"__{publisher}\\" in path
        return False

    @property
    def closable(self) -> bool:
        return bool(self.exe) or "!" in self.app_id


@dataclass
class Match:
    app: StartApp | None = None
    blocked: StartApp | None = None
    candidates: list[StartApp] = field(default_factory=list)  # set when ambiguous


def is_blocked(app: StartApp) -> bool:
    name, app_id = app.name.lower(), app.app_id.lower()
    return (
        any(part in name for part in BLOCKED_NAME_PARTS)
        or app.exe.lower() in BLOCKED_EXES
        or any(part in app_id for part in BLOCKED_APP_ID_PARTS)
    )


def normalize(name: str) -> str:
    """'Microsoft Excel 2016 (x64)' -> 'excel'. Lowercase, no versions or vendor prefix."""
    n = name.lower()
    n = re.sub(r"\(x(64|86)\)|\bx(64|86)\b|\b\d+(\.\d+)+\b|\b20\d\d\b", " ", n)
    n = re.sub(r"[^a-z0-9 ]+", " ", n)
    n = re.sub(r"^(microsoft|the|my|app)\s+", "", n.strip())
    return " ".join(w for w in n.split() if w != "app")


def load_start_apps() -> list[StartApp]:
    out = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command",
         "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        creationflags=CREATE_NO_WINDOW,
    )  # fmt: skip
    if out.returncode != 0:
        raise OSError("Get-StartApps failed")
    data = json.loads(out.stdout or "[]")
    rows = data if isinstance(data, list) else [data]
    return [
        StartApp(str(r["Name"]), str(r["AppID"]))
        for r in rows
        if isinstance(r, dict) and r.get("Name") and r.get("AppID")
    ]


def launch_start_app(app: StartApp) -> None:
    # Argument list, no shell; the AppID comes from Windows, never from the model.
    subprocess.Popen(
        ["explorer.exe", f"shell:AppsFolder\\{app.app_id}"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        close_fds=True,
    )  # fmt: skip


class AppCatalog:
    def __init__(
        self,
        loader: Callable[[], list[StartApp]] = load_start_apps,
        allow: tuple[str, ...] = (),
        block: tuple[str, ...] = (),
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._loader, self._clock = loader, clock
        self._allow = {a.lower() for a in allow}
        self._block = {b.lower() for b in block}
        self._apps: list[StartApp] = []
        self._loaded_at = -1e18

    def _blocked(self, app: StartApp) -> bool:
        if app.name.lower() in self._allow:
            return False
        return app.name.lower() in self._block or is_blocked(app)

    def apps(self, refresh: bool = False) -> list[StartApp]:
        stale = self._clock() - self._loaded_at > REFRESH_AFTER_S
        if refresh or stale or not self._apps:
            self._apps = self._loader()
            self._loaded_at = self._clock()
        return self._apps

    def find(self, spoken: str) -> Match:
        match = self._find(spoken, self.apps())
        if match.app is None and match.blocked is None and not match.candidates:
            match = self._find(spoken, self.apps(refresh=True))  # maybe newly installed
        return match

    def _find(self, spoken: str, apps: list[StartApp]) -> Match:
        spoken = LEADING_VERBS.sub("", spoken.strip().lower())
        want = normalize(ALIASES.get(spoken, spoken))
        if not want:
            return Match()
        by_norm: dict[str, list[StartApp]] = {}
        for app in apps:
            by_norm.setdefault(normalize(app.name), []).append(app)
        # 1. same normalized name; 2. every spoken word in the name; 3. close spelling
        hits = by_norm.get(want, [])
        if not hits:
            words = set(want.split())
            hits = [a for n, group in by_norm.items() if words <= set(n.split()) for a in group]
        if not hits:
            # 0.85: 'discrod' still finds Discord, but 'photoshop' no longer finds 'Photos'.
            close = difflib.get_close_matches(want, list(by_norm), n=3, cutoff=0.85)
            hits = [a for n in close for a in by_norm[n]]
        allowed = [a for a in hits if not self._blocked(a)]
        if not allowed:
            return Match(blocked=hits[0]) if hits else Match()
        distinct = {a.name for a in allowed}
        if len(distinct) > 1:
            # Prefer an exact spoken-name hit ("Outlook" over "Outlook (classic)").
            exact = [a for a in allowed if a.name.lower() == spoken.strip().lower()]
            if len(exact) == 1:
                return Match(app=exact[0])
            return Match(candidates=sorted(allowed, key=lambda a: a.name)[:5])
        return Match(app=allowed[0])
