"""A place that cannot be written to is refused before the work, and every command answers for it in a line."""

import argparse
import os
import subprocess
import sys

import pytest

from maceff_agentcad import cli, outputs
from maceff_agentcad.params import BadValue
from tests.gcode_fixtures import plain_a, run_cli, write_files


def commands(parser, name=""):
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for word, below in action.choices.items():
                yield from commands(below, f"{name} {word}".strip())
            return
    yield name, parser


def with_output():
    for name, parser in commands(cli.build_parser()):
        for action in parser._actions:
            if {"-o", "--output", "--artifact", "--base-dir", "--png"} & set(action.option_strings):
                yield name, action


def asked(name, action, value):
    group, _, sub = name.partition(" ")
    return argparse.Namespace(command=group, **{f"{group}_cmd": sub or None, action.dest: str(value)})


@pytest.mark.parametrize("name, action", [pytest.param(n, a, id=f"{n} {a.option_strings[0]}") for n, a in with_output()])
def test_every_command_that_writes_refuses_what_it_cannot_write_to(tmp_path, name, action, monkeypatch):
    (tmp_path / "file").write_text("")
    with pytest.raises(BadValue, match="is a file, not a folder"):
        outputs.refuse(asked(name, action, tmp_path / "file" / "x" / "y"))
    outputs.refuse(asked(name, action, tmp_path / "new" / "x"))            # a missing folder is made
    assert not (tmp_path / "new").exists()
    says_folder = any(w in (action.help or "") + (action.metavar or "") for w in ("older", "irectory", "DIR", "go here"))
    if says_folder and name not in ("export", "printer get"):
        with pytest.raises(BadValue, match="this is a file; name a folder"):
            outputs.refuse(asked(name, action, tmp_path / "file"))
    elif name not in ("export", "printer get", "gcode view", "gcode supports"):
        with pytest.raises(BadValue, match="this is a folder; name a file"):
            outputs.refuse(asked(name, action, tmp_path))
    monkeypatch.setattr(os, "access", lambda *a: False)
    with pytest.raises(BadValue, match="can't be written to"):
        outputs.refuse(asked(name, action, tmp_path / "x"))


def test_a_file_that_may_be_written_is_no_matter_of_its_folder(tmp_path, monkeypatch):
    def given(value):
        return argparse.Namespace(command="variants", output=str(value))
    there = tmp_path / "w.json"
    there.write_text("")
    monkeypatch.setattr(os, "access", lambda path, mode: str(path) == str(there))
    outputs.refuse(given(there))
    with pytest.raises(BadValue, match="can't be written to"):
        outputs.refuse(given(tmp_path / "new.json"))
    monkeypatch.setattr(os, "access", lambda *a: False)
    with pytest.raises(BadValue, match="this file can't be written to"):
        outputs.refuse(given(there))
    with pytest.raises(BadValue, match="-o '': name a file"):
        outputs.refuse(given(""))


def test_a_locked_folder_with_files_that_may_be_written_over_is_left_to_the_command(tmp_path, monkeypatch):
    args = argparse.Namespace(command="stage", output=str(tmp_path))
    monkeypatch.setattr(os, "access", lambda path, mode: str(path) != str(tmp_path) or mode == os.X_OK)
    with pytest.raises(BadValue, match="can't be written to"):
        outputs.refuse(args)
    (tmp_path / "plate.3mf").write_text("")
    outputs.refuse(args)


def test_a_closed_output_is_no_fault(monkeypatch):
    monkeypatch.setattr(cli, "_main", lambda argv: None)
    monkeypatch.setattr(sys, "stdout", None)
    cli.main(["info"])


def test_nothing_is_read_when_the_place_is_refused(tmp_path, capsys):
    (tmp_path / "file").write_text("")
    rc, out, err = run_cli(capsys, "probe", "section", tmp_path / "nosuch.step", "--plane", "z=0", "-o", tmp_path / "file" / "x.json")
    assert rc == 2 and out == "" and err.count("\n") == 1 and "nosuch" not in err


def test_an_error_after_the_work_is_a_line_when_the_place_or_the_disk_is_at_fault(tmp_path, capsys, monkeypatch):
    a = write_files(tmp_path)["a"]
    target = tmp_path / "out.gcode"

    def fails(error):
        def write(*args, **kw):
            raise error
        monkeypatch.setattr(cli.Path, "write_text", write)
        return run_cli(capsys, "gcode", "decode", a, "-o", target)
    assert fails(OSError(28, "No space left on device")) == (1, "", f"Error: {target}: No space left on device\n")
    assert fails(FileNotFoundError(2, "No such file or directory", str(target)))[2] == f"Error: {target}: No such file or directory\n"
    with pytest.raises(FileNotFoundError):
        fails(FileNotFoundError(2, "No such file or directory", "/elsewhere"))      # ours: it keeps its traceback


def test_decode_makes_the_folder_it_is_told_to_write_in(tmp_path, capsys):
    a = write_files(tmp_path)["a"]
    assert run_cli(capsys, "gcode", "decode", a, "-o", tmp_path / "new" / "a.gcode")[0] == 0
    assert (tmp_path / "new" / "a.gcode").read_text() == plain_a()


def test_a_picture_that_cannot_be_named_so_is_refused_first(tmp_path, capsys):
    pytest.importorskip("pyvista")
    rc, out, err = run_cli(capsys, "gcode", "supports", write_files(tmp_path)["a"], "--png", tmp_path / "x.out")
    assert rc == 2 and out == "" and "a picture is named .png" in err


@pytest.mark.skipif(sys.platform == "win32", reason="pipes of a POSIX shell")
@pytest.mark.parametrize("argv", [["targets"], ["gcode", "decode", "long.gcode"]])
def test_a_reader_that_stops_early_is_no_fault(tmp_path, argv):
    (tmp_path / "long.gcode").write_text("G1 X1 E1\n" * 200_000)
    run = [sys.executable, "-c", "import sys; from maceff_agentcad.cli import main; main(sys.argv[1:])", *argv]
    read, write = os.pipe()
    os.close(read)
    done = subprocess.run(run, stdout=write, stderr=subprocess.PIPE, cwd=tmp_path, text=True)
    os.close(write)
    assert (done.returncode, done.stderr) == (141, "")
