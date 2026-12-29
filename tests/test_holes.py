"""The holes of a part in words: through or blind, how deep, in what steps; holes alike told together."""

import pytest

from maceff_agentcad import cli
from maceff_agentcad.engines import get_engine, list_engines

pytestmark = pytest.mark.skipif("build123d" not in list_engines() or not get_engine("build123d").available(),
                                reason="build123d backend not available")


def said(part):
    from maceff_agentcad.holes import hole_lines, read_holes
    return hole_lines(read_holes(part))


@pytest.fixture
def b():
    import build123d
    return build123d


def drilled(b, *tools, box=(20, 20, 20)):
    part = b.Box(*box)
    for tool in tools:
        part = part - tool
    return part


def test_through_and_blind_from_either_side(b):
    part = drilled(b, b.Pos(-10, 0, 0) * b.Cylinder(2, 10), b.Pos(0, 0, 3) * b.Cylinder(2, 4),
                   b.Pos(10, 0, -3) * b.Cylinder(2, 4), box=(40, 20, 10))
    assert sorted(said(part)) == ["hole d 4 along z, blind, 4 deep from +z: at x 0, y 0, z 1 to 5",
                                  "hole d 4 along z, blind, 4 deep from -z: at x 10, y 0, z -5 to -1",
                                  "hole d 4 along z, through, 10 long: at x -10, y 0, z -5 to 5"]


def test_holes_alike_are_told_together(b):
    part = drilled(b, *(b.Pos(x, 0, 0) * b.Cylinder(1.6, 10) for x in (12, -12, 0)), box=(40, 20, 10))
    assert said(part) == ["3 x hole d 3.2 along z, through, 10 long: at x -12, y 0, z -5 to 5; x 0, y 0, z -5 to 5; "
                          "x 12, y 0, z -5 to 5"]


def test_many_places_are_counted_past_the_sixth(b):
    part = drilled(b, *(b.Pos(5 * i - 20, 0, 0) * b.Cylinder(1, 10) for i in range(9)), box=(60, 20, 10))
    line, = said(part)
    assert line.startswith("9 x hole d 2 ") and line.endswith("; and 3 more")


@pytest.mark.parametrize("name, words", [
    ("bore", "hole along z, d 8 for 3, then d 4 for 17, through, 20 long"),
    ("sink", "hole along z, d 8 narrowing to 4 in 2, then d 4 for 18, through, 20 long"),
    ("drill", "hole along z, d 6 for 10, then a point 2 deep, blind, 12 deep from +z"),
    ("ball", "hole along z, d 6 for 10, then a ball for 3, blind, 13 deep from +z"),
    ("ring", "hole along z, d 6 for 8, then d 8 for 4, then d 6 for 8, through, 20 long"),
    ("void", "hole d 8 along z, closed at both ends, 8 long"),
])
def test_the_steps_of_a_hole_in_order(b, name, words):
    top = b.Pos(0, 0, 5) * b.Cylinder(3, 10)
    tools = {"bore": [b.Cylinder(2, 20), b.Pos(0, 0, 8.5) * b.Cylinder(4, 3)],
             "sink": [b.Cylinder(2, 20), b.Pos(0, 0, 9) * b.Cone(2, 4, 2)],
             "drill": [top, b.Pos(0, 0, -1) * b.Rot(180, 0, 0) * b.Cone(3, 0, 2)],
             "ball": [top, b.Sphere(3)],
             "ring": [b.Cylinder(3, 20), b.Cylinder(4, 4)],
             "void": [b.Cylinder(4, 8)]}[name]
    line, = said(drilled(b, *tools))
    assert line.split(": at ")[0] == words


def test_a_slot_and_its_direction_across(b):
    from maceff_agentcad.holes import read_holes, record
    slot = b.extrude(b.Pos(0, 0, -5) * b.Rot(0, 0, 90) * b.SlotOverall(12, 4), 10)
    part = drilled(b, slot, box=(30, 30, 10))
    assert said(part) == ["slot 4 wide, 12 long, along z, through, 10 long: at x 0, y 0, z -5 to 5"]
    rec, = record(read_holes(part))
    assert rec["slot_direction"] == pytest.approx([0, 1, 0], abs=1e-6) and rec["open"] == [True, True]


def test_the_two_round_ends_of_two_slots_are_not_a_third(b):
    slots = [b.extrude(b.Pos(x, 0, -5) * b.SlotOverall(12, 4), 10) for x in (-8, 8)]
    assert said(drilled(b, *slots, box=(40, 20, 10)))[0].startswith("2 x slot 4 wide, 12 long")


def test_a_rounded_pocket_has_no_slot(b):
    pocket = b.extrude(b.Pos(0, 0, 2) * b.RectangleRounded(20, 12, 3), 3)
    assert said(drilled(b, pocket, box=(40, 20, 10))) == []


def test_a_groove_round_a_core_is_no_hole(b):
    ring = b.Pos(0, 0, 3) * (b.Cylinder(8, 4) - b.Cylinder(5, 4))
    assert said(drilled(b, ring, box=(30, 30, 10))) == ["groove d 16 along z round a core, 4 long: at x 0, y 0, z 1 to 5",
                                                       "round d 10 along z, 4 long: at x 0, y 0, z 1 to 5"]


def test_a_hole_slit_open_says_how_far_round_it_goes(b):
    line, = said(drilled(b, b.Cylinder(3, 10), b.Pos(5, 0, 0) * b.Box(10, 1, 10), box=(20, 20, 10)))
    assert line.startswith("hole d 6 along z (open at its side, 340.8 degrees round), through")


def test_a_tube_is_crossed_by_two_holes(b):
    tube = b.Cylinder(10, 40) - b.Cylinder(8, 40) - b.Rot(0, 90, 0) * b.Cylinder(2, 40)
    lines = said(tube)
    assert lines[0].startswith("2 x hole d 4 along x, through, ")
    assert [x.split(":")[0] for x in lines[1:]] == ["hole d 16 along z, through, 40 long", "round d 20 along z, 40 long"]


def test_a_turned_part_keeps_its_words(b):
    part = b.Rot(0, 30, 0) * drilled(b, b.Pos(0, 0, 3) * b.Cylinder(2, 4), box=(20, 20, 10))
    assert said(part)[0].startswith("hole d 4 along (0.5, 0, 0.866), blind, 4 deep from (0.5, 0, 0.866): at ")


def test_holes_in_half_faces_are_whole_and_no_slot_lies_between(b):
    """Two thin tubes cut through their axes and joined with the seams left in, as some systems write a STEP file."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
    tube = b.Cylinder(3.05, 10) - b.Cylinder(3, 10)
    whole = b.Pos(0, 0, -6) * b.Box(60, 20, 2) + b.Pos(-10, 0, 0) * tube + b.Pos(10, 0, 0) * tube
    pieces = [(whole & b.Pos(at, 0, 0) * b.Box(wide, 100, 100)).solids()[0].wrapped
              for at, wide in ((-60, 100), (0, 20), (60, 100))]
    joined = BRepAlgoAPI_Fuse(BRepAlgoAPI_Fuse(pieces[0], pieces[1]).Shape(), pieces[2]).Shape()
    split = b.Compound(joined)
    assert len(split.faces()) > len(whole.faces())
    assert said(split) == said(whole)


def test_each_solid_answers_for_itself(b):
    pair = b.Compound([drilled(b, b.Cylinder(3, 10), box=(20, 20, 10)), b.Cylinder(2.8, 14)])
    assert [x.split(":")[0] for x in said(pair)] == ["hole d 6 along z, through, 10 long", "round d 5.6 along z, 14 long"]


def test_the_command_prints_and_records_them(b, tmp_path, capsys):
    import json
    source = tmp_path / "plate.step"
    b.export_step(drilled(b, b.Cylinder(2, 10), box=(20, 20, 10)), str(source))
    cli.main(["probe", "inventory", str(source), "-o", str(tmp_path / "inv.json")])
    out = capsys.readouterr().out
    assert "holes and round bodies:\n  hole d 4 along z, through, 10 long: at x 0, y 0, z -5 to 5\n" in out
    rec, = json.loads((tmp_path / "inv.json").read_text())["holes"]
    assert rec["open"] == [True, True] and rec["steps"][0]["d_from"] == pytest.approx(4)
    b.export_step(b.Box(5, 5, 5), str(source))
    cli.main(["probe", "inventory", str(source)])
    assert "holes and round bodies: none" in capsys.readouterr().out


def test_a_part_of_too_many_faces_says_so(b, tmp_path, capsys, monkeypatch):
    from maceff_agentcad import holes
    monkeypatch.setattr(holes, "MAX_FACES", 5)
    source = tmp_path / "box.step"
    b.export_step(b.Box(5, 5, 5), str(source))
    cli.main(["probe", "inventory", str(source)])
    assert "holes: not told one by one, the part has too many faces" in capsys.readouterr().out
