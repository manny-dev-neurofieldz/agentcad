"""A slicer that crashes of itself is run once more, with one thread; one that says no, or is stopped, is not."""

import os
import sys

import pytest

from maceff_agentcad.targets import slicer_run
from maceff_agentcad.targets.slicer_run import run_slicer

pytestmark = pytest.mark.skipif(os.name != "posix", reason="a program dies of a signal")


@pytest.fixture(autouse=True)
def as_installed(monkeypatch):
    monkeypatch.setattr(slicer_run, "FIRST_RUN", [])            # the suite's own slices have one thread (conftest.py)


def slicer(tmp_path, body):
    """A slicer that writes down each call, then does ``body``."""
    path = tmp_path / "slicer"
    path.write_text(f"#!{sys.executable}\nimport os, signal, sys\nopen({str(tmp_path / 'calls')!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
                    f"{body}\n")
    path.chmod(0o755)
    return str(path)


def calls(tmp_path):
    return (tmp_path / "calls").read_text().splitlines()


def test_a_crash_is_said_and_the_second_run_counts(tmp_path, capsys):
    run = run_slicer(slicer(tmp_path, "'--threads' in sys.argv or os.kill(os.getpid(), signal.SIGTRAP)"), ["-o", "x"], 60)
    assert run.returncode == 0 and calls(tmp_path) == ["-o x", "--threads 1 -o x"]
    assert "PrusaSlicer crashed (SIGTRAP); running it once more" in capsys.readouterr().err


def test_a_second_crash_is_left_as_it_is(tmp_path):
    assert run_slicer(slicer(tmp_path, "os.kill(os.getpid(), signal.SIGSEGV)"), [], 60).returncode < 0 and len(calls(tmp_path)) == 2


@pytest.mark.parametrize("body", ["sys.exit(1)", "os.kill(os.getpid(), signal.SIGTERM)", "pass"])
def test_a_refusal_and_a_stop_are_not_tried_again(tmp_path, capsys, body):
    run_slicer(slicer(tmp_path, body), [], 60)
    assert len(calls(tmp_path)) == 1 and not capsys.readouterr().err
