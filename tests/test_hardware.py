"""maceff_agentcad hardware: the holes and pockets for a screw, its nut and an insert, held against another table."""

import csv
import json
import math
from pathlib import Path

import pytest

from maceff_agentcad import hardware
from maceff_agentcad.cli import main

LIBRARY = Path(__file__).parent / "data" / "records_library"


def _run(capsys, *argv):
    try:
        code = main(["hardware", *map(str, argv)])
    except SystemExit as e:                     # how it ends where the exit status isn't 0
        code = e.code
    out = capsys.readouterr()
    return code or 0, out.out, out.err


def _rows(size, **kw):
    return {r["what"]: r for r in hardware.sizes(size, **kw)["rows"]}


@pytest.mark.parametrize("name, size", [("M3", "M3"), ("m3", "M3"), ("3", "M3"), ("M3x0.5", "M3"), ("M3x12", "M3"),
                                        ("M2,5", "M2.5"), (" 2.5 ", "M2.5"), ("3.0", "M3")])
def test_a_size_is_found_as_people_write_it(name, size):
    assert hardware.find(name) == size


@pytest.mark.parametrize("name", ["M7", "", "M", "M30", "1/4-20", "x"])
def test_an_unknown_size_names_the_ones_there_are(name):
    with pytest.raises(ValueError, match="M2, M2.5, M3, M4, M5, M6, M8"):
        hardware.find(name)


def table_rows(path):
    with open(path, encoding="utf-8") as f:
        return [{k.strip(): v for k, v in r.items() if k} for r in csv.DictReader(f)]


def test_the_table_agrees_with_another_one():
    """bd_warehouse keeps the same standards in its own tables, entered by other people."""
    data = Path(pytest.importorskip("bd_warehouse").__file__).parent / "data"

    def table(name):
        with open(data / f"{name}.csv", encoding="utf-8") as f:
            return {r["Size"].strip(): {k.strip(): v for k, v in r.items() if k} for r in csv.DictReader(f)}
    holes, washers = table("clearance_hole_sizes"), table("plain_washer_parameters")
    socket, button, nuts = table("socket_head_cap_parameters"), table("button_head_parameters"), table("hex_nut_parameters")
    inserts = [r for r in table_rows(data / "heatset_nut_parameters.csv") if r.get("CNCKitchen:dc")]
    for size, t in hardware.TABLE.items():
        fine = f"{size}-{t['pitch']:g}"
        assert t["clearance"] == tuple(float(holes[size][k]) for k in ("Close", "Normal", "Loose")), size
        assert t["socket"] == tuple(float(socket[fine][f"iso4762:{k}"]) for k in ("dk", "k")), size
        assert t["nut"] == tuple(float(nuts[fine][f"iso4032:{k}"]) for k in ("s", "m")), size
        assert t["washer"] == tuple(float(washers[size][f"iso7089:{k}"]) for k in ("d2", "h")), size
        theirs = {(float(r["CNCKitchen:s"]), float(r["CNCKitchen:dc"])) for r in inserts if r["Size"].startswith(fine + "-")}
        assert {(outside, hole) for outside, hole, _, _ in t["insert"]} == theirs, size
        if t["button"]:
            assert t["button"] == tuple(float(button[fine][f"iso7380_1:{k}"]) for k in ("dk", "k")), size


def test_what_goes_in_fits_and_its_pocket_follows_the_screw():
    for size, t in hardware.TABLE.items():
        close, normal, loose = t["clearance"]
        assert t["d"] < close < normal < loose and t["thread"] == pytest.approx(t["d"] - t["pitch"])
        rows = _rows(size)
        assert rows["socket head pocket"]["mm"] == pytest.approx(t["socket"][0] + normal - t["d"])
        assert rows["nut pocket, across the flats"]["mm"] > t["nut"][0]
        for outside, hole, _, _ in t["insert"]:
            assert t["d"] < rows[f"hole for an insert {outside:g} wide"]["mm"] == hole < outside
        if t["countersunk"]:                         # a 90 degree cone from the sharp edge to the shank is that deep
            across, high = t["countersunk"]
            assert high == pytest.approx((across - t["d"]) / 2, abs=0.011), size
            cone = rows["countersink, 90 degrees"]             # as drawn it ends at the hole, not at the shank
            assert cone["mm"] - 2 * cone["deep_mm"] == pytest.approx(normal), size
        assert ("button head pocket" in rows) == (t["button"] is not None)


def test_what_to_draw_is_the_size_wanted_less_the_printers_miss():
    small = {"printer": "MK4", "material": "PLA", "hole_mm": -0.15, "disagree": []}
    rows = _rows("M3", printed=small)
    assert rows["clearance hole, normal"]["draw_mm"] == 3.55
    assert all(r["draw_mm"] == pytest.approx(r["mm"] + 0.15) for r in rows.values())
    said = "\n".join(hardware.told(hardware.sizes("M3", {**small, "disagree": ["hole"]})))
    assert "-> draw 3.55" in said and "holes come out 0.15 mm small" in said and "the holes measured disagree" in said


def test_the_command(capsys, tmp_path):
    code, out, err = _run(capsys, "m3")
    assert code == 0 and "3.40" in out and "draw" not in out.splitlines()[2] and "--printed LIBRARY" in out
    code, out, err = _run(capsys, "M3", "--printed", LIBRARY, "--json")
    found = json.loads(out)
    assert code == 0 and found["size"] == "M3" and found["printed"]["material"] == "PLA"
    assert _run(capsys, "M7")[0] == 2
    code, out, err = _run(capsys, "M3", "--printer", "MK4")
    assert code == 0 and "--printer ignored" in err
    (tmp_path / "job.toml").write_text('[job]\ndate = "2026-01-31"\n[[item]]\npart = "clip"\n', encoding="utf-8")
    code, out, err = _run(capsys, "M3", "--printed", tmp_path)
    assert code == 2 and "examples/size_coupon" in err


# --- what a screw does in the holes of a part -----------------------------------------------------------------------------

SMALL = {"printer": "MK4", "material": "PLA", "hole_mm": -0.15, "disagree": []}


@pytest.fixture
def b():
    return pytest.importorskip("build123d")


def _judged(b, *tools, size="M3", printed=None, box=(40, 40, 10)):
    from maceff_agentcad.holes import read_holes
    part = b.Box(*box)
    for tool in tools:
        part = part - tool
    return hardware.in_part(size, read_holes(part), printed)


@pytest.mark.parametrize("wide, verdict", [(2.3, "narrow"), (2.5, "thread"), (2.6, "thread"), (2.8, "between"), (3.0, "between"),
                                           (3.1, "binds"), (3.2, "passes"), (3.4, "passes"), (3.6, "passes"), (3.8, "wide")])
def test_what_a_screw_does_in_a_hole_goes_by_its_width(b, wide, verdict):
    found = _judged(b, b.Cylinder(wide / 2, 10))
    assert [(h["verdict"], h["drawn_mm"]) for h in found["holes"]] == [(verdict, wide)] and not found["others"]


def test_a_hole_that_passes_as_drawn_can_bind_once_printed(b):
    hole = b.Cylinder(1.6, 10)
    assert _judged(b, hole)["holes"][0]["verdict"] == "passes"
    found = _judged(b, hole, printed=SMALL)
    assert found["holes"][0]["verdict"] == "binds" and found["holes"][0]["across_mm"] == 3.05
    said = "\n".join(hardware.told_in_part(found))
    assert "3.05 across once printed" in said and "3.2 is the least" in said and "MK4, PLA: its holes come out 0.15 mm small" in said


def test_holes_that_are_not_near_the_screw_are_counted(b):
    found = _judged(b, b.Cylinder(4, 10), b.Pos(12, 0, 0) * b.Cylinder(4, 10), b.Pos(-12, 0, 0) * b.Cylinder(1, 10))
    assert found["holes"] == [] and found["others"] == [2, 8, 8]
    said = hardware.told_in_part(found)
    assert said == ["no hole of this part is near M3", "not near M3: 3 other hole(s), 2, 8 across"]


@pytest.mark.parametrize("wide, deep, words", [
    (6.1, 3.0, "its 6.10 pocket takes a socket head, flush; a button head, 1.35 below the face"),
    (6.1, 2.0, "its 6.10 pocket takes a socket head, standing 1.00 out; a button head, 0.35 below the face"),
    (5.8, 3.5, "its 5.80 pocket takes a socket head, 0.50 below the face, tight: 6.08 lets it follow the screw; "
               "a button head, 1.85 below the face, tight: 6.10 lets it follow the screw"),
    (5.5, 3.0, "its 5.50 pocket takes no head: the smallest is 5.68 across")])
@pytest.mark.parametrize("side", [1, -1])
def test_a_pocket_says_which_heads_go_in_and_how_they_sit(b, side, wide, deep, words):
    found = _judged(b, b.Cylinder(1.7, 10), b.Pos(0, 0, side * (5 - deep / 2)) * b.Cylinder(wide / 2, deep))
    assert words in found["holes"][0]["says"]


def test_a_countersink_is_told_from_a_broken_edge_and_by_its_angle(b):
    def cone(wide, deep):
        return _judged(b, b.Cylinder(1.7, 10), b.Pos(0, 0, 5 - deep / 2) * b.Cone(1.7, wide / 2, deep))["holes"][0]["says"]
    drawn = _rows("M3")["countersink, 90 degrees"]
    assert cone(drawn["mm"], drawn["deep_mm"])[1:] == ["its 6.72 countersink takes a countersunk head, flush"]
    assert cone(6.0, 1.3)[1:] == ["its 6.00 countersink takes a countersunk head, standing 0.36 out"]
    assert "is 118 degrees" in cone(6.72, 0.9975)[1]
    assert len(cone(4.4, 0.5)) == 1
    edge = _judged(b, b.Cylinder(1.7, 10), b.Pos(0, 0, 3) * b.Cylinder(3.1, 4), b.Pos(0, 0, 4.75) * b.Cone(3.1, 3.6, 0.5))["holes"][0]
    assert len(edge["says"]) == 2 and "pocket" in edge["says"][1]           # the pocket's own edge, broken


def test_a_hole_between_two_classes_is_the_smaller_one(b):
    assert _judged(b, b.Cylinder(1.65, 10))["holes"][0]["says"][0] == "passes, as in a close hole (3.2)"


def test_an_insert_wants_its_width_and_its_depth(b):
    def says(wide, deep):
        return _judged(b, b.Pos(0, 0, 5 - deep / 2) * b.Cylinder(wide / 2, deep))["holes"][0]["says"]
    assert says(4.0, 7)[1:] == ["takes an insert 4.6 wide, 3, 4 or 5.7 long"]
    assert says(4.0, 5)[1:] == ["takes an insert 4.6 wide, 3 or 4 long"]
    assert says(3.9, 5)[1:] == ["takes an insert 4.6 wide, 3 or 4 long"]
    assert "only 3 deep" in says(4.0, 3)[1]
    assert says(4.4, 5)[1:] == ["takes an insert 5 wide, 4 long"]
    over_a_screw_hole = _judged(b, b.Cylinder(1.7, 10), b.Pos(0, 0, 3) * b.Cylinder(2, 4))["holes"][0]["says"]
    assert over_a_screw_hole[1:] == ["its 4.00 pocket takes an insert 4.6 wide, 3 or 4 long"]


def test_a_hole_drawn_wider_for_an_insert_names_the_insert(b):
    def says(wide, **kw):
        return _judged(b, b.Pos(0, 0, 1.5) * b.Cylinder(wide / 2, 7), **kw)["holes"][0]["says"]
    assert says(4.2)[1:] == ["0.20 wider than an insert 4.6 wide wants (4)"]
    assert says(4.15, printed=SMALL)[1:] == ["takes an insert 4.6 wide, 3, 4 or 5.7 long"]
    assert len(says(3.6)) == 1
    over = _judged(b, b.Cylinder(1.7, 10), b.Pos(0, 0, 3) * b.Cylinder(2.1, 4))["holes"][0]["says"]
    assert over[1:] == ["its 4.20 pocket is 0.20 wider than an insert 4.6 wide wants (4)"]


@pytest.mark.parametrize("change, wide, told", [(-0.15, 4.0, "0.15 narrower as printed than an insert 4.6 wide wants (4)"), (-0.3, 4.0, "0.30 narrower as printed"),
                                                (-0.15, 4.4, "0.15 narrower as printed than an insert 5 wide wants (4.4)"), (0.0, 3.85, None), (-0.05, 4.0, "takes an insert"),
                                                (-0.15, 3.4, None), (-0.15, 3.7, None)])
def test_an_insert_s_hole_that_prints_small_is_told_as_one(b, change, wide, told):
    """4.0 printed 3.85 was told as an M3's plain hole with 0.85 of play."""
    from maceff_agentcad.holes import read_holes
    shape = b.Pos(0, 0, 5) * b.Box(60, 60, 10) - _bore(b, wide, 3, 10)
    says = hardware.in_part("M3", read_holes(shape), {**SMALL, "hole_mm": change})["holes"][0]["says"]
    assert any(told in w for w in says[1:]) if told else not any("insert" in w for w in says[1:])
    suits = [f for h in hardware.every_size(read_holes(shape), {**SMALL, "hole_mm": change})["holes"] for f in h["fits"] if f["size"] == "M3"]
    assert bool(suits) is (wide < 3.8 or told is not None and wide < 4.4)            # an M4 passes the last, which then isn't told as an insert's


def test_a_pocket_over_a_thread_hole_says_its_heads_too(b):
    found = _judged(b, b.Cylinder(1.25, 10), b.Pos(0, 0, 3.5) * b.Cylinder(3, 3))["holes"][0]
    assert found["verdict"] == "thread"
    assert found["says"][1:] == ["its 6.00 pocket takes a socket head, flush; a button head, 1.35 below the face"]


@pytest.mark.parametrize("bore, words", [
    (5.2, "its 5.20 countersink lies under a 5.20 bore: only a head narrower than that gets in, and a countersunk one is up to 6.72 across"),
    (6.8, "its 5.20 countersink takes a countersunk head, 2.24 below the face")])
def test_a_countersink_under_a_bore_takes_what_the_bore_lets_through(b, bore, words):
    says = _judged(b, b.Cylinder(1.7, 10), b.Pos(0, 0, 1.55) * b.Cone(1.7, 2.6, 0.9), b.Pos(0, 0, 3.5) * b.Cylinder(bore / 2, 3))["holes"][0]["says"]
    assert words in says


def test_a_ring_inside_a_hole_is_no_pocket(b):
    assert len(_judged(b, b.Cylinder(1.7, 10), b.Cylinder(3.1, 3))["holes"][0]["says"]) == 1


def test_a_slot_passes_by_its_width(b):
    found = _judged(b, b.extrude(b.SlotOverall(12, 3.4), 10, both=True))
    assert [h["verdict"] for h in found["holes"]] == ["passes"]


@pytest.mark.parametrize("flats, deep, words", [
    (5.7, 2.4, "5.70 across the flats, takes the nut with 0.20 of play, flush"),
    (5.7, 2.9, "5.70 across the flats, takes the nut with 0.20 of play, 0.50 below the face"),
    (5.6, 2.0, "5.60 across the flats, takes the nut with 0.10 of play, standing 0.40 out"),
    (5.4, 2.4, "5.40 across the flats, is too narrow for the nut (5.5)"),
    (6.4, 2.4, "6.40 across the flats, lets the nut (5.5) turn, flush")])
@pytest.mark.parametrize("side, turned", [(1, 0), (-1, 17)])
def test_a_nuts_pocket_is_read_by_its_six_sides(b, side, turned, flats, deep, words):
    pocket = b.extrude(b.RegularPolygon(flats / 2, 6, major_radius=False, rotation=turned), deep / 2, both=True)
    found = _judged(b, b.Cylinder(1.7, 10), b.Pos(0, 0, side * (5 - deep / 2)) * pocket)["holes"][0]
    assert found["says"] == ["passes, as in a normal hole (3.4)", f"its six-sided pocket, {words}"]


def test_a_nuts_pocket_shrinks_in_the_print_and_lies_any_way(b):
    def part(turn):
        from maceff_agentcad.holes import read_holes
        pocket = b.extrude(b.RegularPolygon(2.8, 6, major_radius=False), 2.4)
        shape = b.Box(20, 20, 10) - b.Cylinder(1.8, 10) - b.Pos(0, 0, 2.6) * pocket
        return hardware.in_part("M3", read_holes(b.Rot(*turn) * shape), SMALL)["holes"][0]["says"]
    assert part((0, 0, 0))[1] == part((90, 0, 0))[1] == part((31, 20, 7))[1]
    assert part((0, 0, 0))[1] == "its six-sided pocket, 5.45 across the flats, is too narrow for the nut (5.5)"


def _hex(b, flats, low, high):
    return b.Pos(0, 0, low) * b.extrude(b.RegularPolygon(flats / 2, 6, major_radius=False), high - low)


@pytest.mark.parametrize("side", [1, -1])
@pytest.mark.parametrize("bore, words", [
    (None, "but is reached only through 3.40, and the nut is 6.35 across its corners: the nut has to go in during the print"),
    (6.0, "but is reached only through 6.00, and the nut is 6.35 across its corners: the nut has to go in during the print"),
    (7.0, "takes the nut with 0.20 of play, 3.60 below the face")])
def test_a_nut_gets_in_only_by_a_way_that_is_wide_enough(b, side, bore, words):
    """A block from 0 to 10, a pocket from 4 to 7, and above it the screw's hole alone, or a wider bore."""
    from maceff_agentcad.holes import read_holes
    shape = b.Pos(0, 0, 5) * b.Box(20, 20, 10) - b.Pos(0, 0, 5) * b.Cylinder(1.7, 10) - _hex(b, 5.7, 4, 7)
    if bore:
        shape = shape - b.Pos(0, 0, 8.5) * b.Cylinder(bore / 2, 3)
    found = hardware.in_part("M3", read_holes(shape if side > 0 else b.Rot(180, 0, 0) * shape))["holes"]
    said = [s for h in found for s in h["says"] if "six-sided" in s]
    assert said and all(s.endswith(words) for s in said)


def test_a_wider_six_sided_step_lets_the_nut_through_and_a_blind_pocket_does_not(b):
    def says(*tools):
        return [s for h in _judged(b, b.Cylinder(1.7, 10), *tools)["holes"] for s in h["says"] if "six-sided" in s]
    assert says(_hex(b, 5.7, 0, 2.4), _hex(b, 7.0, 2.4, 5)) == ["its six-sided pocket, 5.70 across the flats, takes the nut with 0.20 of play, 2.60 below the face"]
    blind = _judged(b, b.Pos(0, 0, -2.5) * b.Cylinder(1.7, 5), _hex(b, 5.7, 0, 3))["holes"][0]["says"]
    assert "closed inside the part" in blind[1]


@pytest.mark.parametrize("flats, turned, gets_in", [(6.0, 0, True), (6.0, 60, True), (5.6, 0, True), (5.4, 0, False), (6.0, 30, False), (6.4, 30, True)])
def test_a_six_sided_lead_in_lets_the_nut_through_corner_behind_corner(b, flats, turned, gets_in):
    lead_in = b.Rot(0, 0, turned) * _hex(b, flats, 2, 5)
    says = [s for h in _judged(b, b.Cylinder(1.7, 10), _hex(b, 5.7, -1, 2), lead_in)["holes"] for s in h["says"] if "5.70 across" in s]
    assert says and all(("3.60 below the face" in s) is gets_in and ("during the print" in s) is not gets_in for s in says)


@pytest.mark.parametrize("flats, words", [(6.0, "takes the nut with 0.50 of play"), (6.1, "takes the nut, which may turn in it (6.01"),
                                          (6.36, "lets the nut (5.5) turn")])
def test_a_nut_with_blunt_corners_turns_sooner(b, flats, words):
    assert words in _judged(b, b.Cylinder(1.7, 10), _hex(b, flats, 2.6, 5))["holes"][0]["says"][1]


def test_the_corners_of_a_nut_lie_between_its_flats_and_sharp_ones():
    for size, t in hardware.TABLE.items():
        assert 1.07 * t["nut"][0] < hardware.NUT_CORNERS_MM[size] < t["nut"][0] / 0.8660, size


@pytest.mark.parametrize("side", [1, -1])
def test_a_broken_edge_at_a_nuts_pocket_belongs_to_its_depth(b, side):
    from maceff_agentcad.holes import read_holes
    shape = b.Box(20, 20, 10) - b.Cylinder(1.7, 10) - b.Pos(0, 0, 2.6) * b.extrude(b.RegularPolygon(2.85, 6, major_radius=False), 2.4)
    mouth = [e for e in shape.edges().group_by(b.Axis.Z)[-1] if e.length < 4]
    shape = b.chamfer(mouth, 0.4)
    says = hardware.in_part("M3", read_holes(shape if side > 0 else b.Rot(180, 0, 0) * shape))["holes"][0]["says"]
    assert len(mouth) == 6 and says[1] == "its six-sided pocket, 5.70 across the flats, takes the nut with 0.20 of play, flush"


def test_like_holes_with_other_pockets_are_told_apart(b):
    """Three holes of one width and length, over a pocket that fits, one too narrow, and none: each hole its own answer."""
    from maceff_agentcad.holes import read_holes

    def pocket(flats):
        return b.extrude(b.RegularPolygon(flats / 2, 6, major_radius=False), 1.2, both=True)
    shape = b.Box(70, 20, 5) - [b.Pos(x, 0, 0) * b.Cylinder(1.7, 5) for x in (-30, -15, 0, 20)]
    shape = shape - b.Pos(-30, 0, -1.3) * pocket(5.7) - b.Pos(-15, 0, -1.3) * pocket(5.7) - b.Pos(0, 0, -1.3) * pocket(5.2)
    shape = shape - b.Pos(20, 0, -1.3) * b.Box(12, 12, 2.4)
    found = hardware.in_part("M3", read_holes(shape))["holes"]
    nut = "its six-sided pocket, {:.2f} across the flats, {}"
    told = {(h["count"], *h["says"][1:]) for h in found}
    assert told == {(2, nut.format(5.7, "takes the nut with 0.20 of play, flush")),
                    (1, nut.format(5.2, "is too narrow for the nut (5.5)")), (1,)}
    assert all(f"x {x}," in next(h["line"] for h in found if h["count"] == n and len(h["says"]) == k)
               for x, n, k in ((-30, 2, 2), (-15, 2, 2), (0, 1, 2), (20, 1, 1)))


@pytest.mark.parametrize("turned", [0, 30, 11])
def test_equal_pockets_in_a_row_each_keep_their_six_sides(b, turned):
    """The sides of pockets in a row lie in line: a neighbour's are none of this one's."""
    from maceff_agentcad.holes import read_holes

    shape = b.Box(70, 40, 5)
    for x, y in ((-20, 0), (0, 0), (20, 0), (0, 12), (-10, -11.547)):
        pocket = b.extrude(b.RegularPolygon(2.85, 6, major_radius=False, rotation=turned), 1.2, both=True)
        shape = shape - b.Pos(x, y, 0) * b.Cylinder(1.7, 5) - b.Pos(x, y, -1.3) * pocket
    found = hardware.in_part("M3", read_holes(shape))["holes"]
    assert [(h["count"], h["says"][1:]) for h in found] == [
        (5, ["its six-sided pocket, 5.70 across the flats, takes the nut with 0.20 of play, flush"])]


@pytest.mark.parametrize("pitch, middle", [(6.5, 5.7), (6.0, 5.7), (12, 5.7), (6.5, 5.2), (12, None)])
def test_six_neighbours_round_a_pocket_make_no_pocket_of_their_own(b, pitch, middle):
    """The far sides of six neighbours look at the middle from one distance, 60 degrees apart, but are too short."""
    from maceff_agentcad.holes import read_holes

    shape = b.Box(50, 50, 5) - b.Cylinder(1.7, 5)
    for x, y in [(pitch * c, pitch * s) for c, s in ((1, 0), (-1, 0), (0.5, 0.8660254), (-0.5, 0.8660254), (0.5, -0.8660254), (-0.5, -0.8660254))]:
        shape = shape - b.Pos(x, y, -1.3) * b.extrude(b.RegularPolygon(2.85, 6, major_radius=False, rotation=30), 1.2, both=True)
    if middle:
        shape = shape - b.Pos(0, 0, -1.3) * b.extrude(b.RegularPolygon(middle / 2, 6, major_radius=False, rotation=30), 1.2, both=True)
    says = hardware.in_part("M3", read_holes(shape))["holes"][0]["says"]
    fits = {5.7: ["takes the nut with 0.20 of play, flush"], 5.2: ["is too narrow for the nut (5.5)"], None: []}[middle]
    assert says[1:] == [f"its six-sided pocket, {middle:.2f} across the flats, {w}" for w in fits]


def test_a_pocket_with_rounded_corners_is_still_a_nuts(b):
    from maceff_agentcad.holes import read_holes

    pocket = b.extrude(b.RegularPolygon(2.85, 6, major_radius=False), 1.2, both=True)
    pocket = b.fillet(pocket.edges().filter_by(b.Axis.Z), 1.5)
    shape = b.Box(20, 20, 5) - b.Cylinder(1.7, 5) - b.Pos(0, 0, -1.3) * pocket
    assert hardware.in_part("M3", read_holes(shape))["holes"][0]["says"][1].startswith("its six-sided pocket, 5.70 across the flats, takes")


def test_other_pockets_are_no_nuts(b):
    for tool in (b.Box(5.7, 5.7, 2.4), b.extrude(b.RegularPolygon(2.85, 8, major_radius=False), 1.2, both=True)):
        says = _judged(b, b.Cylinder(1.7, 10), b.Pos(0, 0, 3.8) * tool)["holes"][0]["says"]
        assert says[1:] == ["at its +z end material stands 2.85 from its axis: a nut needs 3.18 to be turned"]
    beside = b.Pos(8, 0, 3.8) * b.extrude(b.RegularPolygon(2.85, 6, major_radius=False), 1.2, both=True)
    assert len(_judged(b, b.Cylinder(1.7, 10), beside)["holes"][0]["says"]) == 1


def _block_says(b, *tools, turn=(0, 0, 0), size="M3", printed=None):
    """What a block from 0 to 10 with these cut out says of a screw, hole by hole, and the widths it leaves aside."""
    from maceff_agentcad.holes import read_holes
    shape = b.Pos(0, 0, 5) * b.Box(20, 20, 10)
    for tool in tools:
        shape = shape - tool
    found = hardware.in_part(size, read_holes(b.Rot(*turn) * shape), printed)
    return [h["says"] for h in found["holes"]], found["others"]


def _bore(b, across, low, high):
    return b.Pos(0, 0, (low + high) / 2) * b.Cylinder(across / 2, high - low)


@pytest.mark.parametrize("turn", [(0, 0, 0), (180, 0, 0), (31, 20, 7)])
def test_pockets_behind_a_printed_bridge_are_told_with_their_hole(b, turn):
    """A hole closed by 0.3 below a head's pocket and by 0.2 above a nut's: both are its own, and neither is left over."""
    says, others = _block_says(b, _bore(b, 3.4, 2.6, 6.7), _bore(b, 6.2, 7, 10), _hex(b, 5.7, 0, 2.4), turn=turn)
    assert says == [["passes, as in a normal hole (3.4)",
                     "its 6.20 pocket, behind 0.30 of material, takes a socket head, flush; a button head, 1.35 below the face",
                     "its six-sided pocket, 5.70 across the flats, behind 0.20 of material, takes the nut with 0.20 of play, flush",
                     hardware.BRIDGED]]
    assert others == []


def test_a_wall_is_no_bridge_and_an_open_one_is_no_material(b):
    assert _block_says(b, _bore(b, 3.4, 3.4, 10), _hex(b, 5.7, 0, 2.4)) == ([["passes, as in a normal hole (3.4)"]], [])
    says, others = _block_says(b, _bore(b, 3.4, 0, 6), _bore(b, 6.2, 7, 10))
    assert len(says[0]) == 1 and others == [6.2]
    # the layer in two steps: a square as wide as the hole first
    stepped = _block_says(b, _bore(b, 3.4, 2.8, 10), _hex(b, 5.7, 0, 2.4), b.Pos(0, 0, 2.6) * b.Box(3.4, 3.4, 0.4))[0]
    assert stepped == [["passes, as in a normal hole (3.4)", "its six-sided pocket, 5.70 across the flats, takes the nut with 0.20 of play, flush"]]


def _side_slot(b, wide, high, end):
    """A slot from +x at height 4: square with its end at ``end``, or with a nut's own corner behind the hole (None)."""
    run = b.Pos(10, 0, 4 + high / 2) * b.Box(20, wide, high)
    if end is None:
        return run + _hex(b, wide, 4, 4 + high)
    return b.Pos((20 + end) / 2, 0, 4 + high / 2) * b.Box(20 - end, wide, high)


@pytest.mark.parametrize("turn", [(0, 0, 0), (20, 30, 40)])
@pytest.mark.parametrize("wide, high, end, words", [
    (5.7, 2.7, None, "takes the nut with 0.20 of play and 0.30 along the screw"),
    (5.7, 2.7, -3.3, "takes the nut with 0.20 of play and 0.30 along the screw"),
    (5.7, 2.7, -3.0, "ends too close behind the hole: the nut (5.5) doesn't get over it"),
    (5.7, 2.2, None, "is too low for the nut (2.4 thick)"),
    (5.4, 2.7, None, "is too narrow for the nut (5.5)"),
    (6.1, 2.7, None, "takes the nut, which may turn in it (6.01 across its corners at least) and 0.30 along the screw"),
    (6.5, 2.7, None, "lets the nut (5.5) turn and 0.30 along the screw")])
def test_a_slot_takes_the_nut_from_the_side(b, turn, wide, high, end, words):
    says, _ = _block_says(b, _bore(b, 3.4, 0, 10), _side_slot(b, wide, high, end), turn=turn)
    assert len(says) == 2 and all(len(s) == 2 and s[1].endswith(words) for s in says)       # the hole over it and the one under it
    if turn == (0, 0, 0):
        assert says[0][1] == f"its slot from +x, {wide:.2f} wide and {high:.2f} high, {words}"


@pytest.mark.parametrize("turn", [0, 180])
@pytest.mark.parametrize("back, words", [(0, "ends too close behind the hole"), (0.5, "ends too close behind the hole"), (1.5, "takes the nut with")])
def test_a_round_end_on_the_hole_keeps_the_nut_off_it(b, turn, back, words):
    """A slot drawn with a slot tool round the hole's own axis: the nut's corner meets the round end before the nut is over the hole."""
    slot = b.Pos((20 - back) / 2, 0, 5.35) * b.Box(20 + back, 5.7, 2.7) + b.Pos(-back, 0, 5.35) * b.Cylinder(2.85, 2.7)
    says, _ = _block_says(b, _bore(b, 3.4, 0, 10), slot, turn=(0, 0, turn))
    assert len(says) == 2 and all(words in s[1] for s in says)


def test_a_channel_holds_the_nut_and_a_closed_room_is_not_told(b):
    channel = b.Pos(0, 0, 8.75) * b.Box(20, 5.7, 2.5)
    assert _block_says(b, _bore(b, 3.4, 0, 10), channel)[0] == [
        ["passes, as in a normal hole (3.4)", "its channel from +x and -x, 5.70 wide and 2.50 high, takes the nut with 0.20 of play, 0.10 below the face"]]
    flat = _block_says(b, _bore(b, 3.4, 0, 10), b.Pos(0, 0, 9.5) * b.Box(20, 5.7, 1))[0][0]
    assert len(flat) == 1                                       # too flat to hold it
    for other in (b.Box(8, 5.7, 2.7), b.Box(20, 9, 2.7)):       # closed on all sides; a channel of the part
        assert all(len(s) == 1 for s in _block_says(b, _bore(b, 3.4, 0, 10), b.Pos(0, 0, 5) * other)[0])


def test_a_slot_is_judged_as_printed(b):
    says, _ = _block_says(b, _bore(b, 3.6, 0, 10), _side_slot(b, 5.7, 2.7, None), printed=SMALL)
    assert all("5.55 wide" in s[1] and "takes the nut with 0.05 of play" in s[1] for s in says)


@pytest.mark.parametrize("name, mm", [("M3", None), ("M3x12", 12), ("m3X0.5", None), ("M3x0.5x12", 12), ("M8x1.25", None), ("3 x 12", 12), ("M2x2", 2)])
def test_the_length_in_a_name_is_not_its_pitch(name, mm):
    assert hardware.length(name) == mm


@pytest.mark.parametrize("name", ["M3xlong", "M3x1x2x3", "M3x-4", "M3x0", "M3xnan", "M3x"])
def test_a_length_that_cannot_be_read_is_refused(name):
    with pytest.raises(ValueError, match="M3x12"):
        hardware.length(name)


def _long(b, name, *tools, over=0.0, turn=(0, 0, 0)):
    """What is said of a screw's length, hole by hole, in a block from 0 to 10 with these cut out."""
    from maceff_agentcad.holes import read_holes
    shape = b.Pos(0, 0, 5) * b.Box(20, 20, 10)
    for tool in tools:
        shape = shape - tool
    found = hardware.in_part(name, read_holes(b.Rot(*turn) * shape), over=over)
    return [[w for w in h["says"] if " long" in w and "with " in w] for h in found["holes"]]


@pytest.mark.parametrize("turn", [(0, 0, 0), (180, 0, 0), (31, 20, 7)])
@pytest.mark.parametrize("top", [10, 6.7])                 # a hole open from end to end, and one behind two printed bridges
@pytest.mark.parametrize("name, words", [
    ("M3x8", "8 long, with its head in the 6.20 pocket, it goes through the nut, 1.00 past it"),
    ("M3x7", "7 long, with its head in the 6.20 pocket, it goes through the nut, 0.00 past it"),
    ("M3x6", "6 long, with its head in the 6.20 pocket, it ends 1.00 short of the nut's far side"),
    ("M3x4", "4 long, with its head in the 6.20 pocket, it doesn't reach the nut: 3.00 short of its far side")])
def test_a_screw_is_followed_from_its_pocket_to_its_nut(b, turn, top, name, words):
    low = 0 if top == 10 else 2.6
    assert _long(b, name, _bore(b, 3.4, low, top), _bore(b, 6.2, 7, 10), _hex(b, 5.7, 0, 2.4), turn=turn) == [[words]]


def test_a_screw_on_another_part_is_shorter_by_it(b):
    nut = (_bore(b, 3.4, 0, 10), _hex(b, 5.7, 0, 2.4))
    assert _long(b, "M3x12", *nut, over=3) == [["12 long, with its head on 3 of another part, it ends 1.00 short of the nut's far side"]]
    assert _long(b, "M3x12", *nut) == [["12 long, with its head on the face, it goes through the nut, 2.00 past it"]]
    # the other part covers the pocket: the head isn't in it
    assert _long(b, "M3x12", _bore(b, 3.4, 0, 10), _bore(b, 6.2, 7, 10), over=3) == [
        ["12 long, with its head on 3 of another part, it ends 1.00 inside the hole"]]


@pytest.mark.parametrize("name, words", [("M3x6", "has 6.00 of its thread in the hole"), ("M3x12", "is 4.00 too long: it meets material before its head sits")])
@pytest.mark.parametrize("point", [False, True])
def test_a_screw_in_its_own_thread_stops_at_the_bottom(b, name, words, point):
    """A blind hole 8 deep, flat or with a drill's point, which has no room for the screw's end."""
    tools = [_bore(b, 2.5, 2, 10)] + [b.Pos(0, 0, 1.625) * b.Rot(180, 0, 0) * b.Cone(1.25, 0, 0.75)] * point
    assert _long(b, name, *tools) == [[f"{name[3:]} long, with its head on the face, it {words}"]]


def test_a_screw_below_a_wider_mouth_has_less_thread_in_the_hole(b):
    tools = (_bore(b, 2.5, 0, 10), _bore(b, 3.4, 8, 10))
    assert "6 long from +z, with its head on the face, it has 4.00 of its thread in the hole" in _long(b, "M3x6", *tools)[0]
    assert any("doesn't reach the hole for its thread: 0.50 short" in w for w in _long(b, "M3x1.5x2", _bore(b, 2.5, 0, 10), _bore(b, 3.4, 7.5, 10))[0])


def test_a_screw_through_a_nuts_slot_meets_what_lies_beyond(b):
    slot = _side_slot(b, 5.7, 2.7, None)
    open_ended = _long(b, "M3x12", _bore(b, 3.4, 0, 10), slot)
    assert open_ended[0] == ["12 long, with its head on the face, it goes through the nut, 6.30 past it"]
    blind = _long(b, "M3x12", _bore(b, 3.4, 2, 10), slot)
    assert sorted(blind) == [[], ["12 long, with its head on the face, it is 4.00 too long: it meets material before its head sits"]]


@pytest.mark.parametrize("turn", [0, 180])
def test_a_screw_needs_room_before_its_hole(b, turn):
    """Two plates 3 thick and 5 apart, held at one side: the lower one's hole has the gap before it, and its nut behind."""
    from maceff_agentcad.holes import read_holes
    def says(name, *tools, **kw):
        shape = b.Pos(0, 0, 5.5) * b.Box(20, 20, 11) - b.Pos(3, 0, 5.5) * b.Box(20, 20, 5)
        for tool in tools:
            shape = shape - b.Pos(3, 0, 0) * tool
        found = hardware.in_part(name, read_holes(b.Rot(turn, 0, 0) * shape), **kw)["holes"]
        return [w for h in found for w in h["says"] if "long" in w]
    nut = (_bore(b, 3.4, 0, 3), _hex(b, 5.7, 0, 2.4))
    assert says("M3x10", *nut) == ["there is only 5.00 of room in front of this hole: a screw 10 long doesn't get in"]
    assert says("M3x5", *nut) == ["5 long, with its head on the face, it goes through the nut, 2.00 past it"]
    assert says("M3x5", *nut, over=1) == ["there is only 4.00 of room in front of this hole: a screw 5 long doesn't get in"]
    # a plain hole is entered from outside alone
    assert says("M3x8", _bore(b, 3.4, 0, 3)) == ["8 long, with its head on the face, it stands 5.00 out at the far side"]


def test_two_ends_with_different_answers_are_named(b):
    tools = (_bore(b, 2.5, 0, 10), _bore(b, 3.4, 6, 10))
    assert [w for w in _block_says(b, *tools, size="M3x8")[0][0] if " long" in w] == [
        "8 long from +z, with its head on the face, it has 4.00 of its thread in the hole",
        "8 long from -z, with its head on the face, it has 6.00 of its thread in the hole"]
    assert [w for w in _block_says(b, _bore(b, 2.5, 0, 10), size="M3x8")[0][0] if " long" in w] == [
        "8 long, with its head on the face, it has 8.00 of its thread in the hole"]


@pytest.mark.parametrize("name, words", [
    ("M3x10", "ends 0.00 above the bottom; it goes through an insert 3, 4 or 5.7 long"),
    ("M3x8", "ends 2.00 above the bottom; it goes through an insert 3 or 4 long; it reaches 5.00 into an insert 5.7 long"),
    ("M3x5", "ends 5.00 above the bottom; it reaches 2.00 into an insert 3, 4 or 5.7 long"),
    ("M3x3", "ends 7.00 above the bottom; it doesn't reach an insert 3, 4 or 5.7 long"),
    ("M3x12", "is 2.00 too long: it meets material before its head sits")])
@pytest.mark.parametrize("turn", [(0, 0, 0), (180, 0, 0)])
def test_a_screw_is_followed_into_an_insert(b, turn, name, words):
    """A blind hole 7 deep for an insert, and 3 of another part on it."""
    assert _long(b, name, _bore(b, 4, 3, 10), over=3, turn=turn) == [[f"{name[3:]} long, with its head on 3 of another part, it {words}"]]


def test_an_insert_is_reached_from_its_own_side_or_from_behind(b):
    """A pocket 5 deep for an insert over a hole the screw passes: from behind, the insert's inner end comes first."""
    says = _long(b, "M3x8", _bore(b, 3.4, 0, 10), _bore(b, 4, 5, 10))[0]
    assert says == ["8 long from +z, with its head on the face, it ends 2.00 inside the hole; it goes through an insert 3 or 4 long",
                    "8 long from -z, with its head on the face, it ends 2.00 inside the hole; it reaches 1.00 into an insert 3 long; "
                    "it reaches 2.00 into an insert 4 long"]
    assert all("insert" not in w for w in _long(b, "M3x8", _bore(b, 3.4, 0, 10))[0] + _long(b, "M3x8", _bore(b, 2.5, 0, 10))[0])
    # too shallow for any: the line before says so, and there is none to reach
    assert all("insert" not in w for w in _long(b, "M3x8", _bore(b, 3.4, 0, 10), _bore(b, 4, 8, 10))[0])


def _by_a_wall(b, far, *tools, size="M3", turn=(0, 0, 0), bore=3.4, wall=20):
    """What is said of a hole through a plate 5 thick whose axis is this far from a wall on it, without the first word."""
    from maceff_agentcad.holes import read_holes
    shape = b.Pos(12, 0, 2.5) * b.Box(32, 20, 5) + b.Pos(-far - 2, 0, 2.5 + wall / 2) * b.Box(4, 20, 5 + wall) - _bore(b, bore, 0, 5)
    for tool in tools:
        shape = shape - tool
    return hardware.in_part(size, read_holes(b.Rot(*turn) * shape))["holes"][0]["says"][1:]


@pytest.mark.parametrize("turn, side", [((0, 0, 0), "+z"), ((180, 0, 0), "-z"), ((0, 90, 0), "+x")])
@pytest.mark.parametrize("far, lacks", [
    (2.1, "a socket head needs 2.84, a nut needs 2.75"), (2.8, "a socket head needs 2.84, a nut needs 3.18 to be turned"),
    (3.0, "a nut needs 3.18 to be turned"), (3.2, None)])
def test_a_wall_too_near_a_hole_leaves_its_head_and_nut_no_room(b, turn, side, far, lacks):
    assert _by_a_wall(b, far, turn=turn) == ([f"at its {side} end material stands {far:.2f} from its axis: {lacks}"] if lacks else [])


def test_a_wall_matters_where_a_head_or_a_nut_lies(b):
    assert _by_a_wall(b, 2.1, bore=2.5) == ["at its +z end material stands 2.10 from its axis: a socket head needs 2.84"]      # no nut on a thread
    assert _by_a_wall(b, 2.5, bore=4.0) == ["takes an insert 4.6 wide, 3 or 4 long"]
    sunk = _by_a_wall(b, 3.0, _bore(b, 5.9, 2, 5))
    assert len(sunk) == 1 and "pocket takes a socket head" in sunk[0]
    assert _by_a_wall(b, 2.1, _hex(b, 5.7, 2.6, 5))[0].startswith("its six-sided pocket") and len(_by_a_wall(b, 2.9, _hex(b, 5.7, 2.6, 5))) == 1
    assert len(_by_a_wall(b, 2.1, size="M3x12")) == 2 and _by_a_wall(b, 3.5, wall=2) == []


@pytest.mark.parametrize("size, bore, from_, far, lacks", [
    ("M3", 3.4, 2.0, 2.1, "a socket head needs 2.84 (a button head has room under it), a nut needs 2.75"),
    ("M3", 3.4, 2.6, 2.1, "a socket head needs 2.84 (a button head has room under it)"),
    ("M3", 3.4, 1.0, 2.1, "a socket head needs 2.84, a nut needs 2.75"), ("M3", 3.4, 3.1, 2.1, None),
    ("M8", 9.0, 7.0, 5.0, "a socket head needs 6.63 (a button head has room under it)"), ("M2", 2.4, 2.0, 1.5, None)])
def test_an_overhang_counts_up_to_the_height_of_the_head(b, size, bore, from_, far, lacks):
    """Material that begins this far over the face and comes this near to the axis, held by a wall further off."""
    from maceff_agentcad.holes import read_holes
    shape = b.Pos(10, 0, 2.5) * b.Box(60, 20, 5) + b.Pos(-15, 0, 12.5) * b.Box(4, 20, 25)
    shape = shape + b.Pos((-13 - far) / 2, 0, 5 + from_ + 2) * b.Box(13 - far, 20, 4) - _bore(b, bore, 0, 5)
    says = hardware.in_part(size, read_holes(shape))["holes"][0]["says"][1:]
    assert says == ([f"at its +z end material stands {far:.2f} from its axis: {lacks}"] if lacks else [])


@pytest.mark.parametrize("turn", [(0, 0, 0), (31, 20, 7)])
@pytest.mark.parametrize("what, least", [("middle", None), ("boss", None), ("edge", 1.2), ("thin boss", 1.0), ("neighbour", 0.8), ("cross bore", 0.5), ("open", 0.0)])
def test_an_insert_wants_material_round_its_hole(b, turn, what, least):
    from maceff_agentcad.holes import read_holes
    block = b.Pos(0, 0, 5) * b.Box(40, 20, 10)
    hole = _bore(b, 4, 2, 10)
    shape = {"middle": lambda: block - hole, "edge": lambda: block - b.Pos(16.8, 0, 0) * hole, "open": lambda: block - b.Pos(18.5, 0, 0) * hole,
             "boss": lambda: block + _bore(b, 7.2, 10, 18) - _bore(b, 4, 8, 18), "thin boss": lambda: block + _bore(b, 6, 10, 18) - _bore(b, 4, 8, 18),
             "neighbour": lambda: block - b.Pos(-2.4, 0, 0) * hole - b.Pos(2.4, 0, 0) * hole,
             "cross bore": lambda: block - hole - b.Pos(4, 0, 5) * b.Rot(90, 0, 0) * b.Cylinder(1.5, 20)}[what]()
    found = hardware.in_part("M3", read_holes(b.Rot(*turn) * shape))["holes"]
    says = next(h["says"] for h in found if h["drawn_mm"] == 4)
    thin = [float(w.split()[1]) for w in says if "material round" in w]
    assert thin == ([] if least is None else [pytest.approx(least, abs=0.03)])
    assert not thin or says[-1].endswith("of material round its 4.00 hole at the thinnest: an insert wants 1.6")


def test_a_pocket_for_an_insert_wants_material_too_and_a_plain_hole_does_not(b):
    edge = b.Pos(7, 0, 0)
    says, _ = _block_says(b, edge * _bore(b, 3.4, 0, 10), edge * _bore(b, 4, 5, 10))
    assert says[0][-1] == "only 1.00 of material round its 4.00 pocket at the thinnest: an insert wants 1.6"
    assert len(_block_says(b, edge * _bore(b, 3.4, 0, 10))[0][0]) == 1


@pytest.mark.parametrize("wide, wall, told", [
    (4.2, 1.45, "only 1.45 of material round its 4.20 hole at the thinnest: an insert wants 1.6 round a hole of 4"),
    (4.2, 1.52, None), (4.2, 3.0, None), (4.2, 0.3, "only 0.30 of material round its 4.20 hole at the thinnest: an insert wants 1.6 round a hole of 4"),
    (4.28, 1.40, "only 1.40 of material round its 4.28 hole at the thinnest: an insert wants 1.6 round a hole of 4"),
    (3.6, 0.5, None)])
def test_a_hole_drawn_wide_for_an_insert_is_told_its_thin_wall_too(b, wide, wall, told):
    """What was drawn wider than the insert's hole comes back in the print, so it counts as material."""
    says, _ = _block_says(b, b.Pos(10 - wide / 2 - wall, 0, 0) * _bore(b, wide, 2, 10))
    assert [w for w in says[0] if "material round" in w] == ([told] if told else [])


def test_a_wall_is_judged_alike_as_drawn_and_as_printed(b):
    from maceff_agentcad.holes import read_holes
    for wall, thin in ((1.45, 1), (1.52, 0)):
        hole = b.Pos(10 - 2.1 - wall, 0, 0) * _bore(b, 4.2, 2, 10)
        for printed in (None, dict(SMALL, hole_mm=-0.2)):
            says = hardware.in_part("M3", read_holes(b.Pos(0, 0, 5) * b.Box(20, 20, 10) - hole), printed)["holes"][0]["says"]
            assert sum("material round" in w for w in says) == thin, (wall, printed)


def test_a_pocket_drawn_wide_for_an_insert_is_told_its_thin_wall_if_it_is_deep_enough(b):
    edge = b.Pos(6.7, 0, 0)
    deep, _ = _block_says(b, edge * _bore(b, 3.4, 0, 10), edge * _bore(b, 4.2, 5, 10))
    assert deep[0][-1] == "only 1.20 of material round its 4.20 pocket at the thinnest: an insert wants 1.6 round a hole of 4"
    shallow, _ = _block_says(b, edge * _bore(b, 3.4, 0, 10), edge * _bore(b, 4.2, 8, 10))
    assert not any("material round" in w for w in shallow[0])


@pytest.mark.parametrize("turn", [(0, 0, 0), (31, 20, 7)])
@pytest.mark.parametrize("what, least", [
    ("slanted 3", None), ("slanted 10", None), ("slanted 20", None), ("slanted 40", None), ("slanted 45", None), ("slanted 50", 0.0),
    ("slanted, blind", None), ("slanted and near an edge", 1.0), ("slanted at the far end", None), ("blind over a slanted back", None),
    ("rod of 10", None), ("ball", None), ("rod of 4", 0.98), ("rod of 10, blind", None),
    ("chamfered boss", None), ("rounded boss", None), ("thin chamfered boss", 1.0), ("cone of 10", 1.1), ("cone of 30", 0.7),
    ("in a recess", None), ("beside a step", 0.0), ("groove", 0.0), ("round groove", 0.0), ("groove under a slant", 0.0),
    ("into a tube", None), ("into a tube near its end", 1.0), ("into a ball", None), ("into a round trough", None)])
def test_the_slope_round_a_mouth_is_no_thin_wall(b, turn, what, least):
    """Shapes by Bez and by the author: what slopes at the mouth is left out, what is thin or open beside the hole is not."""
    from maceff_agentcad.holes import read_holes
    block, through = b.Box(40, 40, 20), b.Cylinder(2, 80)
    blind = b.Pos(0, 0, 6) * b.Cylinder(2, 20)

    def slanted(a):
        return block - b.Rot(0, a, 0) * b.Pos(0, 0, 40) * b.Box(200, 200, 80)

    def boss(top, r=4.0):
        return b.Pos(0, 0, -7) * b.Box(30, 30, 6) + top(b.Pos(0, 0, 0) * b.Cylinder(r, 12)) - b.Pos(0, 0, 3) * b.Cylinder(2, 14)

    def rim(solid):
        return solid.edges().group_by(b.Axis.Z)[-1]

    if what.split()[0] == "slanted" and what.split()[1].isdigit():
        shape = b.Rot(0, int(what.split()[1]), 0) * b.Box(70, 70, 20) - through
    else:
        shape = {
            "slanted, blind": lambda: slanted(20) - blind,
            "slanted and near an edge": lambda: slanted(20) - b.Pos(0, 17, 0) * through,
            "slanted at the far end": lambda: block - b.Rot(0, 25, 0) * b.Pos(0, 0, -42) * b.Box(200, 200, 80) - through,
            "blind over a slanted back": lambda: block - b.Rot(0, 25, 0) * b.Pos(0, 0, -42) * b.Box(200, 200, 80) - b.Pos(0, 0, 10) * b.Cylinder(2, 19),
            "rod of 10": lambda: b.Rot(0, 90, 0) * b.Cylinder(10, 40) - through, "ball": lambda: b.Sphere(12) - b.Pos(0, 0, 10) * b.Cylinder(2, 20),
            "rod of 4": lambda: b.Rot(0, 90, 0) * b.Cylinder(4, 40) - through,
            "rod of 10, blind": lambda: b.Rot(0, 90, 0) * b.Cylinder(10, 40) - b.Pos(0, 0, 8) * b.Cylinder(2, 16),
            "chamfered boss": lambda: boss(lambda c: b.chamfer(rim(c), 1.0)), "rounded boss": lambda: boss(lambda c: b.fillet(rim(c), 1.0)),
            "thin chamfered boss": lambda: boss(lambda c: b.chamfer(rim(c), 0.5), 3.0),
            "cone of 10": lambda: b.Cone(3.05 + 12 * 0.17633, 3.05, 12) - b.Pos(0, 0, 3) * b.Cylinder(2, 14),
            "cone of 30": lambda: b.Cone(2.5 + 12 * 0.57735, 2.5, 12) - b.Pos(0, 0, 3) * b.Cylinder(2, 14),
            "in a recess": lambda: block - b.Pos(0, 0, 8) * b.Cylinder(2.8, 8) - blind,
            "into a tube": lambda: b.Cylinder(12, 40) - b.Cylinder(6, 40) - b.Pos(10, 0, 0) * b.Rot(0, 90, 0) * b.Cylinder(2, 12),
            "into a tube near its end": lambda: b.Cylinder(12, 40) - b.Cylinder(6, 40) - b.Pos(10, 0, 17) * b.Rot(0, 90, 0) * b.Cylinder(2, 12),
            "into a ball": lambda: block - b.Pos(0, 0, -2) * b.Sphere(5) - b.Pos(0, 0, 8) * b.Cylinder(2, 14),
            "into a round trough": lambda: block - b.Pos(0, 0, 12) * b.Rot(90, 0, 0) * b.Cylinder(6, 50) - b.Pos(0, 0, 4) * b.Cylinder(2, 16),
            "beside a step": lambda: block - b.Pos(11, 0, 8) * b.Box(20, 50, 8) - b.Pos(2, 0, 2) * b.Cylinder(2, 20),
            "groove": lambda: block - blind - b.Pos(11, 0, 2) * b.Box(20, 50, 3),
            "round groove": lambda: block - blind - b.Pos(2.5, 0, 2) * b.Rot(90, 0, 0) * b.Cylinder(1.5, 50),
            "groove under a slant": lambda: slanted(20) - b.Pos(0, 0, 0) * b.Cylinder(2, 16) - b.Pos(11, 0, -4) * b.Box(20, 50, 2)}[what]()
    found = hardware.in_part("M3", read_holes(b.Rot(*turn) * shape))["holes"]
    says = next(h["says"] for h in found if h["drawn_mm"] == 4)
    thin = [float(w.split()[1]) for w in says if "material round" in w]
    assert thin == ([] if least is None else [pytest.approx(least, abs=0.1)])


@pytest.mark.parametrize("size, bore, from_, far", [("M5", 5.5, 4.2, 3.5), ("M8", 9.0, 6.2, 5.0)])
def test_an_overhang_just_under_the_top_of_a_nut_counts(b, size, bore, from_, far):
    from maceff_agentcad.holes import read_holes
    shape = b.Pos(10, 0, 2.5) * b.Box(60, 30, 5) + b.Pos(-15, 0, 15) * b.Box(4, 30, 30)
    shape = shape + b.Pos((-13 - far) / 2, 0, 5 + from_ + 2) * b.Box(13 - far, 30, 4) - _bore(b, bore, 0, 5)
    said = hardware.in_part(size, read_holes(shape))["holes"][0]["says"][1]
    assert f"material stands {far:.2f} from its axis" in said and "a nut needs" in said


def test_a_post_beside_a_hole_is_found_between_the_directions(b):
    from maceff_agentcad.holes import read_holes
    for turned in (0, 1.9, 23):
        post = b.Rot(0, 0, turned) * b.Pos(2.6 + 0.5, 0, 7) * b.Cylinder(0.5, 4)
        says = hardware.in_part("M3", read_holes(b.Pos(0, 0, 2.5) * b.Box(20, 20, 5) + post - _bore(b, 3.4, 0, 5)))["holes"][0]["says"]
        assert says[1].startswith("at its +z end material stands 2.6"), turned


def test_a_countersunk_screws_length_begins_at_its_top(b):
    tools = (_bore(b, 3.4, 0, 10), b.Pos(0, 0, 9.17) * b.Cone(1.7, 3.36, 1.66))
    assert _long(b, "M3x12", *tools) == [["12 long, with a countersunk head, it stands 2.00 out at the far side"]]
    assert _long(b, "M3x8", *tools) == [["8 long, with a countersunk head, it ends 2.00 inside the hole"]]


def test_a_screw_that_binds_is_not_followed(b):
    assert _long(b, "M3x12", _bore(b, 3.05, 0, 10)) == [[]]


def test_over_needs_a_length_and_a_part(capsys, tmp_path, b):
    step = tmp_path / "block.step"
    b.export_step(b.Box(20, 20, 10) - b.Cylinder(1.7, 10), str(step))
    code, out, err = _run(capsys, "M3x12", "--part", step, "--over", "3", "--json")
    found = json.loads(out)
    assert code == 0 and (found["size"], found["length_mm"], found["over_mm"]) == ("M3", 12, 3)
    assert found["holes"][0]["says"][-1] == "12 long, with its head on 3 of another part, it ends 1.00 inside the hole"
    for given, words in ((("M3", "--part", step, "--over", "3"), "M3x12"), (("M3x12", "--part", step, "--over", "-1"), "--over"),
                         (("M3xlong",), "M3x12")):
        code, out, err = _run(capsys, *given)
        assert code == 2 and words in err, given
    code, out, err = _run(capsys, "M3x12")
    assert code == 0 and out.startswith("M3x12: the length changes none of these sizes")


def test_a_thread_holes_own_mouth_is_no_pocket(b):
    found = _judged(b, b.Cylinder(1.25, 10), b.Pos(0, 0, 4) * b.Cylinder(1.7, 2))["holes"][0]
    assert found["says"] == ["its thread can be cut here (2.5 wanted)"]


def test_the_part_is_asked_from_the_command(capsys, tmp_path, b):
    program = tmp_path / "plate.py"
    program.write_text("from build123d import Box, Cylinder\n\n\ndef build(bore=3.2):\n    return Box(20, 20, 5) - Cylinder(bore / 2, 5)\n",
                       encoding="utf-8")
    code, out, err = _run(capsys, "M3", "--part", program)
    assert code == 0 and "passes, as in a close hole (3.2)" in out and "--printed LIBRARY" in out
    code, out, err = _run(capsys, "M3", "--part", program, "-D", "bore=2.5", "--json")
    found = json.loads(out)
    assert code == 0 and found["holes"][0]["verdict"] == "thread" and found["part"] == str(program)
    code, out, err = _run(capsys, "M3", "--part", program, "--printed", LIBRARY)
    assert code == 0 and "once printed" in out
    code, out, err = _run(capsys, "M3", "--part", tmp_path / "none.step")
    assert code == 2 and err.startswith("Error: ")


def test_bridged_pockets_and_slots_in_rows_are_each_their_own_holes(b):
    """Rows of slots to both sides, and a grid of bridged holes: no neighbour's wall is taken for one of this hole's."""
    from maceff_agentcad.holes import read_holes

    plate = b.Pos(0, 0, 5) * b.Box(24, 60, 10)
    slots = plate
    for y, turned in ((-20, 0), (-8, 180), (4, 0), (16, 180)):
        slots = slots - b.Pos(0, y, 0) * _bore(b, 3.4, 0, 10) - b.Pos(0, y, 0) * b.Rot(0, 0, turned) * _side_slot(b, 5.7, 2.7, None)
    found = hardware.in_part("M3", read_holes(slots))["holes"]
    assert [(h["count"], h["says"][1][:17]) for h in found] == [(2, "its slot from +x,"), (2, "its slot from -x,")] * 2
    bridged = plate
    for x in (-6, 6):
        for y in (-20, -10, 0, 10, 20):
            bridged = bridged - b.Pos(x, y, 0) * (_bore(b, 3.4, 2.6, 6.7) + _bore(b, 6.2, 7, 10) + _hex(b, 5.7, 0, 2.4))
    found = hardware.in_part("M3", read_holes(bridged))
    assert [(h["count"], len(h["says"])) for h in found["holes"]] == [(10, 4)] and found["others"] == []


def _suits(b, *tools, printed=None):
    """Of a block from 0 to 10 with these cut out: each kind of hole with its count, width and the sizes it would suit."""
    from maceff_agentcad.holes import read_holes
    shape = b.Pos(0, 0, 5) * b.Box(60, 60, 10)
    for tool in tools:
        shape = shape - tool
    found = hardware.every_size(read_holes(shape), printed)
    return [(h["count"], h["drawn_mm"], {f["size"]: f["says"] for f in h["fits"]}) for h in found["holes"]], found["others"]


@pytest.mark.parametrize("wide, sizes", [
    (1.0, {}), (1.6, {"M2": "its thread"}), (2.5, {"M2": "passes, as in a normal", "M3": "its thread"}), (3.0, {}), (3.4, {"M3": "passes, as in a normal", "M4": "its thread"}),
    (4.0, {"M3": "takes an insert 4.6"}), (4.5, {"M4": "passes, as in a normal"}), (4.2, {"M3": "0.20 wider than an insert 4.6", "M5": "its thread"}), (5.5, {"M5": "passes, as in a normal"}),
    (7.0, {"M6": "passes, as in a loose", "M8": "its thread"}), (12.0, {})])
def test_without_a_size_a_hole_is_told_with_every_screw_it_would_suit(b, wide, sizes):
    found, others = _suits(b, _bore(b, wide, 0, 10))
    told = found[0][2] if found else {}
    told.pop("M2.5", None)
    assert set(told) == set(sizes) and all(told[z][0].startswith(words) for z, words in sizes.items()), told
    assert others == ([wide] if not found else [])


def test_without_a_size_says_the_same_as_each_size_by_itself(b):
    """Whatever is told of a screw is what ``in_part`` tells of it, a hole that suits it only by its insert without the bare screw."""
    from maceff_agentcad.holes import read_holes
    shape = b.Pos(0, 0, 5) * b.Box(90, 60, 10)
    for i, wide in enumerate((1.6, 2.2, 2.5, 2.9, 3.2, 3.4, 4.0, 4.2, 4.5, 5.5, 5.7, 6.6, 8.1, 9.0)):
        at = b.Pos(-38 + 12 * (i % 7), -12 + 24 * (i // 7), 0)
        shape = shape - at * _bore(b, wide, 0, 10) - at * _bore(b, wide + 2.8, 7, 10)
    holes = read_holes(shape)
    seen = 0
    for h in hardware.every_size(holes, SMALL)["holes"]:
        for f in h["fits"]:
            alone = next(x for x in hardware.in_part(f["size"], holes, SMALL)["holes"] if x["drawn_mm"] == h["drawn_mm"])
            assert f["verdict"] == alone["verdict"] and f["says"] == alone["says"][0 if f["verdict"] in ("passes", "thread") else 1:]
            seen += 1
    assert seen > 14


def test_holes_that_differ_for_one_size_are_kept_apart_and_a_bridged_pocket_is_told_with_its_hole(b):
    found, others = _suits(b, b.Pos(-20, 0, 0) * _bore(b, 3.4, 0, 10), b.Pos(20, 0, 0) * _bore(b, 3.4, 0, 10), b.Pos(0, 20, 0) * _bore(b, 3.4, 0, 10),
                           b.Pos(0, 20, 0) * _hex(b, 5.7, 7, 10), b.Pos(0, -20, 0) * _bore(b, 3.4, 0, 6.7), b.Pos(0, -20, 0) * _bore(b, 6.2, 7, 10), b.Pos(-20, -20, 0) * _bore(b, 20, 0, 10))
    assert sorted((count, wide, set(fits)) for count, wide, fits in found) == [(1, 3.4, {"M3", "M4"}), (1, 3.4, {"M3", "M4"}), (2, 3.4, {"M3", "M4"})]
    assert others == [20] and sum("material, " in w for *_, fits in found for w in fits["M3"]) == 1


@pytest.mark.parametrize("size, wide", [("M3", 4.7), ("M3", 2.2), ("M8", 10.3), ("M2", 3.5)])
def test_the_ends_of_a_size_s_range_count_as_near_it(b, size, wide):
    """A width read from a part is a hair off the one drawn; found by Bez at 4.7."""
    for off in (-1e-9, 0, 1e-9):
        at = wide / 2 + off
        says = hardware.in_part(size, [_plain_hole(b, at)])["holes"]
        assert len(says) == 1, (wide, off)


def test_a_hole_as_wide_as_can_be_for_an_insert_is_told_with_it_unless_a_screw_passes(b):
    assert _suits(b, _bore(b, 6.0, 0, 10))[0][0][2] == {"M4": ["0.30 wider than an insert 6.3 wide wants (5.7)"]}
    assert set(_suits(b, _bore(b, 4.7, 0, 10))[0][0][2]) == {"M4"}
    assert hardware.in_part("M3", [_plain_hole(b, 2.35)])["holes"][0]["says"][1:] == ["0.30 wider than an insert 5 wide wants (4.4)"]


def _plain_hole(b, radius):
    from maceff_agentcad.holes import read_holes
    return read_holes(b.Box(40, 40, 10) - b.Cylinder(radius, 20))[0]


def test_the_command_without_a_size(b, capsys, tmp_path):
    b.export_step(b.Box(40, 40, 10) - b.Cylinder(1.7, 20) - b.Pos(12, 0, 0) * b.Cylinder(6, 20), str(tmp_path / "p.step"))
    code, out, err = _run(capsys, "--part", tmp_path / "p.step")
    assert code == 0 and "which screws of M2 to M8" in out and "    M3: passes, as in a normal hole (3.4)\n    M4: its thread" in out
    assert "for none of M2 to M8: 1 other hole(s), 12 across" in out
    code, out, err = _run(capsys, "--part", tmp_path / "p.step", "--json", "--printed", LIBRARY)
    found = json.loads(out)
    assert code == 0 and found["schema"] == "maceff_agentcad.hardware.every/1" and "M3" in [f["size"] for f in found["holes"][0]["fits"]] and found["printed"]
    b.export_step(b.Box(40, 40, 10), str(tmp_path / "q.step"))
    assert "no hole of this part suits a screw of M2 to M8" in _run(capsys, "--part", tmp_path / "q.step")[1]
    for argv, words in (((), "--part"), (("--part", tmp_path / "p.step", "--over", 2), "--over"), (("--printed", LIBRARY), "name a size")):
        code, out, err = _run(capsys, *argv)
        assert code == 2 and err.startswith("Error: ") and words in err


@pytest.mark.parametrize("size", hardware.TABLE)
def test_a_width_just_at_a_limit_is_judged_the_same_a_hair_to_either_side(size):
    """Widths read from a part are a hair off those drawn; found by Bez at 2.65, 3.65 and 4.7."""
    t = hardware.TABLE[size]
    near = hardware.NEAR_MM
    at = {"thread": [t["thread"] - near, t["thread"] + max(0.2 * t["pitch"], near)], "between": [t["d"]],
          "passes": [x - near for x in t["clearance"]] + [t["clearance"][2] + near]}
    for word, widths in at.items():
        for mm in widths:
            told = {hardware._in_the_hole(t, mm + off) for off in (-1e-8, -1e-12, 0, 1e-12, 1e-8)}
            assert len(told) == 1 and told.pop()[0] == word, (mm, word)
    for outside, bore, _, lengths in t["insert"]:
        for mm, words in ((bore - hardware.INSERT_LESS_MM, "takes an insert"), (bore + near, "takes an insert"), (bore + hardware.INSERT_MORE_MM, "wider than an insert" if size != "M3" or bore > 4 else "an insert")):
            told = {tuple(hardware._insert(t, mm + off, 30.0, True)) for off in (-1e-8, -1e-12, 0, 1e-12, 1e-8)}
            assert len(told) == 1 and words in " ".join(told.pop()), (mm, words)


@pytest.mark.parametrize("off", [-1e-8, 0, 1e-8])
def test_a_pocket_drawn_just_as_wide_as_the_head_or_the_nut_takes_it(b, off):
    head = _judged(b, b.Cylinder(1.7, 10), b.Pos(0, 0, 3) * b.Cylinder(2.84 + off, 4))["holes"][0]["says"]
    assert "pocket takes a socket head" in head[1] and "no head" not in " ".join(head)
    says, _ = _block_says(b, _bore(b, 3.4, 0, 10), _hex(b, 5.5 + off, 7.6, 10))
    assert "takes the nut with 0.00 of play" in says[0][1]


def test_every_width_in_steps_of_a_twentieth_is_judged_as_by_hand(b):
    """What each width does for each screw, worked out in whole hundredths, where there is no hair."""
    for size, t in hardware.TABLE.items():
        h = {k: round(100 * v) for k, v in (("thread", t["thread"]), ("d", t["d"]), ("close", t["clearance"][0]), ("loose", t["clearance"][2]))}
        for c in range(100, 1101, 5):
            want = "narrow" if c < h["thread"] - 5 else "thread" if c <= h["thread"] + max(20 * t["pitch"], 5) else "between" if c <= h["d"] else \
                "binds" if c < h["close"] - 5 else "passes" if c <= h["loose"] + 5 else "wide"
            assert hardware._in_the_hole(t, 2 * (c / 200))[0] == want, (size, c)


def _six_places(reach):
    """Places over a six-sided pocket of 5.7, no wall of it nearer than 0.35."""
    return [(r * math.cos(math.radians(a)), r * math.sin(math.radians(a))) for r in reach for a in (0, 17, 30, 75, 200)]


@pytest.mark.parametrize("turn", [(0, 0, 0), (180, 0, 0), (31, 20, 7)])
@pytest.mark.parametrize("x, y", _six_places([2.0, 2.4]))
def test_a_post_in_a_nuts_pocket_keeps_the_nut_out(b, turn, x, y):
    """A rib as thin as a nozzle prints is not missed, wherever it stands in the nut's way."""
    post = b.Pos(x, y, 1.2) * b.Cylinder(0.2, 2.4)
    says, _ = _block_says(b, _bore(b, 3.4, 0, 10), _hex(b, 5.7, 0, 2.4) - post, turn=turn)
    assert len(says) == 1 and says[0][1].startswith("its six-sided pocket, 5.70 across the flats, takes no nut: something stands in it that leaves ")
    left = float(says[0][1].split("leaves ")[1].split(" ")[0])        # the widest nut that gets past it
    edge = [(x + 0.2 * math.cos(math.radians(v)), y + 0.2 * math.sin(math.radians(v))) for v in range(360)]
    want = min(2 * max(abs(p * math.cos(k) + q * math.sin(k)) for k in (math.pi / 6, math.pi / 2, 5 * math.pi / 6)) for p, q in edge)
    assert want - 0.02 < left < want + 0.1                            # a place beside its nearest edge, at the worst


def test_a_bar_across_a_nuts_pocket_and_one_in_its_corner(b):
    def says(thing):
        return _block_says(b, _bore(b, 3.4, 0, 10), _hex(b, 5.7, 0, 2.4) - thing)[0][0]
    assert "takes no nut: something stands in it" in says(b.Pos(0, 0, 1) * b.Box(0.4, 20, 0.4))[1]
    low = says(b.Pos(0, 2.3, 2.3) * b.Cylinder(0.3, 0.2))            # a stub that hangs from the pocket's floor
    assert "takes no nut: something stands in it" in low[1]


def test_what_stands_before_a_sunk_nuts_pocket_is_in_the_way_too(b):
    """The pocket lies under a round bore as wide as the nut's corners, and the post stands in the bore alone."""
    tools = (_bore(b, 3.4, 0, 10), _hex(b, 5.7, 3, 5.4))
    assert "takes the nut" in _block_says(b, *tools, _bore(b, 7.0, 0, 3))[0][0][1]
    bar = b.Pos(0, 2.3, 1) * b.Box(20, 0.5, 0.5)
    assert any("takes no nut: something stands in it" in s for s in _block_says(b, *tools, _bore(b, 7.0, 0, 3) - bar)[0][0])


@pytest.mark.parametrize("turn", [(0, 0, 0), (20, 30, 40)])
@pytest.mark.parametrize("post, words", [
    ((2.2, 1.0, 0.0, 2.7), "takes no nut: something stands in it that leaves "),
    ((7.0, 1.3, 0.0, 2.7), "takes no nut: something stands in the way that closes it"),
    ((7.0, 1.3, 0.0, 1.0), "takes no nut: something stands in the way that leaves 1.70 of its height, and the nut is 2.4 thick"),
    ((7.0, 1.3, 2.5, 0.2), "takes the nut with 0.20 of play and 0.30 along the screw"),
    ((7.0, 0.0, 0.0, 0.2), "takes the nut with 0.20 of play and 0.30 along the screw"),
    ((7.0, 0.0, 0.0, 1.0), "takes no nut: something stands in the way that leaves 1.70 of its height, and the nut is 2.4 thick"),
    ((7.0, 0.0, 0.0, 0.3), "takes the nut with 0.20 of play and 0.30 along the screw"),       # just its height is left
    ((7.0, 0.3, 1.7, 1.0), "takes no nut: something stands in the way that leaves 1.70 of its height, and the nut is 2.4 thick"),
    ((7.0, 0.0, 0.0, 2.7), "takes no nut: something stands in the way that closes it")])
def test_what_stands_in_a_nuts_slot(b, turn, post, words):
    """In the nut's place or on its way in; a bump that leaves the nut its height is none of it."""
    x, y, low, high = post
    slot = _side_slot(b, 5.7, 2.7, None) - b.Pos(x, y, 4 + low + high / 2) * b.Cylinder(0.25, high)
    says, _ = _block_says(b, _bore(b, 3.4, 0, 10), slot, turn=turn)
    assert len(says) == 2 and all(words in s[1] for s in says)


@pytest.mark.parametrize("at", [5.0, 9.7])
@pytest.mark.parametrize("high, words", [(0.2, "takes the nut with"), (0.8, "takes no nut: something stands in the way that leaves 1.90 of its height")])
def test_a_catch_across_the_whole_slot(b, at, high, words):
    """A low step the nut is pushed over, half way in or at the mouth."""
    slot = _side_slot(b, 5.7, 2.7, None) - b.Pos(at, 0, 4 + high / 2) * b.Box(0.6, 5.7, high)
    says, _ = _block_says(b, _bore(b, 3.4, 0, 10), slot)
    assert len(says) == 2 and all(words in s[1] for s in says)


@pytest.mark.parametrize("outside", ["slanted", "round"])
@pytest.mark.parametrize("at, high, words", [(0, 0, "takes the nut with"), (0, 0.2, "takes the nut with"), (1, 0.9, "leaves 1.80 of its height"),
                                             (0, 0.9, "leaves 1.80 of its height"), (-1, 0.9, "leaves 1.80 of its height")])
def test_what_stands_at_the_mouth_past_a_shorter_wall(b, outside, at, high, words):
    """One wall of the slot ends before the other, or the middle of a round outside stands before both."""
    from maceff_agentcad.holes import read_holes
    block = b.Pos(0, 0, 5) * b.Box(20, 20, 10)
    block = block - b.Pos(18, 0, 5) * b.Rot(0, 0, 25) * b.Box(20, 60, 20) if outside == "slanted" else b.Pos(0, 0, 5) * b.Cylinder(9, 10)
    shape = block - _bore(b, 3.4, -1, 11) - (b.Pos(10, 0, 5.35) * b.Box(20, 5.7, 2.7) + _hex(b, 5.7, 4, 6.7))
    if high:
        y = 1.8 * at
        mouth = 18 - 10 / math.cos(math.radians(25)) - y * math.tan(math.radians(25)) - 0.5 if outside == "slanted" else math.sqrt(81 - y * y) - 0.5
        shape = shape + b.Pos(mouth, y, 4 + high / 2) * b.Cylinder(0.4, high)
    assert len(shape.solids()) == 1
    says = [s for h in read_holes(shape) if h["what"] == "hole" for s in hardware._nut("M3", h, 0.0)]
    assert len(says) == 2 and all(words in s for s in says), says


def test_a_slot_that_ends_inside_the_part_is_still_none(b):
    for end in (b.Pos(3.5, 0, 5.35) * b.Box(7, 5.7, 2.7), b.Pos(3, 0, 5.35) * b.Box(6, 5.7, 2.7) + b.Pos(6, 0, 5.35) * b.Cylinder(2.85, 2.7)):
        says, _ = _block_says(b, _bore(b, 3.4, 0, 10), _hex(b, 5.7, 4, 6.7) + end)
        assert not any("slot" in w for s in says for w in s)


def test_no_length_is_told_through_a_nut_that_does_not_go_in(b):
    pin = b.Pos(2.3, 0, 1.2) * b.Cylinder(0.2, 2.4)
    assert "goes through the nut" in _long(b, "M3x12", _bore(b, 3.4, 0, 10), _hex(b, 5.7, 0, 2.4))[0][0]
    assert _long(b, "M3x12", _bore(b, 3.4, 0, 10), _hex(b, 5.7, 0, 2.4) - pin) == [[]]
