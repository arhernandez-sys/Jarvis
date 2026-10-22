"""Developer tools for the user's allowlisted git projects: status, history, open, run checks.

Read-only git only (no fetch, pull, commit or checkout). Checks are commands the user wrote
in tools.local.toml; the model only picks a project and a check name.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import Field

from app.tools.builtin import CREATE_NO_WINDOW, Allowlist, Launcher, _args_model, _choice
from app.tools.registry import Tool, ToolError
from app.web import KEY_ENV

MAX_CHANGED_FILES = 15
MAX_OUTPUT_CHARS = 1500
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
# Hardening for git on any repo: no fsmonitor hook program, no lock files, never prompt.
GIT_SAFE = ("-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false")
GIT_ENV = {
    "GIT_OPTIONAL_LOCKS": "0",
    "GIT_TERMINAL_PROMPT": "0",
    "GCM_INTERACTIVE": "never",  # Git Credential Manager: never pop up a login window
    "GH_PROMPT_DISABLED": "1",
    "GH_NO_UPDATE_NOTIFIER": "1",
}


@dataclass(frozen=True)
class Proc:
    code: int
    out: str
    seconds: float


# (argv, cwd, timeout_s) -> Proc. Injected so tests don't spawn real processes.
Runner = Callable[[Sequence[str], Path, int], Proc]


def _child_env() -> dict[str, str]:
    # Project code (and its dependencies) has no business seeing Jarvis's API key.
    env = {k: v for k, v in os.environ.items() if k.upper() != KEY_ENV}
    return {**env, **GIT_ENV, "NO_COLOR": "1"}


def run_process(argv: Sequence[str], cwd: Path, timeout_s: int) -> Proc:
    """Run argv (no shell) and return exit code + combined output. On timeout the whole
    process tree is killed (npm/uv start child processes) and ToolError is raised."""
    t0 = time.perf_counter()
    proc = subprocess.Popen(
        list(argv),
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=_child_env(),
        creationflags=CREATE_NO_WINDOW,
    )
    try:
        raw, _ = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            capture_output=True,
            creationflags=CREATE_NO_WINDOW,
        )
        proc.communicate()
        raise ToolError(f"It was still running after {timeout_s} s, so I stopped it.") from None
    out = ANSI.sub("", raw.decode("utf-8", errors="replace"))
    return Proc(proc.returncode, out, time.perf_counter() - t0)


def _last_fetch(repo: Path) -> str:
    """'3 hours ago' from .git/FETCH_HEAD, so answers say how stale 'in sync' is."""
    try:
        age = time.time() - (repo / ".git" / "FETCH_HEAD").stat().st_mtime
    except OSError:
        return "at an unknown time (never fetched here)"
    for unit, seconds in (("day", 86400), ("hour", 3600), ("minute", 60)):
        if age >= seconds:
            n = int(age // seconds)
            return f"{n} {unit}{'s' if n != 1 else ''} ago"
    return "just now"


def parse_status(porcelain: str) -> dict[str, Any]:
    """Parse `git status --porcelain=v2 --branch`."""
    info: dict[str, Any] = {
        "branch": "?", "upstream": None, "ahead": 0, "behind": 0,
        "staged": [], "unstaged": [], "untracked": [], "conflicts": [],
    }  # fmt: skip
    for line in porcelain.splitlines():
        if line.startswith("# branch.head "):
            info["branch"] = line.split(" ", 2)[2]
        elif line.startswith("# branch.upstream "):
            info["upstream"] = line.split(" ", 2)[2]
        elif line.startswith("# branch.ab "):
            ahead, behind = line.split(" ")[2:4]
            info["ahead"], info["behind"] = int(ahead), -int(behind)
        elif line.startswith(("1 ", "2 ")):
            xy = line.split(" ")[1]
            # Path is the last field (for renames, "new<TAB>old").
            path = line.split(" ", 8 if line[0] == "1" else 9)[-1].split("\t")[0]
            if xy[0] != ".":
                info["staged"].append(path)
            if xy[1] != ".":
                info["unstaged"].append(path)
        elif line.startswith("u "):
            info["conflicts"].append(line.split(" ", 10)[-1])
        elif line.startswith("? "):
            info["untracked"].append(line[2:])
    return info


def build_dev_tools(
    allow: Allowlist,
    *,
    runner: Runner = run_process,
    launcher: Launcher | None = None,
    git: str | None = None,
    gh: str | None = None,
) -> list[Tool]:
    if not allow.projects:
        return []
    git_exe = git or shutil.which("git")
    gh_exe = gh or shutil.which("gh")
    names = sorted(allow.projects)
    project_field = (_choice(names, "Which project"), ...)

    def git_out(project: str, *args: str, timeout_s: int = 30) -> str:
        if git_exe is None:
            raise ToolError("git is not installed or not on PATH.")
        p = runner([git_exe, *GIT_SAFE, *args], allow.projects[project].path, timeout_s)
        if p.code != 0:
            raise ToolError(f"git failed in {project}: {p.out.strip()[:200]}")
        return p.out

    def git_status(args: Any, fetched_now: bool = False) -> str:
        s = parse_status(
            git_out(
                args.project, "status", "--porcelain=v2", "--branch", "--untracked-files=normal"
            )
        )
        last = git_out(args.project, "log", "-1", "--format=%h %s (%cr)").strip() or "no commits"
        lines = [f"{args.project}: on branch {s['branch']}."]
        if s["upstream"]:
            sync = []
            if s["ahead"]:
                sync.append(f"{s['ahead']} commit(s) not pushed")
            if s["behind"]:
                sync.append(f"{s['behind']} commit(s) to pull")
            if fetched_now:
                basis = f"Compared with {s['upstream']} on GitHub, fetched just now: "
            else:
                fetched = _last_fetch(allow.projects[args.project].path)
                basis = (
                    f"Compared with the copy of {s['upstream']} last fetched {fetched} "
                    "(GitHub itself was not checked): "
                )
            lines.append(basis + (", ".join(sync) if sync else "in sync") + ".")
        else:
            lines.append("No upstream branch.")
        for key, label in (
            ("conflicts", "Merge conflicts"),
            ("staged", "Staged"),
            ("unstaged", "Modified, not staged"),
            ("untracked", "Untracked"),
        ):
            files = s[key]
            if files:
                shown = ", ".join(files[:MAX_CHANGED_FILES])
                more = (
                    f" and {len(files) - MAX_CHANGED_FILES} more"
                    if len(files) > MAX_CHANGED_FILES
                    else ""
                )
                lines.append(f"{label} ({len(files)}): {shown}{more}.")
        if not any(s[k] for k in ("conflicts", "staged", "unstaged", "untracked")):
            lines.append("Working tree clean.")
        lines.append(f"Last commit: {last}.")
        return "\n".join(lines)

    def recent_commits(args: Any) -> str:
        out = git_out(args.project, "log", f"-n{args.count}", "--format=%h %s (%an, %cr)")
        return f"Recent commits in {args.project}:\n{out.strip()}" if out.strip() else "No commits."

    tools = [
        Tool(
            "git_status",
            "Show a project's git branch, unpushed/unpulled commits (as of the last fetch), "
            "changed files and last commit. Read-only.",
            f"Check git status of approved projects (git_status): {', '.join(names)}.",
            _args_model("GitStatusArgs", project=project_field),
            git_status,
            reads_private=True,
        ),
        Tool(
            "recent_commits",
            "List a project's most recent commits. Read-only.",
            "List a project's recent commits (recent_commits).",
            _args_model(
                "RecentCommitsArgs",
                project=project_field,
                count=(int, Field(default=5, ge=1, le=15, description="How many commits")),
            ),
            recent_commits,
            reads_private=True,
        ),
    ]

    editor = allow.apps.get("vscode")
    if editor and launcher:

        def open_project(args: Any) -> str:
            try:
                launcher([str(editor.path), str(allow.projects[args.project].path)])
            except OSError as exc:
                raise ToolError(f"VS Code could not be started ({exc.strerror}).") from exc
            return f"Opened {args.project} in VS Code."

        tools.append(
            Tool(
                "open_project",
                "Open an approved project folder in VS Code.",
                "Open a project in VS Code (open_project).",
                _args_model("OpenProjectArgs", project=project_field),
                open_project,
            )
        )

    checks = sorted({f"{p}/{c}" for p, proj in allow.projects.items() for c in proj.checks})
    if checks:

        def find(args: Any) -> tuple[Path, Any]:
            project = allow.projects[args.project]
            check = project.checks.get(args.check)
            if check is None:
                available = ", ".join(sorted(project.checks)) or "none"
                raise ToolError(f"{args.project} has no check {args.check!r} (has: {available}).")
            return project.path, check

        def ask_run(args: Any) -> str | None:
            _, check = find(args)
            return f"Shall I run {args.check} in {args.project}?" if check.confirm else None

        def run_check(args: Any) -> str:
            cwd, check = find(args)
            p = runner(check.argv, cwd, check.timeout_s)
            verdict = "PASSED" if p.code == 0 else f"FAILED (exit code {p.code})"
            tail = p.out.strip()[-MAX_OUTPUT_CHARS:]
            return (
                f"{args.check} in {args.project} {verdict} after {p.seconds:.0f} s.\n"
                f"Last part of the output:\n<<<OUTPUT\n{tail}\nOUTPUT>>>"
            )

        check_names = sorted({c for proj in allow.projects.values() for c in proj.checks})
        tools.append(
            Tool(
                "run_check",
                "Run one of the user's configured checks (like tests or lint) in a project "
                "and report whether it passed. Only the configured commands can run.",
                f"Run configured project checks (run_check): {', '.join(checks)}.",
                _args_model(
                    "RunCheckArgs",
                    project=project_field,
                    check=(_choice(check_names, "Which check, e.g. tests"), ...),
                ),
                run_check,
                confirm=ask_run,
                reads_private=True,
            )
        )

    def check_remote(args: Any) -> str:
        # Fetch only updates remote-tracking refs; working files and branches are untouched.
        git_out(args.project, "fetch", "--quiet", "--no-tags", "origin", timeout_s=60)
        return git_status(args, fetched_now=True)

    tools.append(
        Tool(
            "check_remote",
            "Fetch the latest state from GitHub (changes no files) and then report the "
            "project's git status. Use when asked whether a project is up to date with or "
            "pushed to GitHub.",
            "Check a project against GitHub right now (check_remote).",
            _args_model("CheckRemoteArgs", project=project_field),
            check_remote,
            reads_private=True,
        )
    )
    if gh_exe is None:
        return tools

    def gh_json(project: str, *args: str) -> list[dict[str, Any]]:
        p = runner([gh_exe, *args], allow.projects[project].path, 30)
        if p.code != 0:
            raise ToolError(f"GitHub CLI failed for {project}: {p.out.strip()[:200]}")
        try:
            data = json.loads(p.out)
        except ValueError as exc:
            raise ToolError("GitHub CLI returned unreadable output.") from exc
        if not isinstance(data, list):
            raise ToolError("GitHub CLI returned unexpected output.")
        return [d for d in data if isinstance(d, dict)]

    def github_prs(args: Any) -> str:
        prs = gh_json(
            args.project, "pr", "list", "--state", "open", "--limit", "10",
            "--json", "number,title,author,isDraft,updatedAt",
        )  # fmt: skip
        if not prs:
            return f"{args.project} has no open pull requests on GitHub."
        lines = [
            f"#{p.get('number')} {str(p.get('title', ''))[:100]} by "
            f"{(p.get('author') or {}).get('login', '?')}"
            f"{' (draft)' if p.get('isDraft') else ''}, updated {str(p.get('updatedAt'))[:10]}"
            for p in prs
        ]
        # Titles are written by other people: untrusted text.
        return (
            f"Open pull requests in {args.project}:\n<<<GITHUB\n" + "\n".join(lines) + "\nGITHUB>>>"
        )

    def github_ci(args: Any) -> str:
        runs = gh_json(
            args.project, "run", "list", "--limit", "5",
            "--json", "workflowName,displayTitle,headBranch,status,conclusion,createdAt",
        )  # fmt: skip
        if not runs:
            return f"{args.project} has no GitHub Actions runs."
        lines = [
            f"{r.get('workflowName')} on {r.get('headBranch')}: "
            f"{r.get('conclusion') or r.get('status')} ({str(r.get('createdAt'))[:10]}) "
            f"- {str(r.get('displayTitle', ''))[:80]}"
            for r in runs
        ]
        return f"Latest CI runs in {args.project}:\n<<<GITHUB\n" + "\n".join(lines) + "\nGITHUB>>>"

    tools += [
        Tool(
            "github_prs",
            "List a project's open pull requests on GitHub. Read-only.",
            "List open GitHub pull requests (github_prs).",
            _args_model("GithubPrsArgs", project=project_field),
            github_prs,
            reads_private=True,
        ),
        Tool(
            "github_ci",
            "Show a project's latest GitHub Actions (CI) runs and whether they passed. Read-only.",
            "Check GitHub Actions CI results (github_ci).",
            _args_model("GithubCiArgs", project=project_field),
            github_ci,
            reads_private=True,
        ),
    ]
    return tools
