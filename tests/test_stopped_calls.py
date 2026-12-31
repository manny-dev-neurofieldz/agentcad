"""A command that is stopped takes with it what it started, and check says nothing of what is no page."""
import json
import os
import signal
import subprocess
import sys
import time

import pytest

from tests.gcode_fixtures import run_cli

SLOW = "import os, time\ndef build(a=1):\n    open({pid!r}, 'w').write(str(os.getpid()))\n    time.sleep(120)\n"


def gone(pid, within=10.0):
    until = time.monotonic() + within
    while time.monotonic() < until:
        try:
            os.kill(pid, 0)
            with open(f"/proc/{pid}/stat") as f:                  # killed, and not collected yet by whoever adopted it
                if f.read().rsplit(")", 1)[1].split()[0] == "Z":
                    return True
        except ProcessLookupError:
            return True
        except FileNotFoundError:
            pass
        time.sleep(0.1)
    return False


@pytest.mark.skipif(os.name != "posix", reason="process signals as on Linux and macOS")
def test_the_worker_of_a_call_that_ran_out_of_time_ends_with_it(tmp_path, capsys):
    pytest.importorskip("build123d")
    source, pid = tmp_path / "slow.py", tmp_path / "pid"
    source.write_text(SLOW.format(pid=str(pid)))
    call = json.dumps({"source_file": str(source), "output_dir": str(tmp_path / "out"), "engine": "build123d"})
    for limit in (8, 30):                                          # a busy machine may need longer to get to the build
        rc, out, err = run_cli(capsys, "tool", "run", "maceff_agentcad_render", "--input", call, "--timeout", limit)
        assert rc == 0 and json.loads(out)["timed_out"], err
        if pid.exists():
            break
    assert gone(int(pid.read_text()))


HOLDS = """import ctypes, os, sys
from maceff_agentcad.lifeline import end_with_parent
{early}
sys.platform = {platform!r}
end_with_parent()
open({pid!r} + ".new", "w").write(str(os.getpid())); os.rename({pid!r} + ".new", {pid!r})
ctypes.PyDLL(None).sleep(60)        # as a kernel call does: no thread of this process runs until it ends
"""


@pytest.mark.skipif(os.name != "posix", reason="process signals as on Linux and macOS")
@pytest.mark.parametrize("platform", sorted({sys.platform, "elsewhere"}))
@pytest.mark.parametrize("early", [False, True])
def test_a_worker_ends_with_its_command_whatever_it_is_in(tmp_path, monkeypatch, early, platform):
    """In a call that holds the interpreter, and when the command died before the worker began to watch."""
    pid, go = tmp_path / "pid", tmp_path / "go"
    wait = f"import time; open({str(pid)!r}, 'w').write(str(os.getpid()))\nwhile not os.path.exists({str(go)!r}): time.sleep(0.02)"
    (tmp_path / "holds.py").write_text(HOLDS.format(pid=str(pid), early=wait if early else "", platform=platform))
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(tmp_path), os.environ.get("PYTHONPATH", "")]))
    command = subprocess.Popen([sys.executable, "-c", "from maceff_agentcad.engines.subprocess_worker import run_worker\n"
                                                      "run_worker('holds', {}, 60, label='x')"])
    until = time.monotonic() + 20
    while not (pid.exists() and pid.read_text()) and time.monotonic() < until:
        time.sleep(0.02)
    worker = int(pid.read_text())
    assert not gone(worker, 0.5)
    command.kill()
    command.wait()
    go.write_text("")
    assert gone(worker, 5)


@pytest.mark.skipif(os.name != "posix", reason="process signals as on Linux and macOS")
@pytest.mark.parametrize("platform", sorted({sys.platform, "elsewhere"}))
def test_a_worker_that_ends_by_itself_is_not_waited_on(tmp_path, monkeypatch, platform):
    from maceff_agentcad.engines.subprocess_worker import run_worker
    (tmp_path / "quick.py").write_text(
        "import json, os, sys\nfrom maceff_agentcad.lifeline import LIFELINE_ENV, end_with_parent\n"
        f"sys.platform = {platform!r}\nend_with_parent(30)\njob = json.load(open(sys.argv[1]))\n"
        "json.dump({'left': LIFELINE_ENV in os.environ}, open(job['result_path'], 'w'))\n")
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(tmp_path), os.environ.get("PYTHONPATH", "")]))
    began = time.monotonic()
    assert run_worker("quick", {}, 60, label="x") == {"left": False}
    assert time.monotonic() - began < 20


#: The start of another's program as on ``platform``: the script itself, told where it is.
AS_ON = "import runpy, sys\nsys.platform = {platform!r}\nsys.argv[:1] = []\nrunpy.run_path(sys.argv[0], run_name='__main__')\n"


def started_as_on(platform):
    from maceff_agentcad import lifeline
    return [sys.executable, "-I", "-S", "-c", AS_ON.format(platform=platform), lifeline.SCRIPT[-1]]


def program(folder, body, name="program"):
    path = folder / name
    path.write_text(f"#!{sys.executable}\nimport os, signal, sys, time\n{body}\n")
    path.chmod(0o755)
    return str(path)


@pytest.mark.skipif(os.name != "posix", reason="process signals as on Linux and macOS")
@pytest.mark.parametrize("platform", sorted({sys.platform, "elsewhere"}))
@pytest.mark.parametrize("caller", ["OpenSCAD", "slicer"])
def test_openscad_and_the_slicer_end_with_their_command(tmp_path, caller, platform):
    pid = tmp_path / "pid"
    slow = program(tmp_path, f"open({str(pid)!r}, 'w').write(str(os.getpid()))\ntime.sleep(60)")
    call = {"OpenSCAD": f"from maceff_agentcad.engines.openscad import OpenSCADEngine\ne = OpenSCADEngine(); e._binary = {slow!r}\ne._run(['x'])",
            "slicer": f"from maceff_agentcad.targets.slicer_run import run_slicer\nrun_slicer({slow!r}, [], 60)"}[caller]
    command = subprocess.Popen([sys.executable, "-c", f"from maceff_agentcad import lifeline\nlifeline.SCRIPT = {started_as_on(platform)!r}\n{call}"])
    until = time.monotonic() + 20
    while not (pid.exists() and pid.read_text()) and time.monotonic() < until:
        time.sleep(0.02)
    running = int(pid.read_text())
    assert not gone(running, 0.5)
    command.kill()
    command.wait()
    assert gone(running, 5)


@pytest.mark.skipif(os.name != "posix", reason="process signals as on Linux and macOS")
@pytest.mark.parametrize("platform", sorted({sys.platform, "elsewhere"}))
def test_a_program_started_so_is_as_if_started_plainly(tmp_path, monkeypatch, platform):
    """Its arguments, environment, output, exit status, the signal it dies of, and its own way with a closed pipe."""
    from maceff_agentcad import lifeline
    monkeypatch.setattr(lifeline, "SCRIPT", started_as_on(platform))
    says = program(tmp_path, "print(sys.argv[1:], os.environ.get('HERE'), 'MACEFF_AGENTCAD_LIFELINE' in os.environ)\n"
                             "print('no', file=sys.stderr); sys.exit(3)")
    done = lifeline.run([says, "-D", "a=\u00d8 b"], timeout=60, env={**os.environ, "HERE": "yes"})
    assert (done.returncode, done.stdout, done.stderr) == (3, "['-D', 'a=\u00d8 b'] yes False\n", "no\n")
    assert lifeline.run([program(tmp_path, "os.kill(os.getpid(), signal.SIGSEGV)")], timeout=60).returncode == -signal.SIGSEGV
    shell = tmp_path / "ignores"
    shell.write_text("#!/bin/sh\ntrap - PIPE\nkill -PIPE $$\necho ignored\n")
    shell.chmod(0o755)
    assert lifeline.run([str(shell)], timeout=60).returncode == -signal.SIGPIPE
    with pytest.raises(subprocess.TimeoutExpired):
        lifeline.run([program(tmp_path, "time.sleep(60)")], timeout=1)
    with pytest.raises(FileNotFoundError):
        lifeline.run(["no-such-program-here"], timeout=60)


def test_check_refuses_what_is_no_page_and_a_time_that_is_none(tmp_path, capsys):
    for name in ("pic.png", "job.toml", "noname"):
        (tmp_path / name).write_text("x")
        rc, out, err = run_cli(capsys, "check", tmp_path / name)
        assert rc == 1 and "is not a page" in err and "OK" not in out
    for limit in ("0", "-5", "1.5"):
        rc, _, err = run_cli(capsys, "check", tmp_path / "page.html", f"--timeout={limit}")
        assert rc == 2 and "is not a time" in err
