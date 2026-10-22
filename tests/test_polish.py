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
    assert text.endswith(f'"{UV}" run python -m app.main --wake\r\n')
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
