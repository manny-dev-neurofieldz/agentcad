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


@pytest.mark.skipif(os.name != "posix", reason="process signals as on Linux and macOS")
@pytest.mark.parametrize("platform", [sys.platform, "elsewhere"])
def test_a_process_ends_with_the_one_that_started_it(tmp_path, platform):
    child = (f"import sys, time; sys.platform = {platform!r}\n"
             "from maceff_agentcad.engines.subprocess_worker import end_with_parent\n"
             "end_with_parent(0.1); print('up', flush=True); time.sleep(60)")
    parent = subprocess.Popen(
        [sys.executable, "-c", f"import subprocess, sys; p = subprocess.Popen([sys.executable, '-c', {child!r}]); "
                               "print(p.pid, flush=True); p.wait()"], stdout=subprocess.PIPE, encoding="utf-8")
    said = {parent.stdout.readline().strip(), parent.stdout.readline().strip()}
    pid = int((said - {"up"}).pop())
    assert "up" in said and not gone(pid, 0.5)
    parent.kill()
    parent.wait()
    parent.stdout.close()
    assert gone(pid)


def test_check_refuses_what_is_no_page_and_a_time_that_is_none(tmp_path, capsys):
    for name in ("pic.png", "job.toml", "noname"):
        (tmp_path / name).write_text("x")
        rc, out, err = run_cli(capsys, "check", tmp_path / name)
        assert rc == 1 and "is not a page" in err and "OK" not in out
    for limit in ("0", "-5", "1.5"):
        rc, _, err = run_cli(capsys, "check", tmp_path / "page.html", f"--timeout={limit}")
        assert rc == 2 and "is not a time" in err
