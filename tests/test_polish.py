import subprocess
import sys
from pathlib import Path

import pytest

from app.brain import Brain, BrainError, OllamaUnreachable
from app.config import Settings
from app.main import wait_for_ollama
from app.startup import FILE_NAME, MARKER, StartupError, disable, enable, script, status

UV = Path(sys.executable)  # any existing file stands in for uv.exe


# --- startup -------------------------------------------------------------------------------


def test_enable_status_disable(tmp_path: Path) -> None:
    assert "does not start" in status(tmp_path)
    target = enable(wake=True, folder=tmp_path, uv=UV)
    text = target.read_bytes().decode("utf-8")
    assert target.name == FILE_NAME and MARKER in text
    assert text.endswith(f'"{UV}" run python -m app.main --wake\r\nif errorlevel 1 pause\r\n')
    assert "hands-free" in status(tmp_path)
    enable(wake=False, folder=tmp_path, uv=UV)  # re-enable switches mode
    assert "push-to-talk" in status(tmp_path)
    assert disable(tmp_path)
    assert not (tmp_path / FILE_NAME).exists()
    assert not disable(tmp_path)


def test_foreign_file_is_never_overwritten_or_deleted(tmp_path: Path) -> None:
    other = tmp_path / FILE_NAME
    other.write_bytes(b"@echo off\r\necho mine\r\n")
    with pytest.raises(StartupError, match="not overwriting"):
        enable(wake=True, folder=tmp_path, uv=UV)
    with pytest.raises(StartupError, match="not deleting"):
        disable(tmp_path)
    assert other.read_bytes() == b"@echo off\r\necho mine\r\n"


@pytest.mark.parametrize("bad", ['C:\\a"b', "C:\\100%\\x", "C:\\a^b"])
def test_unsafe_paths_are_refused(bad: str) -> None:
    with pytest.raises(StartupError, match="can't quote safely"):
        script(Path(bad), Path("C:\\ok"), wake=True)


def test_generated_script_runs_under_cmd(tmp_path: Path) -> None:
    """Run the generated .cmd for real, with python standing in for uv, to prove the
    quoting and cd work (uv's 'run python -m app.main' args are swallowed by -c)."""
    fake_uv = tmp_path / "fake uv.cmd"  # a space in the path, like 'Program Files'
    fake_uv.write_text("@echo off\r\necho ARGS=%*& cd\r\n", encoding="utf-8")
    cmd_file = tmp_path / "run.cmd"
    cmd_file.write_text(script(fake_uv, tmp_path, wake=True), encoding="utf-8", newline="")
    out = subprocess.run(["cmd", "/c", str(cmd_file)], capture_output=True, text=True).stdout
    assert "ARGS=run python -m app.main --wake" in out
    assert str(tmp_path) in out


# --- waiting for Ollama --------------------------------------------------------------------


class FlakyBrain(Brain):
    def __init__(self, fail_times: int, error: type[BrainError] = OllamaUnreachable) -> None:
        super().__init__(Settings(), client=None)  # type: ignore[arg-type]
        self.fail_times, self.error, self.calls = fail_times, error, 0

    def check(self) -> None:
        self.calls += 1
        if self.calls <= self.fail_times:
            raise self.error("down")


def test_waits_until_ollama_is_up() -> None:
    slept: list[float] = []
    brain = FlakyBrain(fail_times=3)
    wait_for_ollama(brain, 90, sleep=slept.append)
    assert brain.calls == 4 and slept == [2, 2, 2]


def test_gives_up_after_timeout() -> None:
    slept: list[float] = []
    with pytest.raises(OllamaUnreachable):
        wait_for_ollama(FlakyBrain(fail_times=1000), 10, sleep=slept.append)
    assert sum(slept) == 10


def test_missing_model_fails_immediately() -> None:
    slept: list[float] = []
    brain = FlakyBrain(fail_times=1, error=BrainError)
    with pytest.raises(BrainError):
        wait_for_ollama(brain, 90, sleep=slept.append)
    assert slept == [] and brain.calls == 1


# --- logs ------------------------------------------------------------------------------------


def test_log_file_rotates(tmp_path: Path) -> None:
    code = (
        "import logging, sys\n"
        "from pathlib import Path\n"
        "from app.config import Settings\n"
        "from app.main import setup_logging\n"
        f"setup_logging(Settings(log_dir=Path(r'{tmp_path}')))\n"
        "log = logging.getLogger('t')\n"
        "for i in range(30000): log.info('x' * 100)\n"
    )
    root = Path(__file__).resolve().parent.parent
    subprocess.run([sys.executable, "-c", code], cwd=root, check=True)
    files = sorted(p.name for p in tmp_path.iterdir())
    assert files == ["jarvis.log", "jarvis.log.1", "jarvis.log.2", "jarvis.log.3"]
    assert all((tmp_path / f).stat().st_size <= 1_000_200 for f in files)


# --- single instance / start now -------------------------------------------------------


def test_single_instance_mutex() -> None:
    import uuid

    from app.single_instance import acquire

    name = "Local\\JarvisTest" + uuid.uuid4().hex
    assert acquire(name)
    # A second process must be refused while this one holds the mutex.
    code = f"from app.single_instance import acquire; print(acquire(r'{name}'))"
    root = Path(__file__).resolve().parent.parent
    out = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True)
    assert out.stdout.strip() == "False"


def test_mutex_is_released_when_the_holder_exits() -> None:
    import uuid

    name = "Local\\JarvisTest" + uuid.uuid4().hex
    code = f"from app.single_instance import acquire; print(acquire(r'{name}'))"
    root = Path(__file__).resolve().parent.parent
    for _ in range(2):  # each process exits (even if it had crashed) and frees it
        out = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True)
        assert out.stdout.strip() == "True"


def test_script_pauses_on_error(tmp_path: Path) -> None:
    assert script(UV, tmp_path, wake=False).endswith("if errorlevel 1 pause\r\n")


def test_enable_cli_starts_now_unless_told_not_to(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.startup as st

    started: list[Path] = []
    monkeypatch.setattr(st, "start_now", started.append)
    monkeypatch.setattr(st, "startup_dir", lambda: tmp_path)
    monkeypatch.setattr(st, "running_pid", lambda: None)  # ignore a real running Jarvis
    monkeypatch.setattr(st.shutil, "which", lambda name: str(UV))
    assert st.main(["enable", "--push-to-talk", "--no-start"]) == 0
    assert started == []
    assert st.main(["enable", "--wake"]) == 0
    assert started == [tmp_path / FILE_NAME]


# --- hidden (background) mode -------------------------------------------------------------


def test_hidden_mode_creates_marked_shortcut_and_switches_modes(tmp_path: Path) -> None:
    from app.startup import LNK_MARKER, LNK_NAME, enabled_file, shortcut_description

    enable(wake=True, folder=tmp_path, uv=UV)  # console mode first
    link = enable(wake=True, folder=tmp_path, hidden=True, pythonw=UV)  # real .lnk via COM
    assert link.name == LNK_NAME and link.exists()
    assert shortcut_description(link) == LNK_MARKER
    assert not (tmp_path / FILE_NAME).exists()  # only one way of starting
    assert enabled_file(tmp_path) == link
    assert "hidden in the background" in status(tmp_path)
    enable(wake=True, folder=tmp_path, uv=UV)  # and back again
    assert not link.exists() and (tmp_path / FILE_NAME).exists()
    assert disable(tmp_path)
    assert enabled_file(tmp_path) is None


def test_hidden_needs_wake(tmp_path: Path) -> None:
    with pytest.raises(StartupError, match="needs --wake"):
        enable(wake=False, folder=tmp_path, hidden=True, pythonw=UV)


def test_shortcut_paths_with_quotes_are_literal(tmp_path: Path) -> None:
    from app.startup import shortcut_description, write_shortcut

    folder = tmp_path / "it's $(evil) here"
    folder.mkdir()
    link = folder / "x.lnk"
    write_shortcut(link, UV, "-m app.main --background", folder)
    assert link.exists()
    assert shortcut_description(link) == "Created by Jarvis (python -m app.startup)"


def test_foreign_shortcut_is_not_deleted(tmp_path: Path) -> None:
    from app.startup import LNK_NAME, _powershell, _ps_quote

    link = tmp_path / LNK_NAME
    _powershell(
        f"$s = (New-Object -ComObject WScript.Shell).CreateShortcut({_ps_quote(str(link))}); "
        f"$s.TargetPath = {_ps_quote(str(UV))}; $s.Save()"
    )
    with pytest.raises(StartupError, match="not deleting"):
        disable(tmp_path)
    assert link.exists()


def test_running_pid_and_stop(tmp_path: Path) -> None:
    from app.startup import running_pid, stop

    pid_file = tmp_path / "jarvis.pid"
    assert running_pid(pid_file) is None
    pid_file.write_text("999999", encoding="utf-8")  # no such process
    assert running_pid(pid_file) is None
    assert not stop(pid_file) and not pid_file.exists()
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        pid_file.write_text(str(proc.pid), encoding="utf-8")
        assert running_pid(pid_file) == proc.pid
        assert stop(pid_file)
        assert proc.wait(timeout=10) != 0 and not pid_file.exists()
    finally:
        proc.kill()


def test_pid_of_a_non_python_process_is_not_trusted(tmp_path: Path) -> None:
    from app.startup import running_pid

    proc = subprocess.Popen(["cmd", "/c", "ping -n 30 127.0.0.1 >NUL"])
    try:
        pid_file = tmp_path / "jarvis.pid"
        pid_file.write_text(str(proc.pid), encoding="utf-8")
        assert running_pid(pid_file) is None  # PID reused by something else: never killed
    finally:
        proc.kill()


@pytest.mark.parametrize("extra", [["--text-only"], ["--mute"]])
def test_background_rejects_incompatible_flags(extra: list[str]) -> None:
    from app.main import run

    with pytest.raises(SystemExit):
        run(["--background", *extra])
