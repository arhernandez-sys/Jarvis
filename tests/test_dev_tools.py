import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

from app.tools.builtin import Allowlist, AllowlistError, App, Check, Project, load_allowlist
from app.tools.dev_tools import GIT_SAFE, Proc, build_dev_tools, parse_status, run_process
from app.tools.registry import Registry, ToolError
from app.web import KEY_ENV

VSCODE = Path(r"C:\Windows\System32\notepad.exe")  # any existing exe; never launched in tests


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "proj"
    r.mkdir()
    git(r, "init", "-q", "-b", "main")
    git(r, "config", "user.email", "t@example.com")
    git(r, "config", "user.name", "Tester")
    (r / "a.txt").write_text("one", encoding="utf-8")
    git(r, "add", ".")
    git(r, "commit", "-q", "-m", "First commit")
    return r.resolve()


class FakeRunner:
    def __init__(self, code: int = 0, out: str = "3 passed") -> None:
        self.calls: list[tuple[list[str], Path, int]] = []
        self.code, self.out = code, out

    def __call__(self, argv: Sequence[str], cwd: Path, timeout_s: int) -> Proc:
        self.calls.append((list(argv), cwd, timeout_s))
        return Proc(self.code, self.out, 1.2)


def make(allow: Allowlist, **kw: object) -> Registry:
    reg = Registry(build_dev_tools(allow, **kw))  # type: ignore[arg-type]
    reg.begin_turn()
    return reg


def project(repo: Path, **checks: Check) -> Allowlist:
    return Allowlist(projects={"proj": Project(repo, checks)})


# --- git (real repo) -----------------------------------------------------------------------


def test_git_status_clean(repo: Path) -> None:
    result = make(project(repo)).execute("git_status", {"project": "proj"})
    assert result.ok, result.content
    assert "on branch main" in result.content
    assert "Working tree clean." in result.content
    assert "First commit" in result.content
    assert "No upstream branch." in result.content


def test_git_status_reports_changes(repo: Path) -> None:
    (repo / "a.txt").write_text("changed", encoding="utf-8")
    (repo / "new file.md").write_text("x", encoding="utf-8")
    (repo / "b.txt").write_text("b", encoding="utf-8")
    git(repo, "add", "b.txt")
    content = make(project(repo)).execute("git_status", {"project": "proj"}).content
    assert "Staged (1): b.txt." in content
    assert "Modified, not staged (1): a.txt." in content
    assert "Untracked (1): new file.md." in content


def test_recent_commits(repo: Path) -> None:
    (repo / "a.txt").write_text("two", encoding="utf-8")
    git(repo, "commit", "-qam", "Second commit")
    content = make(project(repo)).execute("recent_commits", {"project": "proj", "count": 2}).content
    assert content.index("Second commit") < content.index("First commit")
    assert not make(project(repo)).execute("recent_commits", {"project": "proj", "count": 99}).ok


def test_git_is_called_read_only_and_hardened(repo: Path) -> None:
    runner = FakeRunner(out="# branch.head main\n")
    make(project(repo), runner=runner, git="git").execute("git_status", {"project": "proj"})
    for argv, cwd, _ in runner.calls:
        assert argv[1:5] == list(GIT_SAFE)
        assert argv[5] in ("status", "log")
        assert cwd == repo


def test_unknown_project_rejected(repo: Path) -> None:
    assert not make(project(repo)).execute("git_status", {"project": "../etc"}).ok


def test_parse_status_ahead_behind_rename_conflict() -> None:
    s = parse_status(
        "# branch.oid abc\n# branch.head feature\n# branch.upstream origin/feature\n"
        "# branch.ab +2 -1\n"
        "1 .M N... 100644 100644 100644 h1 h2 src/app.py\n"
        "2 R. N... 100644 100644 100644 h1 h2 R100 new name.py\told.py\n"
        "u UU N... 100644 100644 100644 100644 h1 h2 h3 conflict.py\n"
        "? notes.txt\n"
    )
    assert (s["branch"], s["upstream"], s["ahead"], s["behind"]) == (
        "feature", "origin/feature", 2, 1,
    )  # fmt: skip
    assert s["unstaged"] == ["src/app.py"]
    assert s["staged"] == ["new name.py"]
    assert s["conflicts"] == ["conflict.py"]
    assert s["untracked"] == ["notes.txt"]


# --- checks ----------------------------------------------------------------------------------


def test_run_check_runs_only_the_configured_argv(repo: Path) -> None:
    runner = FakeRunner()
    reg = make(project(repo, tests=Check(("C:/uv.exe", "run", "pytest"))), runner=runner)
    result = reg.execute("run_check", {"project": "proj", "check": "tests"})
    assert result.ok and "PASSED" in result.content and "3 passed" in result.content
    assert runner.calls == [(["C:/uv.exe", "run", "pytest"], repo, 300)]


def test_failing_check_reports_failure_with_output_tail(repo: Path) -> None:
    runner = FakeRunner(code=1, out="x" * 5000 + "\n1 failed: test_thing")
    reg = make(project(repo, tests=Check(("uv",))), runner=runner)
    content = reg.execute("run_check", {"project": "proj", "check": "tests"}).content
    assert "FAILED (exit code 1)" in content
    assert content.rstrip().endswith("1 failed: test_thing\nOUTPUT>>>")
    assert len(content) < 1800


def test_unknown_check_lists_available(repo: Path) -> None:
    allow = Allowlist(
        projects={
            "proj": Project(repo, {"tests": Check(("uv",))}),
            "other": Project(repo, {"lint": Check(("npm",))}),
        }
    )
    runner = FakeRunner()
    result = make(allow, runner=runner).execute("run_check", {"project": "proj", "check": "lint"})
    assert not result.ok and "has: tests" in result.content
    assert runner.calls == []


def test_check_with_confirm_waits_for_yes(repo: Path) -> None:
    runner = FakeRunner()
    reg = make(project(repo, deploy=Check(("vercel",), confirm=True)), runner=runner)
    result = reg.execute("run_check", {"project": "proj", "check": "deploy"})
    assert result.content.startswith("NOT DONE YET") and runner.calls == []
    outcome = reg.answer_pending("yes")
    assert outcome is not None and outcome.ok and len(runner.calls) == 1


def test_open_project_uses_vscode_with_repo_path(repo: Path) -> None:
    launched: list[list[str]] = []
    allow = Allowlist(apps={"vscode": App(VSCODE)}, projects={"proj": Project(repo)})
    assert make(allow, launcher=launched.append).execute("open_project", {"project": "proj"}).ok
    assert launched == [[str(VSCODE), str(repo)]]


def test_no_projects_no_tools() -> None:
    assert build_dev_tools(Allowlist()) == []


def test_dev_tools_count_as_private_reads(repo: Path) -> None:
    tools = build_dev_tools(project(repo, tests=Check(("uv",))))
    assert all(t.reads_private for t in tools)


# --- run_process (real processes) ------------------------------------------------------------


def test_run_process_captures_output_and_exit_code(tmp_path: Path) -> None:
    p = run_process([sys.executable, "-c", "print('hi'); raise SystemExit(3)"], tmp_path, 30)
    assert p.code == 3 and p.out.strip() == "hi"


def test_run_process_hides_the_api_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(KEY_ENV, "tvly-" + "should-not-leak")
    code = f"import os; print(os.environ.get('{KEY_ENV}', 'absent'))"
    assert run_process([sys.executable, "-c", code], tmp_path, 30).out.strip() == "absent"


def test_run_process_timeout_kills_tree(tmp_path: Path) -> None:
    marker = tmp_path / "child_alive.txt"
    # Parent starts a child that would write the marker after 4 s; both must be killed.
    child = f"import time; time.sleep(4); open(r'{marker}', 'w').write('x')"
    parent = (
        f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {child!r}]); "
        "time.sleep(60)"
    )
    with pytest.raises(ToolError, match="still running after 1 s"):
        run_process([sys.executable, "-c", parent], tmp_path, 1)
    import time

    time.sleep(5)
    assert not marker.exists()


# --- allowlist -----------------------------------------------------------------------------


def write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "tools.local.toml"
    p.write_text(text, encoding="utf-8")
    return p


def test_projects_load_and_resolve_programs(tmp_path: Path, repo: Path) -> None:
    allow = load_allowlist(
        write(
            tmp_path,
            f"""
[projects.proj]
path = '{repo}'
checks.tests = ["git", "--version"]
checks.deploy = {{ run = ["git", "status"], confirm = true, timeout = 60 }}
""",
        )
    )
    proj = allow.projects["proj"]
    assert proj.path == repo
    assert Path(proj.checks["tests"].argv[0]).name.lower() == "git.exe"
    assert proj.checks["deploy"].confirm and proj.checks["deploy"].timeout_s == 60


@pytest.mark.parametrize(
    "body",
    [
        "path = 'C:\\\\Windows'",  # not a git repo
        "path = 'relative'",
        "path = '{repo}'\nchecks.tests = []",
        "path = '{repo}'\nchecks.tests = ['definitely-not-a-program-xyz']",
        "path = '{repo}'\nchecks.Tests = ['git']",
        "path = '{repo}'\nchecks.tests = {{ run = ['git'], timeout = 99999 }}",
        "path = '{repo}'\nshell = 'rm -rf'",
    ],
)
def test_invalid_projects_rejected(tmp_path: Path, repo: Path, body: str) -> None:
    text = "[projects.proj]\n" + body.format(repo=repo)
    with pytest.raises(AllowlistError):
        load_allowlist(write(tmp_path, text))


def test_last_fetch_age(repo: Path) -> None:
    import os
    import time

    from app.tools.dev_tools import _last_fetch

    assert "never fetched" in _last_fetch(repo)
    head = repo / ".git" / "FETCH_HEAD"
    head.write_text("", encoding="utf-8")
    old = time.time() - 3 * 3600 - 5
    os.utime(head, (old, old))
    assert _last_fetch(repo) == "3 hours ago"
