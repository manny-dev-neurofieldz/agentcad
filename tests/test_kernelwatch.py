"""A cut or a join that the kernel gets wrong is named with its line; one it gets right never is."""

import json

import pytest

from maceff_agentcad.engines import get_engine, list_engines
from tests.gcode_fixtures import run_cli

pytestmark = pytest.mark.skipif("build123d" not in list_engines() or not get_engine("build123d").available(),
                                reason="build123d backend not available")

GOOD = '''from build123d import *

def build():
    p = Box(40, 30, 12)
    p -= Pos(5, 0, 0) * Cylinder(3, 40)
    p -= Pos(-8, 0, 5) * Sphere(3)
    p += Pos(0, 0, 8) * Box(6, 6, 6)
    p -= Pos(5, 0, 0) * Cylinder(3, 40)
    p -= Pos(60, 0, 0) * Box(5, 5, 5)
    p += Pos(20, 0, 0) * Box(4, 4, 4)
    return p
'''
SHORT = GOOD[:GOOD.index("    p -= Pos(-8")] + "    return p\n"


def watched(tmp_path, text=GOOD):
    from maceff_agentcad.engines.build123d_worker import _bootstrap, _execute, _harvest
    from maceff_agentcad.engines.kernelwatch import watching
    path = tmp_path / "part.py"
    path.write_text(text)
    with watching(str(path), lambda said: None) as records:
        _harvest(_bootstrap(), _execute(str(path)), {}, [])
    return records


def test_cuts_and_joins_that_are_right_are_not_named(tmp_path):
    """A cut into air, one over a hole that is there, a join that only touches, several tools at once and a builder's."""
    from build123d.topology import Shape
    real = Shape._bool_op
    assert watched(tmp_path) == []
    assert watched(tmp_path, '''from build123d import *
with BuildPart() as part:
    Box(30, 30, 6)
    with GridLocations(8, 8, 3, 3):
        Hole(2)
    with Locations((0, 0, 3)):
        Sphere(4, mode=Mode.SUBTRACT)
    with GridLocations(4, 0, 2, 1):
        Cylinder(3, 12, mode=Mode.SUBTRACT)
    fillet(part.edges().filter_by(Axis.Z)[:1], 0.1)
''') == []
    assert Shape._bool_op is real


@pytest.mark.parametrize("line, blind, wrong, says", [
    (5, False, lambda args, tools: args[0], "this cut took 0 mm^3 off, and its tool shares 339.292 mm^3 with the part"),
    (5, True, lambda args, tools: args[0], "this cut took nothing off, though its tool is inside the part"),
    (6, True, lambda args, tools: args[0], "this cut took nothing off, though its tool is inside the part"),
    (7, False, lambda args, tools: args[0], "this join gave"),
    (6, False, lambda args, tools: tools[0], "and its tool shares")])
def test_a_wrong_part_is_named_with_the_line_that_made_it(tmp_path, monkeypatch, line, blind, wrong, says):
    """*blind*: the kernel misses what the two shapes share as well."""
    import sys

    from build123d import Solid
    from build123d.topology import Shape
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    real = Shape._bool_op

    def kernel(self, args, tools, operation):
        args, tools, frame = list(args), list(tools), sys._getframe(1)
        while frame is not None and not frame.f_code.co_filename.endswith("part.py"):
            frame = frame.f_back
        if frame is None or frame.f_lineno != line:
            return real(self, args, tools, operation)
        if isinstance(operation, BRepAlgoAPI_Common):
            return Solid() if blind else real(self, args, tools, operation)
        return wrong(args, tools)

    monkeypatch.setattr(Shape, "_bool_op", kernel)
    records = watched(tmp_path)
    assert [r["line"] for r in records] == [line], records
    assert says in records[0]["message"] and records[0]["about"] == "mesh"


def test_a_shared_volume_that_is_wrong_accuses_no_part(tmp_path, monkeypatch):
    """The kernel's answer to what two shapes share can be the wrong one, and the part right."""
    from build123d.topology import Shape
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    real = Shape._bool_op

    def kernel(self, args, tools, operation):
        made = real(self, args, tools, operation)
        return made.scale(0.9) if isinstance(operation, BRepAlgoAPI_Common) and not made.is_null else made

    monkeypatch.setattr(Shape, "_bool_op", kernel)
    assert watched(tmp_path) == []


def test_a_kernel_that_fails_at_the_shared_part_too_is_still_judged(tmp_path, monkeypatch):
    from build123d.topology import Shape
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    real = Shape._bool_op

    def kernel(took_off):
        def bool_op(self, args, tools, operation):
            args = list(args)
            if isinstance(operation, BRepAlgoAPI_Common):
                raise ValueError("Null TopoDS_Shape object")
            return real(self, args, tools, operation) if took_off else args[0]
        return bool_op

    monkeypatch.setattr(Shape, "_bool_op", kernel(True))
    assert watched(tmp_path, SHORT) == []                       # the cut was right
    monkeypatch.setattr(Shape, "_bool_op", kernel(False))
    assert "took nothing off" in watched(tmp_path, SHORT)[0]["message"]


def test_a_broken_part_is_named_though_the_break_is_away_from_the_tool(tmp_path, monkeypatch):
    from build123d import Shell, Solid
    from build123d.topology import Shape
    real, calls = Shape._bool_op, []

    def kernel(self, args, tools, operation):
        made = real(self, args, tools, operation)
        calls.append(operation)
        if len(calls) != 1:
            return made
        return Solid(Shell(sorted(made.faces(), key=lambda f: f.center().X)[1:]))          # without its side at x -20

    monkeypatch.setattr(Shape, "_bool_op", kernel)
    records = watched(tmp_path, SHORT)
    assert len(records) == 1 and records[0]["line"] == 5 and "calls invalid itself" in records[0]["message"], records


def test_a_part_without_its_through_hole_is_named_in_the_report_and_the_record(tmp_path, capsys, monkeypatch):
    """Both kernels in use when this was written lose the 8 mm hole here. One that doesn't has nothing to say."""
    monkeypatch.setenv("MACEFF_AGENTCAD_DESIGNS_DIR", str(tmp_path / "designs"))
    source = tmp_path / "lost.py"
    source.write_text("from build123d import *\ndef build():\n    return Box(40, 30, 12) - Pos(12, 0, 5) * Sphere(2) \\\n"
                      "        - Pos(12, 4, 0) * Cylinder(4, 40)\n")
    for argv in (("new-project", "lost", "-e", "build123d"), ("session", "start", "lost")):
        assert run_cli(capsys, *argv)[0] == 0
    out = "".join(run_cli(capsys, "session", "iterate", "lost", source)[1:])
    md = json.loads((tmp_path / "designs" / "lost" / "_work" / "session.json").read_text())["iterations"][0]["metadata"]
    right = abs(md["volume"] - 13781.297) < 0.1
    assert ("the kernel made a" in out) is not right
    assert bool(md.get("build_warnings")) is not right
