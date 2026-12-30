"""A shape without a solid shares nothing with anything: no measure of an overlap may read that as a fit."""

import json

import pytest

from maceff_agentcad.engines import get_engine, list_engines
from tests.gcode_fixtures import run_cli

pytestmark = pytest.mark.skipif("build123d" not in list_engines() or not get_engine("build123d").available(),
                                reason="build123d backend not available")

HEAD = "from build123d import *\n"
PLATE = HEAD + "def build(hole=6.2):\n    return Box(30, 30, 8) - Cylinder(hole / 2, 10)\n"
SOLID = HEAD + "def build(d=6.4):\n    return Cylinder(d / 2, 20)\n"
SURFACE = HEAD + "def build(d=6.4):\n    return Cylinder(d / 2, 20).shells()[0]\n"
BOTH = HEAD + "def build(d=6.4):\n    return Compound([Pos(0, 0, 60) * Box(2, 2, 2), Cylinder(d / 2, 20).shells()[0]])\n"


@pytest.fixture
def parts(tmp_path):
    for name, text in (("plate", PLATE), ("solid", SOLID), ("surface", SURFACE), ("both", BOTH)):
        (tmp_path / f"{name}.py").write_text(text)
    return tmp_path


def test_a_surface_too_thick_for_its_hole_is_refused_not_passed(parts, capsys):
    assert run_cli(capsys, "fit", parts / "plate.py", parts / "solid.py")[0] == 1            # it does not fit
    for a, b in (("plate", "surface"), ("surface", "plate")):
        rc, out, err = run_cli(capsys, "fit", parts / f"{a}.py", parts / f"{b}.py")
        assert rc == 2 and "surface.py has no solid" in err and "interference 0" not in out


def test_a_step_file_of_surfaces_is_refused_too(parts, capsys):
    import build123d as b3d
    b3d.export_step(b3d.Cylinder(3.2, 20).shells()[0], str(parts / "surface.step"))
    rc, out, err = run_cli(capsys, "fit", parts / "plate.py", parts / "surface.step")
    assert rc == 2 and "surface.step has no solid" in err


def test_faces_beside_a_solid_are_counted_on_the_way_and_in_the_record(parts, capsys):
    rc, out, err = run_cli(capsys, "fit", parts / "plate.py", parts / "both.py", "-o", parts / "o")
    assert rc == 0 and "both.py has 3 face(s) that belong to no solid" in err
    assert json.loads((parts / "o" / "fit.json").read_text())["loose_faces"] == {"b": 3}
    run_cli(capsys, "fit", parts / "plate.py", parts / "solid.py", "-o", parts / "p")
    assert "loose_faces" not in json.loads((parts / "p" / "fit.json").read_text())


def test_the_census_refuses_a_part_or_a_member_without_a_solid(parts, capsys):
    for part, member in (("plate", "surface"), ("surface", "solid")):
        rc, out, err = run_cli(capsys, "probe", "mates", parts / f"{part}.py", "--with", parts / f"{member}.py")
        assert rc == 2 and "surface" in err and "has no solid" in err and "no interference" not in out


def test_no_face_of_a_moved_turned_or_mirrored_solid_is_loose():
    import build123d as b3d
    from maceff_agentcad.probe import loose_faces
    one = b3d.Box(1, 2, 3) - b3d.Cylinder(0.2, 5)
    many = b3d.Compound([b3d.Pos(5, 0, 0) * one, b3d.Pos(0, 9, 0) * b3d.Rot(10, 20, 30) * one, b3d.mirror(one, b3d.Plane.XY)])
    assert loose_faces(one) == loose_faces(many) == loose_faces(b3d.Pos(1, 1, 1) * many) == 0
    assert loose_faces(b3d.Compound([many, b3d.Rectangle(1, 1)])) == 1


def test_a_part_that_is_not_a_file_is_said_once_and_plainly(parts, capsys):
    rc, out, err = run_cli(capsys, "fit", parts / "plate.py", parts / "nosuch.step")
    assert rc == 2 and "nosuch.step is not a file" in err and len(err.strip().splitlines()) == 1
