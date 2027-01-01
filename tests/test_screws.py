"""maceff_agentcad fit --screw: a screw through two parts, on shapes whose answer is known from how they are made."""

import json
import math

import pytest

from maceff_agentcad.cli import main
from maceff_agentcad.screws import HELD_TWICE, screws, told

b = pytest.importorskip("build123d")
CORNERS = [(-10, -10), (10, -10), (-10, 10), (10, 10)]
TURNS = [(0, 0, 0), (31, 20, 7), (180, 0, 0)]


def bore(wide, z0, z1, x=0.0, y=0.0):
    return b.Pos(x, y, (z0 + z1) / 2) * b.Cylinder(wide / 2, z1 - z0)


def six(flats, z0, z1, x=0.0, y=0.0):
    return b.Pos(x, y, z0) * b.extrude(b.RegularPolygon(flats / 2, 6, major_radius=False), z1 - z0)


def cut(shape, *tools):
    for tool in tools:
        shape = shape - tool
    return shape


def lid(*tools):
    return cut(b.Pos(0, 0, 2) * b.Box(40, 40, 4), *tools)


def base(*tools):
    return cut(b.Pos(0, 0, -5) * b.Box(40, 40, 10), *tools)


def holes(wide, z0, z1, places=CORNERS):
    return [bore(wide, z0, z1, x, y) for x, y in places]


def asked(a, c, name="M3", turn=(0, 0, 0), **kw):
    return screws(b.Rot(*turn) * a, b.Rot(*turn) * c, name, **kw)


@pytest.mark.parametrize("turn", TURNS)
@pytest.mark.parametrize("name, top, bottom, words", [
    ("M3", [], [bore(2.5, -8, 0)], "length, with its head on the face of part A: 4.00 clamped, to where its thread begins in part B, 12.00 to the end of that hole; of the usual lengths 10 or 12"),
    ("M3x8", [], [bore(2.5, -8, 0)], "8 long, with its head on the face of part A, it reaches 4.00 into the hole for its thread"),
    ("M3x16", [], [bore(2.5, -8, 0)], "16 long, with its head on the face of part A, it is 4.00 too long: it meets material before its head sits"),
    ("M3x3", [], [bore(2.5, -8, 0)], "3 long, with its head on the face of part A, it is 1.00 too short to reach part B's thread"),
    ("M3", [], [bore(4, -7, 0)], "length, with its head on the face of part A: 4.00 clamped, to where its insert begins in part B, 11.00 to the end of that hole; of the usual lengths 8 or 10"),
    ("M3", [], [bore(3.4, -10, 0)], "length, with its head on the face of part A: 16.40 to go through a nut on the face of part B (14.00 clamped, the nut 2.4); of the usual lengths 20 or 25"),
    ("M3", [bore(6.2, 1, 4)], [bore(3.4, -10, 0), six(5.7, -10, -7.5)],
     "length, with its head in the 6.20 pocket of part A: 10.90 to go through a nut in the pocket of part B (8.50 clamped, the nut 2.4); of the usual lengths 12 or 16"),
    ("M3x12", [bore(6.2, 1, 4)], [bore(3.4, -10, 0), six(5.7, -10, -7.5)], "12 long, with its head in the 6.20 pocket of part A, it goes through the nut, 1.10 past it"),
    ("M3x10", [bore(6.2, 1, 4)], [bore(3.4, -10, 0), six(5.7, -10, -7.5)], "10 long, with its head in the 6.20 pocket of part A, it is 0.90 too short for the nut"),
    ("M3", [six(5.7, 1.4, 4)], [bore(3.4, -10, 0), bore(6.2, -10, -6.5)],
     "length, with its head in the 6.20 pocket of part B: 10.30 to go through a nut in the pocket of part A (7.90 clamped, the nut 2.4); of the usual lengths 12 or 16"),
    ("M3", [b.Pos(0, 0, 4 - 0.83) * b.Cone(1.7, 3.36, 1.66)], [bore(2.5, -8, 0)],
     "length, with a countersunk head in part A: 4.00 clamped, to where its thread begins in part B, 12.00 to the end of that hole; of the usual lengths 10 or 12"),
    ("M3", [], [bore(2.5, -8, 0), b.Pos(0, 0, -8.5) * b.Cone(0.01, 1.25, 1)],
     "length, with its head on the face of part A: 4.00 clamped, to where its thread begins in part B, 12.00 to the end of that hole; of the usual lengths 10 or 12")])
def test_what_holds_the_screw_and_how_long_it_must_be(turn, name, top, bottom, words):
    found = asked(lid(bore(3.4, 0, 4), *top), base(*bottom), name, turn)
    assert [p["verdict"] for p in found["places"]] == ["through"] and found["elsewhere"] == 0
    assert found["places"][0]["says"][-1] == words


@pytest.mark.parametrize("turn", TURNS[:2])
@pytest.mark.parametrize("below, allowed", [(3.4, 0.4), (2.5, 0.2), (4.0, 0.2), (3.2, 0.3)])
def test_how_far_out_of_line_a_screw_still_goes(turn, below, allowed):
    for off, goes in ((allowed - 0.02, True), (allowed, True), (allowed + 0.02, False)):
        found = asked(lid(bore(3.4, 0, 4)), base(bore(below, -8, 0, off * 0.6, off * 0.8)), turn=turn)["places"][0]
        assert found["verdict"] == ("through" if goes else "off") and found["out_of_line_mm"] == pytest.approx(off, abs=2e-3)
    assert f"they leave it {allowed:.2f}" in " ".join(found["says"])


@pytest.mark.parametrize("turn", TURNS[:2])
def test_the_plain_hole_of_a_larger_screw_is_no_insert_s_unless_it_is_blind(turn):
    """3.4 over 4.5 for an M3, a mistake of sizes; found by Bez."""
    through = asked(lid(bore(3.4, 0, 4)), base(bore(4.5, -10, 0, 0.9)), turn=turn)["places"][0]
    assert through["verdict"] == "through" and through["out_of_line_mm"] == pytest.approx(0.9, abs=2e-3)      # 0.2 and 0.75 of play
    assert any("passes with 1.50 of play, more than in a loose hole (3.6); 0.10 wider than an insert 5 wide wants (4.4)" in w for w in through["says"])
    assert "16.40 to go through a nut on the face of part B" in through["says"][-1]
    blind = asked(lid(bore(3.4, 0, 4)), base(bore(4.5, -8, 0)), turn=turn)["places"][0]["says"]
    assert "where its insert begins in part B" in blind[-1]
    fits = asked(lid(bore(3.4, 0, 4)), base(bore(4.4, -10, 0)), turn=turn)["places"][0]["says"]
    assert "where its insert begins in part B" in fits[-1]


def test_holes_that_print_small_leave_less():
    pair = lid(bore(3.4, 0, 4)), base(bore(3.4, -10, 0, 0.3))
    assert asked(*pair)["places"][0]["verdict"] == "through"
    found = asked(*pair, hole_mm=-0.15)["places"][0]
    assert found["verdict"] == "off" and "they leave it 0.25" in " ".join(found["says"])


@pytest.mark.parametrize("turn", TURNS[:2])
@pytest.mark.parametrize("places, as_placed, least, goes", [
    ([(-10, -10), (10.75, -10), (-10, 10), (10, 10)], 0.75, 0.375, True), ([(-10, -10), (11, -10), (-10, 10), (10, 10)], 1.0, 0.5, False),
    ([(-10.25, -10), (10.25, -10), (-10.25, 10), (10.25, 10)], 0.25, 0.25, True), ([(-9.5, -10), (10.5, -10), (-9.5, 10), (10.5, 10)], 0.5, 0.0, True)])
def test_a_pattern_goes_in_together_or_it_does_not(turn, places, as_placed, least, goes):
    """Of four corners two share their shift along x whatever the turn, so half of what one of them is off is the least left."""
    found = asked(lid(*holes(3.4, 0, 4)), base(*holes(3.4, -10, 0, places)), turn=turn)["together"]
    assert len(found) == 1 and found[0]["places"] == 4 and found[0]["goes"] is goes
    assert found[0]["worst_mm"] == pytest.approx(as_placed, abs=2e-3) and found[0]["least_worst_mm"] == pytest.approx(least, abs=4e-3)


def test_a_turned_pattern_is_turned_back():
    found = asked(lid(*holes(3.4, 0, 4)), b.Pos(0.2, -0.1, 0) * b.Rot(0, 0, 1.5) * base(*holes(3.4, -10, 0)))
    together = found["together"][0]
    assert together["goes"] and not together["as_placed"] and together["turn_deg"] == pytest.approx(1.5, abs=0.02) and together["least_worst_mm"] < 0.01
    assert together["shift_mm"] == pytest.approx(math.hypot(0.2, 0.1), abs=0.02)
    assert any("with part B shifted 0.22 and turned 1.50 degrees" in line for line in told(found))


@pytest.mark.parametrize("turn", TURNS[:2])
def test_a_hole_without_a_partner_is_told_with_the_nearest_one(turn):
    found = asked(lid(*holes(3.4, 0, 4)), base(*holes(3.4, -10, 0, [(-10, -10), (14, -10), (-10, 10)])), turn=turn)
    alone = [p["says"][0] for p in found["places"] if p["verdict"] == "no hole"]
    assert len(alone) == 3 and sum("is 4.00 away" in w for w in alone) == 2 and sum("is 20.00 away" in w or "is 20.40 away" in w for w in alone) == 1
    other = asked(lid(bore(3.4, 0, 4)), base(bore(8, -10, 0, 12)), turn=turn)
    assert [p["says"][0].split(": ")[-1] for p in other["places"]] == ["ends on part B, which has no hole there"]


def test_threads_in_both_parts_and_a_hole_that_binds_are_told():
    assert asked(lid(bore(2.5, 0, 4)), base(bore(2.5, -8, 0)))["places"][0]["says"][-1] == HELD_TWICE
    found = asked(lid(bore(3.05, 0, 4)), base(bore(2.5, -8, 0)))["places"][0]
    assert found["verdict"] == "stuck" and not any(w.startswith("length") for w in found["says"])


def test_room_between_the_parts_counts_and_far_holes_are_no_pair():
    apart = asked(b.Pos(0, 0, 2) * lid(bore(3.4, 0, 4)), base(bore(2.5, -8, 0)))["places"][0]["says"]
    assert "2.00 of room between the parts" in apart and ": 6.00 clamped, to where its thread begins" in apart[-1]
    far = asked(b.Pos(0, 0, 12) * lid(bore(3.4, 0, 4)), base(bore(2.5, -8, 0)))
    assert far["places"] == [] and far["elsewhere"] == 2 and "no hole for M3" in told(far)[0]


def test_a_fork_and_its_tongue_are_one_screw_s():
    fork = b.Box(20, 20, 20) - b.Pos(3, 0, 0) * b.Box(20, 30, 6) - b.Cylinder(1.7, 30)
    found = asked(fork, b.Pos(3, 0, 0) * b.Box(18, 10, 5.8) - b.Cylinder(1.7, 30))
    assert len(found["places"]) == 1 and found["places"][0]["parts"] in (["A", "B", "A"],) and "22.40 to go through a nut" in found["places"][0]["says"][-1]


def test_a_slot_gives_way_along_its_length_and_not_across():
    slot = b.extrude(b.Pos(0, 0, 2) * b.SlotOverall(9.4, 3.4), 2, both=True)
    for at, verdict in (((2.5, 0), "through"), ((-3.1, 0.1), "through"), ((3.3, 0), "off"), ((1, 0.3), "off")):
        assert asked(lid(slot), base(bore(2.5, -8, 0, *at)))["places"][0]["verdict"] == verdict, at


def test_a_peg_in_a_hole_is_no_screw_s():
    found = asked(lid(bore(3.4, 0, 4)), base() + bore(3, 0, 4))
    assert found["places"] == [] and found["elsewhere"] == 0


def test_the_command(capsys, tmp_path):
    b.export_step(lid(*holes(3.4, 0, 4)), str(tmp_path / "a.step"))
    b.export_step(base(*holes(2.5, -8, 0)), str(tmp_path / "b.step"))
    b.export_stl(base(*holes(2.5, -8, 0)), str(tmp_path / "b.stl"))

    def run(*argv):
        try:
            code = main(["fit", str(tmp_path / "a.step"), *map(str, argv)])
        except SystemExit as e:
            code = e.code
        said = capsys.readouterr()
        return code or 0, said.out, said.err
    code, out, err = run(tmp_path / "b.step", "--screw", "M3", "-o", tmp_path / "out")
    assert code == 0 and "4 x M3 along z at" in out and "4.00 clamped" in out
    assert len(json.loads((tmp_path / "out" / "fit.json").read_text(encoding="utf-8"))["screws"]["places"]) == 4
    for argv, words in (((tmp_path / "b.stl", "--screw", "M3"), "--screw M3: part B is a mesh"), ((tmp_path / "b.step", "--screw", "M7"), "--screw: no hardware size")):
        code, out, err = run(*argv)
        assert code == 2 and words in err
