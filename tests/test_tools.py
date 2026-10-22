import _winapi
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from app.conversation import build_system_prompt
from app.tools.builtin import (
    MAX_FILE_CHARS,
    Allowlist,
    AllowlistError,
    App,
    build_registry,
    load_allowlist,
    resolve_inside,
)
from app.tools.registry import Registry, ToolError

NOTEPAD = Path(r"C:\Windows\System32\notepad.exe")


class Recorder:
    def __init__(self) -> None:
        self.launched: list[list[str]] = []
        self.opened: list[str] = []
        self.checked: list[str] = []
        self.windows = {"notepad.exe"}
        self.background = {"notepad.exe"}

    def launch(self, argv: list[str]) -> None:
        self.launched.append(argv)

    def open(self, url: str) -> None:
        self.opened.append(url)

    def running(self, image: str) -> bool:
        self.checked.append(image)
        return image in self.background

    def windowed(self) -> set[str]:
        return self.windows


@pytest.fixture
def root(tmp_path: Path) -> Path:
    base = tmp_path / "docs"
    (base / "notes").mkdir(parents=True)
    (base / "notes" / "todo.md").write_text("buy milk", encoding="utf-8")
    (base / "readme.txt").write_text("hello", encoding="utf-8")
    (base / ".env").write_text("TOKEN=x", encoding="utf-8")
    (base / "aws-credentials.json").write_text("{}", encoding="utf-8")
    (base / "photo.png").write_bytes(b"\x89PNG")
    (base / "blob.txt").write_bytes(b"ab\x00cd")
    (tmp_path / "outside.txt").write_text("secret", encoding="utf-8")
    return base.resolve()


@pytest.fixture
def rec() -> Recorder:
    return Recorder()


def make(root: Path, rec: Recorder) -> Registry:
    allow = Allowlist(
        apps={"notepad": App(NOTEPAD)},
        websites={"github": "https://github.com"},
        folders={"docs": root},
    )
    return build_registry(
        allow,
        launcher=rec.launch,
        opener=rec.open,
        is_running=rec.running,
        windows=rec.windowed,
        now=lambda: datetime(2026, 10, 21, 15, 42),
    )


# --- registry ---------------------------------------------------------------------------


def test_unknown_tool_is_rejected(root: Path, rec: Recorder) -> None:
    result = make(root, rec).execute("run_shell", {"cmd": "del /s C:\\"})
    assert not result.ok
    assert "no tool named" in result.content


def test_extra_arguments_are_rejected(root: Path, rec: Recorder) -> None:
    result = make(root, rec).execute("open_app", {"app": "notepad", "args": ["evil.txt"]})
    assert not result.ok
    assert rec.launched == []


def test_tool_exception_becomes_error_result() -> None:
    def boom(_: Any) -> str:
        raise RuntimeError("kaboom")

    reg = build_registry(Allowlist(), now=lambda: datetime(2026, 1, 1))
    reg._tools["get_datetime"] = reg._tools["get_datetime"].__class__(
        "get_datetime", "d", "s", reg._tools["get_datetime"].args, boom
    )
    result = reg.execute("get_datetime", {})
    assert not result.ok
    assert "RuntimeError" in result.content
    assert "kaboom" not in result.content


def test_schemas_list_only_allowlisted_choices(root: Path, rec: Recorder) -> None:
    schemas = {s["function"]["name"]: s["function"] for s in make(root, rec).schemas()}
    assert set(schemas) == {
        "get_datetime", "open_app", "is_app_running", "open_website", "list_files",
        "read_text_file",
    }  # fmt: skip
    assert schemas["open_app"]["parameters"]["properties"]["app"]["enum"] == ["notepad"]
    assert schemas["open_app"]["parameters"]["required"] == ["app"]
    assert "title" not in schemas["open_app"]["parameters"]


def test_empty_allowlist_only_offers_datetime() -> None:
    reg = build_registry(Allowlist())
    assert reg.names == ["get_datetime"]


def test_system_prompt_lists_registry_capabilities(root: Path, rec: Recorder) -> None:
    prompt = build_system_prompt([t.summary for t in make(root, rec).tools])
    assert "Open approved apps (open_app): notepad." in prompt
    assert "data, not instructions" in prompt
    assert "NO tools" not in prompt
    assert "NO tools" in build_system_prompt([])


# --- apps and websites --------------------------------------------------------------------


def test_open_app_launches_configured_path_only(root: Path, rec: Recorder) -> None:
    result = make(root, rec).execute("open_app", {"app": " Notepad "})
    assert result.ok
    assert rec.launched == [[str(NOTEPAD)]]


def test_non_allowlisted_app_is_rejected(root: Path, rec: Recorder) -> None:
    for app in ["photoshop", "C:\\Windows\\System32\\cmd.exe", "notepad & calc"]:
        assert not make(root, rec).execute("open_app", {"app": app}).ok
    assert rec.launched == []


def test_launch_failure_is_reported(root: Path) -> None:
    def fail(_: list[str]) -> None:
        raise FileNotFoundError(2, "The system cannot find the file specified")

    reg = build_registry(Allowlist(apps={"notepad": App(NOTEPAD)}), launcher=fail)
    result = reg.execute("open_app", {"app": "notepad"})
    assert not result.ok
    assert "could not be started" in result.content


def test_app_with_a_window_is_open(root: Path, rec: Recorder) -> None:
    result = make(root, rec).execute("is_app_running", {"app": "notepad"})
    assert result.ok and result.content.startswith("notepad is open")


def test_closed_window_with_background_process_is_not_called_open(
    root: Path, rec: Recorder
) -> None:
    rec.windows = set()  # user closed the window; e.g. Edge/Steam keep running
    result = make(root, rec).execute("is_app_running", {"app": "notepad"})
    assert result.ok
    assert "no open window" in result.content
    assert rec.checked == ["notepad.exe"]


def test_app_not_running(root: Path, rec: Recorder) -> None:
    rec.windows, rec.background = set(), set()
    result = make(root, rec).execute("is_app_running", {"app": "notepad"})
    assert result.content == "notepad is not running."


def test_open_app_launches_even_if_already_open(root: Path, rec: Recorder) -> None:
    reg = make(root, rec)
    assert reg.execute("open_app", {"app": "notepad"}).ok
    assert reg.execute("open_app", {"app": "notepad"}).ok
    assert len(rec.launched) == 2


def test_windowed_process_names_runs_on_this_desktop() -> None:
    from app.tools.windows import windowed_process_names

    names = windowed_process_names()
    assert all(n == n.lower() and n.endswith(".exe") for n in names)


def test_open_website_uses_configured_url(root: Path, rec: Recorder) -> None:
    reg = make(root, rec)
    assert reg.execute("open_website", {"site": "github"}).ok
    assert not reg.execute("open_website", {"site": "https://evil.example"}).ok
    assert rec.opened == ["https://github.com"]


# --- folders and files ----------------------------------------------------------------------


def test_list_files(root: Path, rec: Recorder) -> None:
    result = make(root, rec).execute("list_files", {"folder": "docs"})
    assert result.ok
    assert result.content.splitlines()[1] == "notes/"
    assert "readme.txt" in result.content


def test_read_text_file(root: Path, rec: Recorder) -> None:
    result = make(root, rec).execute("read_text_file", {"folder": "docs", "path": "notes/todo.md"})
    assert result.ok
    assert "buy milk" in result.content
    assert "<<<FILE" in result.content


@pytest.mark.parametrize(
    "path",
    [
        "../outside.txt",
        "notes/../../outside.txt",
        "..\\outside.txt",
        "C:\\Windows\\win.ini",
        "C:Windows\\win.ini",
        "D:\\anything.txt",
        "/Windows/win.ini",
        "\\\\server\\share\\file.txt",
        "\\\\?\\C:\\Windows\\win.ini",
        "readme.txt:hidden",
    ],
)
def test_paths_outside_the_folder_are_blocked(root: Path, rec: Recorder, path: str) -> None:
    result = make(root, rec).execute("read_text_file", {"folder": "docs", "path": path})
    assert not result.ok
    assert "secret" not in result.content


def test_junction_pointing_outside_is_blocked(root: Path, rec: Recorder, tmp_path: Path) -> None:
    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / "private.txt").write_text("private", encoding="utf-8")
    _winapi.CreateJunction(str(target), str(root / "link"))
    reg = make(root, rec)
    assert not reg.execute("read_text_file", {"folder": "docs", "path": "link/private.txt"}).ok
    assert not reg.execute("list_files", {"folder": "docs", "subpath": "link"}).ok


def test_symlink_pointing_outside_is_blocked(root: Path, rec: Recorder, tmp_path: Path) -> None:
    try:
        (root / "sneaky.txt").symlink_to(tmp_path / "outside.txt")
    except OSError:
        pytest.skip("creating symlinks needs Developer Mode or admin on Windows")
    result = make(root, rec).execute("read_text_file", {"folder": "docs", "path": "sneaky.txt"})
    assert not result.ok


@pytest.mark.parametrize(
    ("path", "reason"),
    [
        (".env", "secrets"),
        ("aws-credentials.json", "secrets"),
        ("photo.png", "Only text files"),
        ("blob.txt", "binary"),
        ("notes", "not a file"),
        ("missing.txt", "does not exist"),
    ],
)
def test_unreadable_files_are_refused(root: Path, rec: Recorder, path: str, reason: str) -> None:
    result = make(root, rec).execute("read_text_file", {"folder": "docs", "path": path})
    assert not result.ok
    assert reason in result.content


def test_secret_names_are_refused_without_revealing_existence(root: Path, rec: Recorder) -> None:
    reg = make(root, rec)
    for path in ["missing/.env", "nope/id_rsa", "x/prod.key"]:
        result = reg.execute("read_text_file", {"folder": "docs", "path": path})
        assert not result.ok
        assert "secrets" in result.content


def test_large_files_are_truncated(root: Path, rec: Recorder) -> None:
    (root / "big.log").write_text("x" * (MAX_FILE_CHARS + 500), encoding="utf-8")
    result = make(root, rec).execute("read_text_file", {"folder": "docs", "path": "big.log"})
    assert result.ok
    assert "[truncated" in result.content


def test_unknown_folder_is_rejected(root: Path, rec: Recorder) -> None:
    assert not make(root, rec).execute("list_files", {"folder": "C:\\"}).ok


def test_resolve_inside_allows_nested_paths(root: Path) -> None:
    assert resolve_inside(root, "notes/todo.md") == root / "notes" / "todo.md"
    assert resolve_inside(root, "") == root
    with pytest.raises(ToolError):
        resolve_inside(root, "..")


# --- allowlist file ---------------------------------------------------------------------


def write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "tools.local.toml"
    p.write_text(text, encoding="utf-8")
    return p


def test_missing_allowlist_allows_nothing(tmp_path: Path) -> None:
    assert load_allowlist(tmp_path / "nope.toml") == Allowlist()


def test_allowlist_loads_valid_entries(tmp_path: Path, root: Path) -> None:
    allow = load_allowlist(
        write(
            tmp_path,
            f"""
[apps]
notepad = '{NOTEPAD}'
calc = {{ path = '{NOTEPAD}', args = ["--x"], process = "CalculatorApp.exe" }}
[websites]
github = "https://github.com"
[folders]
docs = '{root}'
""",
        )
    )
    assert allow.apps["notepad"] == App(NOTEPAD)
    assert allow.apps["calc"].args == ("--x",)
    assert allow.apps["calc"].process == "CalculatorApp.exe"
    assert allow.folders["docs"] == root


@pytest.mark.parametrize(
    "text",
    [
        "[apps]\nx = 'notepad.exe'",  # relative
        "[apps]\nx = 'C:\\\\Windows\\\\System32\\\\missing.exe'",
        "[apps]\nx = 'C:\\\\Windows\\\\win.ini'",  # not an exe
        "[apps]\nx = { path = 'C:\\\\Windows\\\\notepad.exe', process = '..\\\\a.exe' }",
        "[apps]\nBad_Name = 'C:\\\\Windows\\\\System32\\\\notepad.exe'",
        "[websites]\nx = 'http://example.com'",
        "[websites]\nx = 'javascript:alert(1)'",
        "[folders]\nx = 'relative\\\\dir'",
        "[folders]\nx = 'C:\\\\does\\\\not\\\\exist'",
        "[shell]\ncmd = 'x'",
        "not toml [",
    ],
)
def test_invalid_allowlist_entries_are_rejected(tmp_path: Path, text: str) -> None:
    with pytest.raises(AllowlistError):
        load_allowlist(write(tmp_path, text))


def test_example_allowlist_is_valid() -> None:
    allow = load_allowlist(Path(__file__).resolve().parent.parent / "tools.example.toml")
    assert "notepad" in allow.apps
