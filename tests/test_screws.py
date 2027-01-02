"""maceff_agentcad fit --screw: a screw through two parts, on shapes whose answer is known from how they are made."""

import json
import math

import pytest

from maceff_agentcad.cli import main
from maceff_agentcad import mates
from maceff_agentcad.fit import declared_fits, overall_verdict
from maceff_agentcad.screws import HELD_TWICE, judge, judged, screws, told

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


@pytest.mark.parametrize("turn", TURNS[:2])
@pytest.mark.parametrize("name, top, bottom, taken", [
    ("M3", 3.4, [(2.5, -8, 0)], 4),
    ("M3x8", 3.4, [(2.5, -8, 0)], 4),
    ("M3x6.4", 3.4, [(2.5, -8, 0)], 4),          # as deep as a nut is high, and a hair less
    ("M3x6.3", 3.4, [(2.5, -8, 0)], 0),
    ("M3x12", 3.4, [(2.5, -8, 0)], 4),           # to the bottom, and past it
    ("M3x12.1", 3.4, [(2.5, -8, 0)], 0),
    ("M3x16.4", 3.4, [(3.4, -10, 0)], 4),        # through the whole nut
    ("M3x16", 3.4, [(3.4, -10, 0)], 0),
    ("M3", 2.5, [(2.5, -8, 0)], 0),              # held twice
    ("M3", 2.9, [(2.5, -8, 0)], 0),              # binds
    ("M3", 3.4, [(2.5, -2, 0)], 4),              # a hole shorter than a nut is high: all of it
    ("M3x5.9", 3.4, [(2.5, -2, 0)], 0),
])
def test_a_place_counts_when_the_screw_goes_in_and_holds(turn, name, top, bottom, taken):
    found = judge(asked(lid(*holes(top, 0, 4)), base(*(t for x in bottom for t in holes(*x))), name, turn), 4)
    assert (found["taken"], found["verdict"]) == (taken, "pass" if taken == 4 else "fail"), told(found)
    assert ("less than a nut is high (2.4)" in " ".join(told(found))) == (name in ("M3x6.3", "M3x5.9"))


def test_places_out_of_line_and_missing_ones_do_not_count_and_more_than_said_are_no_fault():
    top, moved = lid(*holes(3.4, 0, 4)), [(-10, -10), (10, -10), (-10, 10), (10, 10.6)]
    three = judge(asked(top, base(*holes(2.5, -8, 0, moved))), 4)
    assert judged(three) == "4 x M3: FAIL: 3 places take and hold it"
    assert judged(judge(asked(top, base(*holes(2.5, -8, 0, CORNERS[:1]))), 2)) == "2 x M3: FAIL: 1 place takes and holds it"
    assert judged(judge(asked(top, base()), 1)) == "1 x M3: FAIL: no place takes and holds it"
    assert judged(judge(asked(top, base(*holes(2.5, -8, 0)), "M3x10"), 2)) == "2 x M3x10: PASS: 4 places take and hold it"


@pytest.mark.parametrize("entry, words", [
    ({"screw": "M3"}, "screws must say how many M3"), ({"screws": 4}, "screw must name a metric screw"), ({"screw": 3, "screws": 4}, "got 3"),
    ({"screw": "M7", "screws": 4}, "no hardware size"), ({"screw": "M3xlong", "screws": 4}, "write a screw as"),
    *(({"screw": "M3", "screws": n}, "1 or more, got") for n in (0, -1, 2.0, True, "4"))])
def test_a_mate_s_screws_are_named_and_counted(entry, words):
    with pytest.raises(mates.MateError, match="mate lid: screw") as e:
        mates.parse("lid", entry)
    assert words in str(e.value)
    assert mates.parse("lid", {"screw": "M3x12", "screws": 4}).screw == ("M3x12", 4) and mates.parse("lid", {}).screw is None


DATUMS = 'axis = {point = [0, 0, 0], direction = [0, 0, 1]}\nkey_line = {point = [0, 0, 0], direction = [1, 0, 0]}\nrim_plane = {point = [0, 0, 0], normal = [0, 0, 1]}\n'


@pytest.fixture
def pair(tmp_path):
    """A lid and its base in folders of their own, the lid's side of the mate saying what ``say`` is given."""
    for name, shape in (("lid", lid(*holes(3.4, 0, 4))), ("base", base(*holes(2.5, -8, 0)))):
        (tmp_path / name).mkdir()
        b.export_step(shape, str(tmp_path / name / f"{name}.step"))
        (tmp_path / name / "part.toml").write_text(f"[mates.lid]\n{DATUMS}", encoding="utf-8")
    b.export_stl(base(*holes(2.5, -8, 0)), str(tmp_path / "base" / "base.stl"))

    def say(words, where="lid"):
        (tmp_path / where / "part.toml").write_text(f"[mates.lid]\n{DATUMS}{words}", encoding="utf-8")
    return tmp_path, say


def ran(capsys, *argv):
    try:
        code = main(["fit", *map(str, argv)])
    except SystemExit as e:
        code = e.code
    said = capsys.readouterr()
    return code or 0, said.out, said.err


@pytest.mark.parametrize("where", ["lid", "base"])
def test_the_screws_a_mate_declares_are_judged(capsys, pair, where):
    at, say = pair
    parts = (at / "lid" / "lid.step", at / "base" / "base.step")
    say('screw = "M3x10"\nscrews = 4\n', where)
    for argv in (("--mate", "lid"), ("--mates-from", at / where)):
        code, out, err = ran(capsys, *parts, *argv, "-o", at / "out")
        assert code == 0 and "mate lid: 4 x M3x10: PASS: 4 places take and hold it" in out and "4 x M3 along z at" in out, out + err
    found = json.loads((at / "out" / "fit.json").read_text(encoding="utf-8"))
    assert overall_verdict(found) == "pass"
    code, out, err = ran(capsys, *parts, "--mate", "lid", "--screw", "M3x20", "--screws", "4")
    assert code == 1 and "asked instead of what the mates declare: lid 4 x M3x10" in err and "NOT HELD AS DECLARED: 4 x M3x20: FAIL: no place" in err
    code, out, err = ran(capsys, *parts, "--mate", "lid", "--screw", "M3x20")
    assert code == 0 and "FAIL" not in out + err
    say('screw = "M3x10"\nscrews = 5\n', where)
    for argv in (("--mate", "lid"), ("--mates-from", at / where)):
        code, out, err = ran(capsys, *parts, *argv, "-o", at / "out")
        assert code == 1 and "NOT HELD AS DECLARED: mate lid: 5 x M3x10: FAIL: 4 places" in err
    assert overall_verdict(json.loads((at / "out" / "fit.json").read_text(encoding="utf-8"))) == "fail"
    say('screw = "M3x10"\n', where)
    for argv in (("--mate", "lid"), ("--mates-from", at / where)):
        code, out, err = ran(capsys, *parts, *argv)
        assert code == 2 and "screws must say how many M3x10" in err


def test_a_mesh_has_no_holes_to_judge_and_that_is_no_pass(capsys, pair):
    at, say = pair
    say('screw = "M3x10"\nscrews = 4\n')
    code, out, err = ran(capsys, at / "lid" / "lid.step", at / "base" / "base.stl", "--mate", "lid", "-o", at / "out")
    assert code == 0 and "mate lid: 4 x M3x10: UNMEASURED: part B is a mesh" in out
    assert overall_verdict(json.loads((at / "out" / "fit.json").read_text(encoding="utf-8"))) == "unmeasured"


@pytest.mark.parametrize("many, verdict", [(4, "pass"), (5, "fail")])
def test_finalize_judges_them_and_the_record_keeps_the_count(tmp_path, pair, many, verdict):
    at, _ = pair
    (at / "maceff-agentcad.toml").write_text(f'[mates.lid]\nparts = ["lid", "base"]\nscrew = "M3x10"\nscrews = {many}\n', encoding="utf-8")
    sources = {"box": (at / "lid" / "lid.step", {}, at), **{n: (at / n / f"{n}.step", {}, at / n) for n in ("lid", "base")}}
    record, = [r["record"] for r in declared_fits(at, "box", sources, assembly=True)]
    assert record["verdict"] == verdict
    assert record["screws"] == {"lid": {"size": "M3", "length_mm": 10.0, "wanted": many, "taken": 4, "verdict": verdict}}


BOX = """from build123d import *
def build(part="lid"):
    shape = Pos(0, 0, 2) * Box(40, 40, 4) if part == "lid" else Pos(0, 0, -5) * Box(40, 40, 10)
    for x, y in ((-10, -10), (10, 10)):
        shape -= Pos(x, y, 2) * Cylinder(1.7, 4) if part == "lid" else Pos(x, y, -4) * Cylinder(1.25, 8)
    return shape
"""


@pytest.mark.parametrize("many, said", [(2, "2 x M3x10: PASS: 2 places take and hold it"), (3, "3 x M3x10: FAIL: 2 places take and hold it")])
def test_finalize_says_it_and_the_page_shows_it(tmp_path, capsys, monkeypatch, many, said):
    monkeypatch.setattr("maceff_agentcad.fit._render_pair", lambda *_: {})
    at = tmp_path / "designs" / "box"
    at.mkdir(parents=True)
    (at / "maceff-agentcad.toml").write_text(
        f'[project]\nname = "box"\nengine = "build123d"\n[output]\nbase_dir = "{tmp_path.as_posix()}"\nsub_dir = "designs"\nimage_size = 64\n'
        f'default_views = ["iso"]\n[mates.lid]\nparts = ["lid", "base"]\nscrew = "M3x10"\nscrews = {many}\n', encoding="utf-8")
    (at / "box.py").write_text(BOX, encoding="utf-8")
    for argv in (("start", at), ("iterate", at, at / "box.py"), ("finalize", at)):
        main(["session", *map(str, argv)])
    printed = capsys.readouterr().out
    assert f"lid (lid / base): {said.split(': ')[1]}; interference 0 mm^3, clearance 0 mm, {said}; 1 contact region(s)" in printed
    table = (at / "index.html").read_text(encoding="utf-8").partition("<h3>Fit</h3>")[2].partition("</table>")[0]
    assert "<th>Screws</th>" in table and f"<td>{said}</td>" in table


@pytest.mark.parametrize("turn", TURNS[:2])
def test_a_failing_count_says_when_only_the_pose_is_off(turn):
    top = lid(*holes(3.4, 0, 4))

    def said(places, many=4, lid_=top, wide=2.5):
        return judged(judge(asked(lid_, base(*holes(wide, -8, 0, places)), "M3", turn), many))
    shifted = [(x + 0.5, y) for x, y in CORNERS]
    assert said(shifted) == "4 x M3: FAIL: no place takes and holds it; with part B shifted 0.50 and turned 0.00 degrees the holes line up"
    assert said(shifted, 5) == "5 x M3: FAIL: no place takes and holds it"                       # a hole is missing all the same
    one = said([*CORNERS[:3], (10.3, 10)])                                                       # shared out between the four
    assert one.startswith("4 x M3: FAIL: 3 places take and hold it; with part B shifted 0.") and one.endswith("the holes line up")
    assert said([(-10, -10), (10, -10), (-10, 10), (11, 11)]) == "4 x M3: FAIL: 3 places take and hold it"
    assert said(shifted[:1], 1, lid(*holes(3.4, 0, 4, CORNERS[:1]))) == "1 x M3: FAIL: no place takes and holds it; with part B shifted 0.50 and turned 0.00 degrees the holes line up"
    assert said(CORNERS) == "4 x M3: PASS: 4 places take and hold it"
    assert said(CORNERS, 4, lid(*holes(2.5, 0, 4))) == "4 x M3: FAIL: no place takes and holds it"     # threaded twice: no shift helps


@pytest.mark.parametrize("turn", TURNS[:2])
@pytest.mark.parametrize("deep, usual, taken", [(1.0, 6, 0), (1.5, None, 0), (2.0, None, 0), (2.3, None, 0), (3.0, 8, 4), (3.5, 8, 4), (5.5, 8, 4)])
def test_with_no_length_named_a_usual_one_has_to_hold(turn, deep, usual, taken):
    """A lid 5 thick: 6, 8 and 10 are sold, 6.5, 7 and 7.3 are not."""
    top = cut(b.Pos(0, 0, 2.5) * b.Box(40, 40, 5), *holes(3.4, 0, 5))
    found = judge(asked(top, base(*holes(2.5, -deep, 0)), "M3", turn), 4)
    text = " ".join(told(found))
    assert found["taken"] == taken, text
    assert ("no usual length fits" in text) == (taken == 0 and deep != 1.0) and (usual is None or f"of the usual lengths {usual}" in text), text
    for long in (6, 8, 10):
        named = judge(asked(top, base(*holes(2.5, -deep, 0)), f"M3x{long}", turn), 4)
        assert not (named["taken"] and not taken), (long, told(named))


@pytest.mark.parametrize("one, other", [(("M3x10", 4), ("M3x10", 5)), (("M3x10", 5), ("M3x10", 4)), (("M3x10", 4), ("M3x8", 4))])
def test_two_sides_that_differ_are_an_error_that_names_both(capsys, pair, one, other):
    at, say = pair
    parts = (at / "lid" / "lid.step", at / "base" / "base.step")
    for where, (which, many) in (("lid", one), ("base", other)):
        say(f'screw = "{which}"\nscrews = {many}\n', where)
    words = f"says {one[1]} x {one[0]}", f"says {other[1]} x {other[0]}", "lid", "base"
    for argv in (parts, parts[::-1]):
        code, out, err = ran(capsys, *argv, "--mate", "lid")
        assert code == 2 and all(w in err for w in words), err
    (at / "maceff-agentcad.toml").write_text('[mates.lid]\nparts = ["lid", "base"]\n', encoding="utf-8")
    sources = {"box": (at / "lid" / "lid.step", {}, at), **{n: (at / n / f"{n}.step", {}, at / n) for n in ("lid", "base")}}
    left, = declared_fits(at, "box", sources, assembly=True)
    assert all(w in left["skipped"] for w in words)


def test_two_sides_that_agree_are_one_and_finalize_reads_a_part_s_side(capsys, pair):
    at, say = pair
    say('screw = "M3x10"\nscrews = 4\n'), say('screw = "M3x0.5x10"\nscrews = 4\n', "base")
    code, out, err = ran(capsys, at / "lid" / "lid.step", at / "base" / "base.step", "--mate", "lid", "--mates-from", at / "lid")
    assert code == 0 and out.count("4 x M3x10: PASS") == 1, out + err
    say("", "base")
    (at / "maceff-agentcad.toml").write_text('[mates.lid]\nparts = ["lid", "base"]\n', encoding="utf-8")
    sources = {"box": (at / "lid" / "lid.step", {}, at), **{n: (at / n / f"{n}.step", {}, at / n) for n in ("lid", "base")}}
    done, = declared_fits(at, "box", sources, assembly=True)
    assert done["record"]["screws"]["lid"]["verdict"] == "pass"
    (at / "maceff-agentcad.toml").write_text('[mates.lid]\nparts = ["lid", "base"]\nscrew = "M3x8"\nscrews = 4\n', encoding="utf-8")
    code, out, err = ran(capsys, at / "lid" / "lid.step", at / "base" / "base.step", "--mate", "lid")
    assert code == 2 and "4 x M3x8" in err and "4 x M3x10" in err            # the assembly's against the part's


@pytest.mark.parametrize("turn", TURNS[:2])
@pytest.mark.parametrize("name, wide, thick, taken", [("M3", 2.5, 1.5, 4), ("M3", 2.5, 1.45, 0), ("M3x20", 2.5, 1.45, 0), ("M5", 4.2, 2.4, 4), ("M5", 4.2, 2.3, 0), ("M3", 4.0, 1.0, 4)])
def test_a_thread_has_three_turns_at_least_and_an_insert_needs_none(turn, name, wide, thick, taken):
    sheet = cut(b.Pos(0, 0, -thick / 2) * b.Box(40, 40, thick), *(holes(wide, -thick, 0) if wide != 4.0 else []))
    if wide == 4.0:                              # a blind hole for an insert, in a thicker part
        sheet = base(*holes(wide, -thick, 0))
    found = judge(asked(lid(*holes(5.5 if name == "M5" else 3.4, 0, 4)), sheet, name, turn), 4)
    text = " ".join(told(found))
    assert found["taken"] == taken and ("less than 3 turns of it" in text) == (taken == 0), text


def test_a_joint_thicker_than_screws_are_long_says_so():
    tall = [cut(b.Pos(0, 0, z) * b.Box(40, 40, 60), *holes(3.4, z - 30, z + 30)) for z in (30, -30)]
    found = judge(asked(*tall), 4)
    assert found["taken"] == 0 and "122.40 to go through a nut" in " ".join(told(found)) and "longer than the usual lengths, which end at 100" in " ".join(told(found))


@pytest.mark.parametrize("turn", TURNS[:2])
@pytest.mark.parametrize("name", ["M3", "M3x8", "M3x12"])
@pytest.mark.parametrize("above, below, deep, words", [
    (3.4, 3.4, 6, "has no thread, insert or nut: nothing holds the screw"),
    (2.5, 3.4, 6, "where the screw's head would have to be: nothing holds the screw"),
    (3.4, 2.5, 8, None),
    (3.4, 3.4, 10, None),
])
def test_it_is_the_same_joint_whichever_part_is_named_first(turn, name, above, below, deep, words):
    """No head goes to the bottom of a blind hole."""
    parts = lid(*holes(above, 0, 4)), base(*holes(below, -deep, 0))
    one, two = (judge(asked(*pair, name, turn), 4) for pair in (parts, parts[::-1]))
    assert one["taken"] == two["taken"] and (one["taken"] == 0 or not words), (told(one), told(two))
    for found, part in ((one, "B"), (two, "A")):
        assert not words or any(f"ends inside part {part}" in line and words in line for line in told(found)), told(found)


@pytest.mark.parametrize("turn", TURNS[:2])
@pytest.mark.parametrize("deep, taken", [(9, {12: 1, 10: 0, 16: 0}), (10, {12: 1, 10: 0, 16: 1}), (7.3, {12: 0, 10: 0})])
def test_a_nut_slid_into_a_slot_from_the_side_is_the_screw_s(turn, deep, taken):
    """4 of lid and 4.7 of the base over the slot, and the nut's 2.4: 11.1 at least; 13 to the bottom of the blind hole."""
    slot = b.Pos(8.4, 0, -6) * b.Box(23.4, 5.9, 2.6)
    parts = lid(bore(3.4, 0, 4)), base(bore(3.4, -deep, 0), slot)
    for pair, part in ((parts, "B"), (parts[::-1], "A")):
        for long, n in taken.items():
            found = judge(asked(*pair, f"M3x{long}", turn), 1)
            assert found["taken"] == n, (long, told(found))
        assert f"11.10 to go through a nut in the pocket of part {part} (8.70 clamped" in " ".join(told(asked(*pair, "M3", turn)))


def test_one_screw_may_be_asked_for_and_a_shallow_hole_names_one_length(capsys, pair):
    at, say = pair
    code, out, err = ran(capsys, at / "lid" / "lid.step", at / "base" / "base.step", "--mate", "lid", "--screw", "M3x10", "--screws", "1")
    assert "1 x M3x10: PASS" in out, out + err
    top = cut(b.Pos(0, 0, 2.5) * b.Box(40, 40, 5), *holes(3.4, 0, 5))
    assert told(asked(top, base(*holes(2.5, -3.5, 0))))[-1].endswith("of the usual lengths 8")


@pytest.mark.parametrize("turn", TURNS[:2])
@pytest.mark.parametrize("hole_mm, taken", [(0.0, 3), (-0.15, 1), (-0.45, 0)])
def test_screws_from_two_sides_in_a_long_part_with_a_slot(turn, hole_mm, taken):
    """An angle 160 long round a block's end: one screw down in a thread, one down through a slot to a nut, one from the end.
    Holes that print 0.15 small are too narrow for the threads, not for the nut's screw."""
    side = b.Pos(80, 0, -5) * b.Rot(0, 90, 0)
    angle = cut(b.Pos(2, 0, 2) * b.Box(164, 40, 4) + b.Pos(82, 0, -5) * b.Box(4, 40, 10), bore(3.4, 0, 4, -60), bore(3.4, 0, 4, 60),
                side * b.Cylinder(1.7, 10))
    block = cut(b.Pos(0, 0, -5) * b.Box(160, 40, 10), bore(2.5, -9, 0, -60), b.Pos(60.5, 0, -5) * b.extrude(b.SlotOverall(8, 3.4), 5, both=True),
                side * b.Cylinder(1.25, 16))
    for pair in ((angle, block), (block, angle)):
        found = judge(asked(*pair, "M3", turn, hole_mm=hole_mm), 3)
        assert found["taken"] == taken, told(found)
        assert taken < 3 or len({tuple(round(abs(x), 2) for x in p["axis"]) for p in found["places"]}) == 2


def slot(long, z0, z1, x=0.0, y=0.0, turn=0.0, wide=3.4):
    return b.Pos(x, y, z0) * b.Rot(0, 0, turn) * b.extrude(b.SlotOverall(long, wide), z1 - z0)


@pytest.mark.parametrize("turn", TURNS[:2])
@pytest.mark.parametrize("x, y, across, goes", [
    (0, 0, 90, True), (2, 2, 90, True), (2.4, 2.4, 90, True), (3, 3, 90, False), (2, 2, 60, True), (-2, 1, 30, False), (-2, 0.5, 30, True), (3, 3, 60, False),
    (1, 0.3, 0, True), (1, 0.5, 0, False),
])
def test_two_slots_give_way_to_each_other_along_both(turn, x, y, across, goes):
    """Each leaves the screw 0.2 to every side of a line 4.6 long: it goes where the lines cross, or come within 0.4."""
    parts = lid(slot(8, 0, 4)), base(slot(8, -10, 0, x, y, across))
    for pair in (parts, parts[::-1]):
        found = judge(asked(*pair, "M3x20", turn), 1)
        assert found["taken"] == goes, told(found)
        pin = [b.Pos(i / 10, j / 10, -3) * b.Cylinder(1.5, 16) for i in range(-25, 26) for j in range(-3, 4)] if turn == TURNS[0] and pair is parts and across else []
        assert not pin or goes == any(all((cut := p & part) is None or sum(s.volume for s in cut.solids()) < 1e-6 for part in parts) for p in pin)


def test_three_slots_that_cross_two_by_two_but_not_in_one_place_are_told():
    """Three middle lines round a triangle: any two cross, and no place is near all three."""
    fork = cut(b.Pos(0, 0, 2) * b.Box(40, 40, 4) + b.Pos(0, 0, -6) * b.Box(40, 40, 4) + b.Pos(19, 0, -2) * b.Box(2, 40, 12), slot(8, 0, 4, 0, -1), slot(8, -8, -4, 0.866, 0.5, -60))
    tongue = cut(b.Pos(-2, 0, -2) * b.Box(36, 40, 4), slot(8, -4, 0, -0.866, 0.5, 60))
    for pair in ((fork, tongue), (tongue, fork)):
        words = " ".join(told(asked(*pair, "M3")))
        assert "any two of the holes take the screw, all of them together don't: it lacks 0.80 of room" in words, words


def test_an_insert_s_hole_that_prints_small_still_holds_the_insert():
    found = asked(lid(bore(3.6, 0, 4)), base(bore(4.0, -8, 0)), hole_mm=-0.15)["places"][0]["says"]
    assert "where its insert begins in part B" in found[-1] and any("0.15 narrower as printed than an insert 4.6 wide" in w for w in found)


@pytest.mark.parametrize("turn", TURNS)
@pytest.mark.parametrize("swapped", [False, True])
def test_a_nuts_pocket_with_something_in_it_holds_no_screw(turn, swapped):
    """The head lies on the other part all the same: the pocket is where the nut was meant to be."""
    plate = cut(b.Pos(0, 0, 2) * b.Box(20, 20, 4), bore(3.4, 0, 4))
    under = cut(b.Pos(0, 0, -5) * b.Box(20, 20, 10), bore(3.4, -10, 0), six(5.7, -10, -7.5))
    pin = b.Pos(2.3, 0, -8.75) * b.Cylinder(0.2, 2.5)
    for shape, said in ((under, "through a nut in the pocket of part"), (under + pin, "something stands in the pocket of part")):
        pair = (shape, plate) if swapped else (plate, shape)
        words = " ".join(told(asked(*pair, "M3", turn)))
        assert said in words and ("no nut goes in, and nothing holds the screw" in words) is (shape is not under)
