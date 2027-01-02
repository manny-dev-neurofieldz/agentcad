"""A file with nothing in it is said to have nothing in it: "0 layers to z None; filament 0.0 mm" read like an answer, and
an empty part ended in a traceback."""
import struct

import pytest

from tests.gcode_fixtures import plain_a, run_cli

HEATS = "M104 S200\nM140 S60\nG28\nM84\n"
MOVES = "G90\nG21\n" + "".join(f"G1 X{i} Y{i} Z0.2 F3000\n" for i in range(50))


@pytest.mark.parametrize("command", ["summary", "supports"])
@pytest.mark.parametrize("text, said", [("; a file\n; of comments\n", "prints nothing"), (HEATS, "prints nothing"),
                                        (MOVES, "no filament was read"), (None, "")])
def test_a_file_that_prints_nothing_is_said_to(tmp_path, capsys, command, text, said):
    (tmp_path / "a.gcode").write_text(plain_a() if text is None else text)
    _, _, err = run_cli(capsys, "gcode", command, tmp_path / "a.gcode")
    assert said in err and ("Warning" in err) is bool(said)


@pytest.mark.parametrize("text, said", [("; a file\n; of comments\n", "prints nothing"), (HEATS, "prints nothing"),
                                        (MOVES, "no filament was read"), (None, "")])
def test_compare_and_check_say_so_too(tmp_path, capsys, text, said):
    config = plain_a()[plain_a().index("; prusaslicer_config = begin"):]
    (tmp_path / "a.gcode").write_text(plain_a())
    (tmp_path / "b.gcode").write_text(plain_a() if text is None else text + config)
    _, _, err = run_cli(capsys, "gcode", "compare", tmp_path / "a.gcode", tmp_path / "b.gcode")
    assert said in err and ("Warning: B" in err) is bool(said) and "Warning: A" not in err
    _, out, err = run_cli(capsys, "gcode", "check", tmp_path / "b.gcode")
    warned = "the file prints nothing" in out or "no filament was read" in out
    assert said in out and warned is bool(said) and "Traceback" not in err


@pytest.fixture
def parts(tmp_path):
    b = pytest.importorskip("build123d")
    b.export_step(b.Box(10, 10, 5), str(tmp_path / "box.step"))
    b.export_step(b.Compound(children=[b.Edge.make_line((0, 0, 0), (5, 0, 0))]), str(tmp_path / "line.step"))
    (tmp_path / "empty.py").write_text("from build123d import *\ndef build():\n    return Part()\n")
    (tmp_path / "empty.stl").write_bytes(bytes(80) + struct.pack("<I", 0))
    return tmp_path


@pytest.mark.parametrize("argv, said", [
    (("probe", "section", "empty.py", "--planes", "z=1"), "empty.py: it ran, and the part it gives is empty"),
    (("probe", "section", "empty.stl", "--planes", "z=1"), "an STL with no triangles in it"),
    (("compare", "box.step", "line.step"), "line.step: it has no faces"), (("compare", "line.step", "box.step"), "line.step: it has no faces"),
    (("compare", "box.step", "empty.py"), "the part it gives is empty"), (("compare", "empty.py", "box.step"), "the part it gives is empty")])
def test_an_empty_part_is_refused_in_a_line(parts, capsys, argv, said):
    rc, out, err = run_cli(capsys, *[parts / a if "." in a else a for a in argv])
    assert rc == 1 and not out and err.count("\n") == 1 and said in err


@pytest.mark.parametrize("name, other", [("left", True), ("moved", False)])
def test_a_mirrored_part_is_told_as_the_other_hand(tmp_path, capsys, name, other):
    b = pytest.importorskip("build123d")
    right = b.Box(40, 20, 4) - b.Pos(12, 5, 0) * b.Cylinder(3, 10) + b.Pos(-15, -6, 4) * b.Box(4, 3, 4)
    b.export_step(right, str(tmp_path / "right.step"))
    b.export_step(b.mirror(right, b.Plane.YZ) if other else b.Rot(0, 0, 90) * right, str(tmp_path / f"{name}.step"))
    rc, out, _ = run_cli(capsys, "compare", tmp_path / "right.step", tmp_path / f"{name}.step")
    assert rc == 0 and out.startswith("the same part") and ("it is the other hand" in out.splitlines()[0]) is other
