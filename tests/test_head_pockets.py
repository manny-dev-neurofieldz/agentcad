"""What stands in a screw head's pocket, in a countersink, and a bore that narrows by its own steps; a part with nothing in it."""

import pytest

from maceff_agentcad import cli, hardware, holes, screws
from maceff_agentcad.engines import get_engine, list_engines

pytestmark = pytest.mark.skipif("build123d" not in list_engines() or not get_engine("build123d").available(),
                                reason="build123d backend not available")
TURNS = [(0, 0, 0), (20, 35, 50)]


@pytest.fixture
def b():
    import build123d
    return build123d


def plate(b, name):
    """A plate 10 thick with a hole for an M3 screw, a pocket 6.5 wide and 4 deep for its head or a countersink, and something in it."""
    bored = b.Box(20, 20, 10) - b.Cylinder(1.7, 10)
    pocket = bored - b.Pos(0, 0, 3) * b.Cylinder(3.25, 4)
    sunk = bored - b.Pos(0, 0, 3.4) * b.Cone(1.7, 4.9, 3.2)
    return {"clear": lambda: pocket, "post": lambda: pocket + b.Pos(2.5, 0, 3) * b.Cylinder(0.5, 4),
            "bar": lambda: pocket + b.Pos(0, 2.7, 4) * b.Box(8, 1.4, 1), "thin": lambda: pocket + b.Pos(0, -2.55, 3) * b.Cylinder(0.15, 4),
            "at the wall": lambda: pocket + b.Pos(3.25, 0, 3) * b.Cylinder(0.3, 4),
            "ring": lambda: pocket + b.Pos(0, 0, 1.5) * (b.Cylinder(2.5, 1) - b.Cylinder(1.7, 1)),
            "slit": lambda: pocket - b.Pos(6, 0, 3) * b.Box(10, 2, 4), "sloping": lambda: pocket - b.Pos(0, 0, 8.5) * b.Rot(0, 15, 0) * b.Box(40, 40, 8),
            "countersink": lambda: sunk, "post in the countersink": lambda: sunk + b.Pos(2.6, 0, 3.5) * b.Cylinder(0.4, 3),
            "bar over the countersink": lambda: sunk + b.Pos(0, 0, 4.7) * b.Box(12, 0.6, 0.6)}[name]()


@pytest.mark.parametrize("turn", TURNS)
@pytest.mark.parametrize("name, free", [("clear", None), ("post", 2.0), ("bar", 2.0), ("thin", 2.4), ("at the wall", 2.95), ("slit", None),
                                        ("sloping", None), ("countersink", None), ("post in the countersink", 2.2)])
def test_what_stands_in_a_wider_step_is_measured_from_the_axis(b, name, free, turn):
    found = [h for h in holes.read_holes(b.Rot(*turn) * plate(b, name)) if h["what"] == "hole"]
    hole = max(found, key=lambda h: len(h["steps"]))
    clear = [p["clear"] for p in hole["steps"] if p.get("clear") is not None]
    assert hole["rod"] is None and len(clear) == (free is not None)
    assert not clear or abs(clear[0] - free) < 0.06
    assert ("something standing in its" in holes.hole_lines([hole])[0]) is (free is not None)
    assert [s["clear"] for s in holes.record([hole])[0]["steps"] if "clear" in s] == clear


def asked(b, name, size="M3", turn=(0, 0, 0)):
    told = hardware.in_part(size, holes.read_holes(b.Rot(*turn) * plate(b, name)))["holes"]
    return told[0]["verdict"], " | ".join(told[0]["says"])


@pytest.mark.parametrize("turn", TURNS)
@pytest.mark.parametrize("name, words", [
    ("post", "its 6.50 pocket takes no head: something stands in it 2.0"), ("bar", "its 6.50 pocket takes no head: something stands in it 2.0"),
    ("thin", "its 6.50 pocket takes no head: something stands in it 2."), ("clear", "its 6.50 pocket takes a socket head"),
    ("at the wall", "its 6.50 pocket takes a socket head"), ("slit", "its 6.50 pocket takes a socket head"),
    ("countersink", "takes a countersunk head"), ("post in the countersink", "countersink takes no head: something stands in it 2.")])
def test_a_head_goes_in_where_there_is_room_for_it(b, name, words, turn):
    verdict, said = asked(b, name, turn=turn)
    assert verdict == "passes" and words in said


def test_a_bar_over_a_countersink_stops_the_screw(b):
    verdict, said = asked(b, "bar over the countersink")
    assert verdict != "passes" and "something stands in the hole" in said


@pytest.mark.parametrize("name", ["post", "post in the countersink"])
def test_a_length_isn_t_followed_from_a_pocket_no_head_sits_in(b, name):
    assert "pocket, it" not in asked(b, name, "M3x12")[1] and "countersunk head, it" not in asked(b, name, "M3x12")[1]


@pytest.mark.parametrize("name, holds", [("clear", True), ("post", False), ("at the wall", True)])
def test_a_screw_through_two_parts_needs_its_head_s_pocket(b, name, holds):
    base = b.Pos(0, 0, -10) * (b.Box(20, 20, 10) - b.Cylinder(1.25, 10))
    place, = screws.screws(plate(b, name), base, "M3x12")["places"]
    assert place["holds"] is holds and ("no head goes in" in " ".join(place["says"])) is not holds


def test_a_bore_that_narrows_by_itself_has_nothing_standing_in_it(b):
    waist = b.Box(20, 20, 10) - b.Pos(0, 0, 3) * b.Cylinder(1.7, 4) - b.Pos(0, 0, -3) * b.Cylinder(1.7, 4) \
        - b.Pos(0, 0, 0.5) * b.Cone(1.2, 1.7, 1) - b.Pos(0, 0, -0.5) * b.Cone(1.7, 1.2, 1)
    hole, = [h for h in holes.read_holes(waist) if h["what"] == "hole"]
    assert abs(hole["rod"] - 2.4) < 1e-3 and "standing" not in holes.hole_lines([hole])[0]
    told, = hardware.in_part("M3", [hole])["holes"]
    assert told["verdict"] != "passes" and told["says"][0].startswith("the hole narrows to 2.40 inside")
    filled, = [h for h in holes.read_holes(waist + b.Pos(1, 0, 3) * b.Box(1, 4, 1)) if h["what"] == "hole"]
    assert filled["rod"] < 2.3 and "something standing in it" in holes.hole_lines([filled])[0]


@pytest.mark.parametrize("command", ["render", "export"])
def test_an_empty_part_is_refused_in_a_sentence(tmp_path, capsys, command):
    source = tmp_path / "empty.py"
    source.write_text("from build123d import *\npart = Box(5, 5, 5) - Box(9, 9, 9)\n", encoding="utf-8")
    out = tmp_path / "out"
    with pytest.raises(SystemExit) as stop:
        cli.main([command, str(source), "-o", str(out if command == "render" else out / "x.stl")])
    said = capsys.readouterr()
    assert stop.value.code == 1 and "the part it gives is empty" in said.err and "BRep" not in said.err and "Rendered" not in said.out
    assert not list(out.glob("*.png")) and not list(out.glob("*.stl"))


def available(name):
    return pytest.mark.skipif(name not in list_engines() or not get_engine(name).available(), reason=f"{name} is not available")


@pytest.mark.parametrize("command", ["render", "export"])
@pytest.mark.parametrize("name, text, flags", [
    pytest.param("empty.scad", "difference() { cube(5); translate([-1, -1, -1]) cube(9); }\n", (), marks=available("openscad")),
    pytest.param("empty.scad", "module part() cube(5);\n", (), marks=available("openscad")),
    pytest.param("empty.py", "from voxelcad import Cube\nmodel = Cube(size=5, voxel_size=0.5) - Cube(size=9, voxel_size=0.5)\n",
                 ("--engine", "voxelcad"), marks=available("voxelcad"))])
def test_another_engine_s_empty_part_is_refused_too(tmp_path, capsys, command, name, text, flags):
    source = tmp_path / name
    source.write_text(text, encoding="utf-8")
    with pytest.raises(SystemExit) as stop:
        cli.main([command, str(source), *flags, "-o", str(tmp_path / "out" if command == "render" else tmp_path / "x.stl")])
    said = capsys.readouterr()
    assert stop.value.code == 1 and "empty" in said.err and "Rendered" not in said.out and "Exported" not in said.out
    assert not (tmp_path / "x.stl").exists()


@available("openscad")
@pytest.mark.parametrize("text", ["cube(5);", "square(5);", "cube([200, 0.2, 0.2]);", "color([1, 1, 0.9]) sphere(3);"])
def test_what_openscad_draws_is_seen(tmp_path, capsys, text):
    source = tmp_path / "part.scad"
    source.write_text(text, encoding="utf-8")
    cli.main(["render", str(source), "-o", str(tmp_path / "out")])
    assert "Rendered 4 view(s)" in capsys.readouterr().out


@pytest.mark.parametrize("turn", [(0, 0, 0), (0, 0, 7), (20, 35, 50)])
@pytest.mark.parametrize("wide, at, thick", [(15.55, 6.33, 0.59), (15.55, 5.2, 0.3), (10, 4.1, 0.3), (19, 8, 0.3)])
def test_a_thin_rib_in_a_large_pocket_is_seen(b, wide, at, thick, turn):
    """A rib of 0.59 stood between two of the places a ring was asked at; found by Bez."""
    pocket = b.Box(30, 30, 12) - b.Cylinder(2.2, 12) - b.Pos(0, 0, 2) * b.Cylinder(wide / 2, 8)
    part = b.Rot(*turn) * (pocket + b.Rot(0, 0, 2.6) * b.Pos((at + wide / 2 + 0.5) / 2, 0, 2) * b.Box(wide / 2 + 0.5 - at, thick, 8))
    hole = next(h for h in holes.read_holes(part) if h["what"] == "hole")
    clear, = [p["clear"] for p in hole["steps"] if p.get("clear") is not None]
    assert abs(clear - at) < 0.1


@pytest.mark.parametrize("turn", TURNS)
@pytest.mark.parametrize("r, at, thick", [(1.7, 1.16, 0.3), (4.25, 1.98, 0.3), (6, 2.75, 0.4), (10, 5.67, 0.4)])
def test_a_thin_pin_in_the_bore_is_seen(b, r, at, thick, turn):
    bored = b.Box(30, 30, 12) - b.Pos(0, 0, 2) * b.Cylinder(r, 12)
    hole = next(h for h in holes.read_holes(b.Rot(*turn) * (bored + b.Rot(0, 0, 9) * b.Pos(at, 0, 1) * b.Cylinder(thick / 2, 10))) if h["what"] == "hole")
    assert abs(hole["rod"] - (r + at - thick / 2)) < 0.08 * r
