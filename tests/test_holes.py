"""The holes of a part in words: through or blind, how deep, in what steps; holes alike told together."""

import pytest

from maceff_agentcad import cli, holes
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
    assert said(part) == ["slot 4 wide, 12 long towards y, along z, through, 10 long: at x 0, y 0, z -5 to 5"]
    rec, = record(read_holes(part))
    assert rec["slot_direction"] == pytest.approx([0, 1, 0], abs=1e-6) and rec["open"] == [True, True]


def test_the_two_round_ends_of_two_slots_are_not_a_third(b):
    slots = [b.extrude(b.Pos(x, 0, -5) * b.SlotOverall(12, 4), 10) for x in (-8, 8)]
    assert said(drilled(b, *slots, box=(40, 20, 10)))[0].startswith("2 x slot 4 wide, 12 long")


def test_slots_that_cross_say_which_way_each_runs(b):
    slot = b.extrude(b.Pos(0, 0, -5) * b.SlotOverall(20, 4), 10)
    assert said(drilled(b, slot, b.Rot(0, 0, 90) * slot, box=(30, 30, 10))) == [
        f"slot 4 wide, 20 long towards {way}, along z, through, 10 long: at x 0, y 0, z -5 to 5" for way in "xy"]


def test_an_end_open_in_part(b):
    """Found by Bez: one point on the axis can't tell. A floor that breaks into a cavity at its side, and a step set
    beside its hole."""
    floor = drilled(b, b.Pos(0, 0, 4) * b.Cylinder(3, 12), b.Pos(6, 0, -4) * b.Box(10, 10, 4))
    assert said(floor) == ["hole d 6 along z, 12 long, its +z end open and its -z end open in part: at x 0, y 0, z -2 to 10"]
    aside = drilled(b, b.Cylinder(2, 10), b.Pos(0.5, 0, 2.5) * b.Cylinder(4, 5), box=(20, 20, 10))
    assert "hole d 8 along z, 5 long, its +z end open and its -z end open in part: at x 0.5, y 0, z 0 to 5" in said(aside)


@pytest.mark.parametrize("turn", [(0, 0, 0), (31, 20, 7)])
@pytest.mark.parametrize("size", [7.112, 7.05])
def test_the_lobes_of_a_star_are_no_slots(b, turn, size, lobe=0.6, valley=1.108):
    """The six-lobed opening for a driver's bit: lobes and the valleys between them, arcs that run into each other. At the
    first size the lobes are half round, as a slot's ends are."""
    import math
    ring, tip = size / 2 - lobe, lobe + valley
    half = 2 * ring * math.cos(math.pi / 6)
    out = (half + math.sqrt(half * half - 4 * (ring * ring - tip * tip))) / 2
    at = lambda r, turn: b.Vector(r * math.cos(math.radians(turn)), r * math.sin(math.radians(turn)))
    lobes, valleys, edges = [at(ring, 60 * k) for k in range(6)], [at(out, 60 * k + 30) for k in range(6)], []
    for k in range(6):
        one, last, this, after = lobes[k], valleys[k - 1], valleys[k], lobes[(k + 1) % 6]
        t = [one + (last - one).normalized() * lobe, one + (this - one).normalized() * lobe, after + (this - after).normalized() * lobe]
        edges += [b.Edge.make_three_point_arc(t[0], at(size / 2, 60 * k), t[1]), b.Edge.make_three_point_arc(t[1], this - this.normalized() * valley, t[2])]
    star = b.Pos(0, 0, -5) * b.extrude(b.Face(b.Wire(edges)), 10)
    assert not [line for line in said(b.Rot(*turn) * drilled(b, star)) if "slot" in line]


@pytest.mark.parametrize("long, wide", [(3.4, 3.2), (8, 3.4), (40, 3.4)])
def test_a_slot_short_or_long_stays_one(b, long, wide):
    part = drilled(b, b.Pos(0, 0, -5) * b.extrude(b.SlotOverall(long, wide), 10), box=(60, 20, 10))
    line, = said(part)
    assert line.startswith("slot ")


def test_a_slots_floor_open_in_part(b):
    slot = b.extrude(b.SlotOverall(16, 4), 5)
    line, = said(drilled(b, slot, b.Pos(8, 0, -2) * b.Box(6, 10, 4), box=(30, 30, 10)))
    assert line.startswith("slot 4 wide, 16 long towards x, along z, 5 long, its +z end open and its -z end open in part")


def test_a_rounded_rim_says_both_widths(b):
    part = drilled(b, b.Cylinder(3, 10), box=(20, 20, 10))
    rim = part.edges().filter_by(b.GeomType.CIRCLE).sort_by(b.Axis.Z)[-1:]
    assert said(b.fillet(rim, 1))[0].startswith("hole along z, d 8 rounding to 6 in 1, then d 6 for 9, through, 10 long")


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


def filled(b, name):
    deep = drilled(b, b.Pos(0, 0, 3) * b.Cylinder(1.7, 12), box=(20, 20, 10))
    hole = drilled(b, b.Cylinder(1.7, 20), box=(20, 20, 10))
    return {"bar": lambda: hole + b.Pos(1.5, 0, 0) * b.Box(2, 4, 2), "pin across": lambda: hole + b.Pos(1.35, 0, 2) * b.Rot(90, 0, 0) * b.Cylinder(0.3, 4),
            "post in a blind one": lambda: deep + b.Pos(1, 0, -1) * b.Cylinder(0.4, 8), "pip": lambda: hole + b.Pos(1.7, 0, 3) * b.Sphere(0.3),
            "turned": lambda: b.Rot(20, 35, 50) * (hole + b.Pos(1.5, 0, 0) * b.Box(2, 4, 2)),
            "clear": lambda: hole, "slit": lambda: hole - b.Pos(5, 0, 0) * b.Box(10, 1, 10),
            "sloping floor": lambda: deep + (b.Cylinder(1.7, 4) & b.Pos(0, 0, -3) * b.Rot(0, 30, 0) * b.Box(20, 20, 2))}[name]()


@pytest.mark.parametrize("name, rod", [("bar", 2.2), ("pin across", 2.75), ("post in a blind one", 2.3), ("pip", 3.1), ("turned", 2.2),
                                       ("clear", None), ("slit", None), ("sloping floor", None)])
def test_what_stands_in_a_hole_is_told(b, name, rod):
    part = filled(b, name)
    hole, = [h for h in holes.read_holes(part) if h["what"] == "hole"]
    line = next(x for x in holes.hole_lines([hole]))
    assert ("something standing in it" in line) is (rod is not None) and ("open at its side" in line) is (name == "slit")
    assert hole["rod"] is None if rod is None else abs(hole["rod"] - rod) < 0.1
    assert holes.record([hole])[0].get("rod") == hole["rod"]


@pytest.mark.parametrize("name, verdict", [("bar", "blocked"), ("pin across", "between"), ("pip", "binds"), ("slit", "passes"), ("clear", "passes")])
def test_a_screw_is_judged_by_the_room_that_is_left(b, name, verdict):
    from maceff_agentcad import hardware
    told, = hardware.in_part("M3", holes.read_holes(filled(b, name)))["holes"]
    assert told["verdict"] == verdict and told["says"][0].startswith("something stands in the hole") is (name not in ("slit", "clear"))


def test_a_screw_through_two_parts_is_stuck_where_one_hole_is_filled(b):
    from maceff_agentcad import screws
    other = b.Pos(0, 0, 10) * filled(b, "clear")
    assert screws.screws(filled(b, "clear"), other, "M3")["places"][0]["verdict"] == "through"
    assert screws.screws(filled(b, "bar"), other, "M3")["places"][0]["verdict"] == "stuck"


def domed(b):
    """A cup whose floor bulges into its bore."""
    return b.Cylinder(25, 35) - b.Pos(0, 0, -12.5) * b.Cylinder(20, 10) - b.Pos(0, 0, -2.5) * b.Cylinder(15, 10) + b.Pos(0, 0, 17.5) * b.Sphere(20)


def ringed(b):
    """A round body of several steps, with a ball standing out of its end."""
    return b.Cylinder(6, 10) + b.Pos(0, 0, 7) * b.Cylinder(4, 4) + b.Pos(0, 0, 8) * b.Sphere(3) - b.Pos(0, 0, 9) * (b.Cylinder(3.9, 2) - b.Cylinder(2.9, 2))


@pytest.mark.parametrize("turn", [(90, 0, 0), (180, 0, 0), (0, 90, 0), (20, 35, 50)])
@pytest.mark.parametrize("make", [domed, ringed])
def test_a_turned_part_has_the_same_holes(b, make, turn):
    def kinds(part):
        return sorted((h["what"], round(h["high"] - h["low"], 3), tuple(sorted(round(2 * s["r_low"] + 2 * s["r_high"], 3) for s in h["steps"])))
                      for h in holes.read_holes(part))
    part = make(b)
    assert kinds(b.Rot(*turn) * part) == kinds(part)
    assert make is ringed or [k[0] for k in kinds(part)].count("hole") == 1


def test_a_pin_across_a_hole_makes_no_groove_of_it(b):
    hole = drilled(b, b.Cylinder(1.7, 20), box=(20, 20, 10)) + b.Rot(90, 0, 0) * b.Cylinder(0.5, 6)
    line = said(hole)[0]
    assert line.startswith("hole d 3.4 along z, with something standing in it")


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
