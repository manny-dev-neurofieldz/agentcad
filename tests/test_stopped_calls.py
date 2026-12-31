"""A command that is stopped takes its worker with it, and check says nothing of what is no page."""
import json
import os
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
from maceff_agentcad.engines.subprocess_worker import end_with_parent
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
        "import json, os, sys\nfrom maceff_agentcad.engines.subprocess_worker import LIFELINE_ENV, end_with_parent\n"
        f"sys.platform = {platform!r}\nend_with_parent(30)\njob = json.load(open(sys.argv[1]))\n"
        "json.dump({'left': LIFELINE_ENV in os.environ}, open(job['result_path'], 'w'))\n")
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(tmp_path), os.environ.get("PYTHONPATH", "")]))
    began = time.monotonic()
    assert run_worker("quick", {}, 60, label="x") == {"left": False}
    assert time.monotonic() - began < 20


def test_check_refuses_what_is_no_page_and_a_time_that_is_none(tmp_path, capsys):
    for name in ("pic.png", "job.toml", "noname"):
        (tmp_path / name).write_text("x")
        rc, out, err = run_cli(capsys, "check", tmp_path / name)
        assert rc == 1 and "is not a page" in err and "OK" not in out
    for limit in ("0", "-5", "1.5"):
        rc, _, err = run_cli(capsys, "check", tmp_path / "page.html", f"--timeout={limit}")
        assert rc == 2 and "is not a time" in err
