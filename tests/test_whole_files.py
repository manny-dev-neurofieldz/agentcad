"""A file is there whole or not at all: on a full disk `export` said "Exported" over half an STL, and the other commands
refused but left the first part of their file under its name."""
import os
import resource
import signal
import stat
import subprocess
import sys
import time

import pytest

from maceff_agentcad import whole
from tests.gcode_fixtures import plain_a

BALL = "from build123d import *\n\ndef build():\n    return Sphere(10) - Cylinder(2, 30)\n"


def leftovers(folder):
    return sorted(p.name for p in folder.iterdir() if p.name.startswith("."))


def test_an_earlier_file_stays_until_the_new_one_is_complete(tmp_path):
    there = tmp_path / "a.json"
    there.write_text("old")
    there.chmod(0o640)
    with whole.writing(there) as part:
        part.write_text("new")
        assert there.read_text() == "old" and part.name == "a.json"
    assert there.read_text() == "new" and stat.S_IMODE(there.stat().st_mode) == 0o640
    with pytest.raises(KeyboardInterrupt):
        with whole.writing(there) as part:
            part.write_text("half")
            raise KeyboardInterrupt
    assert there.read_text() == "new" and leftovers(tmp_path) == []


def test_an_error_names_the_file_asked_for(tmp_path):
    with pytest.raises(OSError) as e:
        with whole.writing(tmp_path / "a.json") as part:
            raise OSError(28, "No space left on device", str(part))
    assert e.value.filename == str(tmp_path / "a.json") and not any(tmp_path.iterdir())


def test_a_link_stays_a_link_and_a_device_is_written_in_place(tmp_path):
    (tmp_path / "far").mkdir()
    (tmp_path / "far" / "b.txt").write_text("old")
    (tmp_path / "a.txt").symlink_to(tmp_path / "far" / "b.txt")
    whole.put_text(tmp_path / "a.txt", "new")
    assert (tmp_path / "a.txt").is_symlink() and (tmp_path / "far" / "b.txt").read_text() == "new"
    whole.put_text(os.devnull, "x")
    assert not os.path.isfile(os.devnull)


def test_a_file_in_a_locked_folder_is_written_over_in_place(tmp_path, monkeypatch):
    there = tmp_path / "a.txt"
    there.write_text("old")
    monkeypatch.setattr(os, "access", lambda path, mode: str(path) == str(there))
    with whole.writing(there) as part:
        assert part == there


def test_a_file_that_may_not_be_written_to_is_not_replaced(tmp_path, monkeypatch):
    there = tmp_path / "a.txt"
    there.write_text("mine")
    monkeypatch.setattr(os, "access", lambda path, mode: str(path) != str(there))
    with pytest.raises(PermissionError) as e:
        whole.put_text(there, "new")
    assert e.value.filename == str(there) and there.read_text() == "mine" and leftovers(tmp_path) == []


WRITES = """
import sys, time
from maceff_agentcad import whole
with whole.writing(sys.argv[1]) as part:
    part.write_text("half")
    print("writing", flush=True)
    try:
        time.sleep(60)
    except Exception:
        print("held up", flush=True)
"""


def heard():
    """In the child: a run started with & or nohup hands on ignored signals, and the command would be right to ignore them too."""
    for number in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(number, signal.SIG_DFL)


@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP", "SIGINT"])
def test_a_command_ended_by_a_signal_leaves_nothing_and_dies_of_it(tmp_path, name):
    out = tmp_path / "out"
    out.mkdir()
    number = getattr(signal, name)
    run = subprocess.Popen([sys.executable, "-c", WRITES, str(out / "a.txt")], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, preexec_fn=heard)
    assert run.stdout.readline() == "writing\n"
    run.send_signal(number)
    rest, _ = run.communicate(timeout=20)
    assert run.returncode == -number and rest == "" and not any(out.iterdir())


@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP"])
def test_a_signal_the_command_was_started_to_ignore_does_not_end_it(tmp_path, name):
    """nohup: the terminal closes, and the file is still written."""
    number, there = getattr(signal, name), tmp_path / "a.txt"
    run = subprocess.Popen([sys.executable, "-c", WRITES.replace("time.sleep(60)", "sys.stdin.read()"), str(there)], stdin=subprocess.PIPE,
                           stdout=subprocess.PIPE, text=True, preexec_fn=lambda: signal.signal(number, signal.SIG_IGN))
    assert run.stdout.readline() == "writing\n"
    run.send_signal(number)
    rest, _ = run.communicate("", timeout=20)
    assert run.returncode == 0 and rest == "" and there.read_text() == "half"


def test_a_handler_somebody_set_is_left_alone(tmp_path):
    def mine(number, frame):
        pass
    before = signal.signal(signal.SIGTERM, mine)
    try:
        with whole.writing(tmp_path / "a.txt") as part:
            part.write_text("x")
            assert signal.getsignal(signal.SIGTERM) is mine
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        whole.put_text(tmp_path / "a.txt", "y")
        assert signal.getsignal(signal.SIGTERM) is signal.SIG_DFL
    finally:
        signal.signal(signal.SIGTERM, before)


def test_an_export_stopped_by_timeout_leaves_no_hidden_folder(tmp_path):
    pytest.importorskip("build123d")
    (tmp_path / "ball.py").write_text("import time\n" + BALL.replace("    return", "    time.sleep(30)\n    return"))
    out = tmp_path / "out"
    out.mkdir()
    run = subprocess.Popen([sys.executable, "-c", "from maceff_agentcad.cli import main; main()", "export", str(tmp_path / "ball.py"), "-o", str(out / "b.stl")],
                           preexec_fn=heard)
    for _ in range(600):
        if leftovers(out):
            break
        time.sleep(0.05)
    assert leftovers(out)
    run.terminate()
    assert run.wait(timeout=20) == -signal.SIGTERM and not any(out.iterdir())


def stl(n, head=b"made by hand"):
    return head.ljust(80) + n.to_bytes(4, "little") + bytes(50 * n)


@pytest.mark.parametrize("fmt, content, good", [
    ("stl", stl(30), True), ("stl", stl(30)[:-1], False), ("stl", stl(30)[:84 + 50 * 12], False), ("stl", b"", False),
    ("stl", stl(30, b"solid but binary"), True), ("stl", stl(30, b"solid but binary")[:-50], False),
    ("stl", b"solid a\n" + b" facet normal 0 0 1\n" * 20 + b"endsolid a\n", True),
    ("stl", b"solid a\n" + b" facet normal 0 0 1\n" * 20, False),
    ("step", b"ISO-10303-21;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n", True), ("step", b"ISO-10303-21;\nDATA;\n#1=", False),
    ("svg", b"<svg", True)])
def test_what_is_cut_short_is_told(tmp_path, fmt, content, good):
    (tmp_path / "a").write_bytes(content)
    assert (whole.cut_short(tmp_path / "a", fmt) == "") is good


def call(folder, *args, room=None):
    def held():
        signal.signal(signal.SIGXFSZ, signal.SIG_IGN)        # the write fails, as on a full disk; the writer lives
        if room:
            resource.setrlimit(resource.RLIMIT_FSIZE, (room, room))
    # without room a coverage recorder in the command would run out of it too, and that isn't what is asked
    env = {k: v for k, v in os.environ.items() if not (room and k.startswith("COVERAGE_"))}
    return subprocess.run([sys.executable, "-c", "from maceff_agentcad.cli import main; main()", *map(str, args)], cwd=folder, capture_output=True, text=True,
                          preexec_fn=held, timeout=300, env=env)


@pytest.mark.parametrize("name", ["ball.stl", "ball.step", "ball.3mf", "ball.gcode", "ball.html"])
@pytest.mark.parametrize("earlier", [False, True])
def test_a_command_that_runs_out_of_room_says_so_and_leaves_no_half_file(tmp_path, name, earlier):
    if name.endswith(("gcode", "html")):
        (tmp_path / "in.gcode").write_text(plain_a())
        args = ["gcode", "decode" if name.endswith("gcode") else "view", tmp_path / "in.gcode", "-o"]
    else:
        pytest.importorskip("build123d")
        (tmp_path / "ball.py").write_text(BALL)
        args = ["export", tmp_path / "ball.py", "-o"]
    fine = call(tmp_path, *args, tmp_path / name)
    assert fine.returncode == 0, fine.stderr
    size = (tmp_path / name).stat().st_size
    out = tmp_path / "out"
    out.mkdir()
    if earlier:
        (out / name).write_text("the one from before")
    short = call(tmp_path, *args, out / name, room=int(size * .8))
    assert short.returncode == 1 and "Exported" not in short.stdout, short.stdout
    assert "Traceback" not in short.stderr and name in short.stderr and ".maceff_agentcad_" not in short.stderr
    assert [p.name for p in out.iterdir()] == ([name] if earlier else [])
    if earlier:
        assert (out / name).read_text() == "the one from before"
