"""The mates census: each void of a part with the member that occupies it, on a small assembly built here.

The plate has two square windows and a round bore; the pin plate carries two square pins through the windows; the
shaft goes through the bore; the decoy fits nothing. Members are build123d programs, placed as modelled."""
import json

import pytest

pytest.importorskip("build123d")

from maceff_agentcad import census  # noqa: E402
from tests.gcode_fixtures import run_cli  # noqa: E402

PLATE = '''from build123d import *

def build():
    plate = Box(60, 30, 4)
    for x in (-15, 15):
        plate -= Pos(x, 0, 0) * Box(6, 6, 10)
    plate -= Cylinder(3, 10)
    return plate
'''
PINS = '''from build123d import *

def build(pins=2):
    base = Pos(0, 0, -6) * Box(60, 30, 4)
    for x in (-15, 15)[:pins]:
        base += Pos(x, 0, -2) * Box(5.8, 5.8, 8)
    base -= Pos(0, 0, -6) * Cylinder(4, 10)
    return base
'''
SHAFT = '''from build123d import *

def build():
    return Pos(0, 0, 4) * Cylinder(2.9, 20)
'''
DECOY = '''from build123d import *

def build():
    return Cylinder(2.9, 8)
'''


@pytest.fixture
def assembly(tmp_path):
    for name, text in (("plate", PLATE), ("pins", PINS), ("shaft", SHAFT), ("decoy", DECOY)):
        (tmp_path / f"{name}.py").write_text(text)
    return tmp_path


def _rows(res):
    return {(f["kind"], round(f.get("centre", f.get("axis_point"))[0])): f for f in res["features"]}


def test_each_window_is_paired_with_its_pin_and_the_bore_with_the_shaft(assembly):
    res = census.census(assembly / "plate.py", [census.parse_slot(str(assembly / "pins.py")),
                                                census.parse_slot(str(assembly / "shaft.py"))])
    rows = _rows(res)
    assert rows[("window", -15)]["counterparts"][0]["member"] == "pins"
    assert rows[("window", 15)]["counterparts"][0]["member"] == "pins"
    assert rows[("window", -15)]["counterparts"][0]["clearance_mm"] == pytest.approx(0.1, abs=1e-3)
    assert rows[("bore", 0)]["counterparts"][0]["member"] == "shaft"
    assert all(m["interference_mm3"] == 0 for m in res["members"])


def test_a_window_whose_pin_is_gone_says_no_counterpart_found(assembly):
    res = census.census(assembly / "plate.py", [census.parse_slot(str(assembly / "pins.py") + "?pins=1")])
    rows = _rows(res)
    assert rows[("window", -15)]["verdict"] == "occupied"
    assert rows[("window", 15)]["verdict"] == "no counterpart found"
    assert rows[("bore", 0)]["verdict"] == "no counterpart found"


def test_a_member_nowhere_near_is_unposed_with_the_shared_axis_it_could_sit_on(assembly):
    res = census.census(assembly / "plate.py", [census.parse_slot(str(assembly / "decoy.py") + "@200,0,0")])
    decoy = res["members"][0]
    assert decoy["posed"] is False
    assert any("bore r 3" in c["part_feature"] and "boss r 2.9" in c["member_feature"] for c in decoy["candidates"])


def test_alternatives_for_one_slot_are_each_judged_and_an_overlap_is_interference(assembly):
    (assembly / "fat.py").write_text(SHAFT.replace("2.9", "3.2"))
    res = census.census(assembly / "plate.py", [census.parse_slot(f"{assembly / 'shaft.py'}|{assembly / 'fat.py'}")])
    by = {m["member"]: m for m in res["members"]}
    assert by["shaft"]["alternatives"] == 2 and by["shaft"]["interference_mm3"] == 0
    assert by["fat"]["interference_mm3"] > 0
    assert by["shaft"]["layer"]["overlaps"] and by["shaft"]["layer"]["axis"] == "z"


LID = '''from build123d import *

def build(gap=0.0):
    return Pos(0, 0, 2 + gap + 1) * Box(60, 30, 2)
'''
NOTCHED = '''from build123d import *

def build():
    plate = Box(60, 30, 4)
    plate -= Pos(0, 15, 0) * Cylinder(3, 10)                 # a half-round seat in the long edge
    corner = Pos(-30, -15, 0) * Box(10, 10, 10)               # a notch at a corner, its inner corner rounded
    plate -= corner
    return fillet(plate.edges().filter_by(Axis.Z).sort_by_distance(Vector(-25, -10, 0))[:1], 1)
'''


def test_a_lid_over_a_hole_is_beside_it_not_its_counterpart(assembly):
    (assembly / "lid.py").write_text(LID)
    res = census.census(assembly / "plate.py", [census.parse_slot(str(assembly / "lid.py"))])
    bore = _rows(res)[("bore", 0)]
    assert bore["verdict"] == "no counterpart found"                  # nothing is inside the bore
    assert bore["counterparts"] == []
    assert [(c["member"], c["clearance_mm"]) for c in bore["beside"]] == [("lid", pytest.approx(0, abs=1e-3))]


def test_a_lid_is_beside_by_its_gap_and_not_at_all_past_near(assembly):
    (assembly / "lid.py").write_text(LID)
    lifted = census.census(assembly / "plate.py", [census.parse_slot(str(assembly / "lid.py") + "?gap=0.5")])
    assert _rows(lifted)[("bore", 0)]["beside"][0]["clearance_mm"] == pytest.approx(0.5, abs=1e-3)
    far = census.census(assembly / "plate.py", [census.parse_slot(str(assembly / "lid.py") + "?gap=2")])
    assert _rows(far)[("bore", 0)]["beside"] == []


def test_clearance_is_to_the_feature_wall_not_to_a_lid_resting_on_the_part(assembly):
    (assembly / "capped.py").write_text(PINS.replace("    return base", "    base += Pos(0, 0, 3.01) * Box(60, 30, 2)\n"
                                                    "    return base"))
    res = census.census(assembly / "plate.py", [census.parse_slot(str(assembly / "capped.py"))])
    win = _rows(res)[("window", -15)]
    assert win["counterparts"][0]["clearance_mm"] == pytest.approx(0.1, abs=1e-3)   # the lid is 0.01 away


def test_outline_arcs_are_not_voids_and_a_half_round_seat_is(assembly):
    (assembly / "notched.py").write_text(NOTCHED)
    res = census.census(assembly / "notched.py", [census.parse_slot(str(assembly / "shaft.py") + "@0,15,0")])
    bores = [f for f in res["features"] if f["kind"] == "bore"]
    assert [round(f["radius"], 3) for f in bores] == [3.0] and bores[0]["arc_deg"] == pytest.approx(180, abs=1)
    assert bores[0]["counterparts"][0]["member"] == "shaft"
    assert res["outline_arcs"] >= 1


PINS_ALONG_Y = '''from build123d import *

def build():
    base = Pos(0, 0, -6) * Box(30, 60, 4)
    for y in (-15, 15):
        base += Pos(0, y, -2) * Box(5.8, 5.8, 8)
    return base
'''


def test_a_member_turned_by_its_spec_fills_the_windows_it_missed_as_modelled(assembly):
    """A STEP or program modelled in another orientation is posed by @DX,DY,DZ/RX,RY,RZ, with no wrapper program."""
    (assembly / "pins_y.py").write_text(PINS_ALONG_Y)
    as_modelled = census.census(assembly / "plate.py", [census.parse_slot(str(assembly / "pins_y.py"))])
    rows = _rows(as_modelled)
    assert not rows[("window", -15)]["counterparts"] and not rows[("window", 15)]["counterparts"]
    assert as_modelled["members"][0]["interference_mm3"] > 1
    turned = census.census(assembly / "plate.py", [census.parse_slot(str(assembly / "pins_y.py") + "@0,0,0/0,0,90")])
    rows = _rows(turned)
    for x in (-15, 15):
        assert rows[("window", x)]["counterparts"][0]["clearance_mm"] == pytest.approx(0.1, abs=1e-3)
    assert turned["members"][0]["interference_mm3"] == 0


def test_one_file_in_two_poses_is_named_by_its_pose(assembly):
    pins = str(assembly / "pins_y.py")
    (assembly / "pins_y.py").write_text(PINS_ALONG_Y)
    res = census.census(assembly / "plate.py", [census.parse_slot(f"{pins}@0,0,0/0,0,90|{pins}"),
                                                census.parse_slot(str(assembly / "shaft.py"))])
    assert [m["member"] for m in res["members"]] == ["pins_y@0,0,0/0,0,90", "pins_y", "shaft"]


def test_the_turns_apply_x_then_y_then_z_before_the_move(tmp_path):
    m = census.parse_member("a.step@1,2,3/90,0,180")
    assert m.offset == (1.0, 2.0, 3.0) and m.rotation == (90.0, 0.0, 180.0) and m.moved
    (tmp_path / "brick.py").write_text("from build123d import *\n\ndef build():\n    return Box(1, 2, 3)\n")
    bb = census._load(census.parse_member(str(tmp_path / "brick.py") + "@10,0,0/90,0,90")).bounding_box()
    # X first: 1 x 2 x 3 -> 1 x 3 x 2 -> 3 x 1 x 2 (Z first would give 2 x 3 x 1); then moved 10 along X
    assert (round(bb.size.X, 6), round(bb.size.Y, 6), round(bb.size.Z, 6)) == (3, 1, 2)
    assert round(bb.center().X, 6) == 10


@pytest.mark.parametrize("spec, said", [("", "no path"), ("a.py?k", "is not KEY=VAL"), ("a.py@1,2", "three numbers"),
                                        ("a.py@x,y,z", "DX,DY,DZ"), ("a.py@0,0,0/90,0", "three numbers, RX,RY,RZ"),
                                        ("a.py@0,0,0/a,b,c", "RX,RY,RZ in degrees")])
def test_a_malformed_member_is_refused_by_what_is_wrong(spec, said):
    with pytest.raises(ValueError, match=said):
        census.parse_member(spec)


def test_the_commands_print_the_census_and_refuse_by_flag(assembly, capsys):
    rc, out, err = run_cli(capsys, "probe", "mates", assembly / "plate.py", "--with", assembly / "shaft.py", "--json")
    assert rc == 0 and json.loads(out)["features"]
    rc, out, err = run_cli(capsys, "probe", "mates", assembly / "plate.py")
    assert rc == 2 and "--with" in err
    rc, out, err = run_cli(capsys, "probe", "mates", assembly / "plate.py", "--with", assembly / "shaft.py", "--near", "-1")
    assert rc == 2 and "--near" in err
    rc, out, err = run_cli(capsys, "probe", "datums", assembly / "plate.py")
    assert rc == 0 and "bore r 3" in out and out.count("window") == 2


SEATED = '''from build123d import *

def build(off=0.26):
    plate = Box(60, 30, 4)
    return plate - Pos(0, 15 + off, 0) * Cylinder(3, 10)      # a seat a little under a half round (about 170 deg)
'''
SLOTTED = '''from build123d import *

def build():
    plate = Box(60, 30, 4)
    return plate - extrude(SlotOverall(20, 6), amount=10, both=True)        # an obround slot, half-round ends
'''
PEG = '''from build123d import *

def build():
    return Pos(-7, 0, 0) * Cylinder(2.9, 8)                                # in one end of the slot
'''


def test_a_seat_a_little_under_a_half_round_is_still_a_seat(assembly):
    (assembly / "seated.py").write_text(SEATED)
    res = census.census(assembly / "seated.py", [census.parse_slot(str(assembly / "shaft.py") + "@0,15,0")])
    bores = [f for f in res["features"] if f["kind"] == "bore"]
    assert len(bores) == 1 and 160 < bores[0]["arc_deg"] < 178
    assert res["outline_arcs"] == 0


def test_an_obround_slot_is_one_window_and_its_round_ends_are_not_bores(assembly):
    (assembly / "slotted.py").write_text(SLOTTED)
    (assembly / "peg.py").write_text(PEG)
    res = census.census(assembly / "slotted.py", [census.parse_slot(str(assembly / "peg.py"))])
    kinds = [f["kind"] for f in res["features"]]
    assert kinds == ["window"], res["features"]
    assert res["features"][0]["counterparts"][0]["member"] == "peg"


def test_a_measurement_that_fails_is_reported_and_is_not_a_verdict(assembly, monkeypatch, capsys):
    real = census._common

    def broken(a, b, said=None, what=""):
        if said is not None and "pins" in what:
            return census._failed(said, what, RuntimeError("boolean failed"), 0.0)
        return real(a, b, said, what)
    monkeypatch.setattr(census, "_common", broken)
    res = census.census(assembly / "plate.py", [census.parse_slot(str(assembly / "pins.py"))])
    win = _rows(res)[("window", -15)]
    assert win["verdict"] == "not settled" and win["unmeasured"] == ["pins"]
    assert any("pins" in p and "boolean failed" in p for p in res["problems"])
    text = "\n".join(census.render_census(res))
    assert "not settled" in text and "boolean failed" in text and "no counterpart found" not in text


def test_a_census_with_nothing_failing_has_no_problems(assembly):
    res = census.census(assembly / "plate.py", [census.parse_slot(str(assembly / "pins.py"))])
    assert res["problems"] == [] and all(f["unmeasured"] == [] for f in res["features"])


def test_a_cylinder_whose_axis_cannot_be_read_is_reported_by_datums(assembly, monkeypatch):
    from build123d import Face
    real = Face.axis_of_rotation

    def broken(self):
        raise RuntimeError("no axis")
    monkeypatch.setattr(Face, "axis_of_rotation", property(broken))
    from maceff_agentcad import probe
    d = census.datums(probe.load_shape(assembly / "plate.py"))
    assert any("no axis" in p for p in d["problems"])
    assert any(line.startswith("measurement failed") for line in census.render_datums(d))
    monkeypatch.setattr(Face, "axis_of_rotation", real)


def test_an_interference_that_cannot_be_measured_is_not_read_as_none(assembly, monkeypatch):
    real = census._common

    def broken(a, b, said=None, what=""):
        if said is not None and "interference" in what:
            return census._failed(said, what, RuntimeError("boolean failed"), 0.0)
        return real(a, b, said, what)
    monkeypatch.setattr(census, "_common", broken)
    res = census.census(assembly / "plate.py", [census.parse_slot(str(assembly / "pins.py"))])
    (member,) = res["members"]
    assert member["interference_mm3"] is None
    text = "\n".join(census.render_census(res))
    assert "interference not measured" in text and "no interference" not in text


ROUNDED = '''from build123d import *

def build():
    plate = fillet(Box(40, 20, 4).edges().filter_by(Axis.Z), radius=2)
    return plate - Cylinder(3, 10)
'''


def test_datums_lists_whole_holes_and_counts_corner_rounds_as_outline(tmp_path, capsys):
    (tmp_path / "rounded.py").write_text(ROUNDED)
    from maceff_agentcad import probe
    d = census.datums(probe.load_shape(tmp_path / "rounded.py"))
    whole = [c for c in d["cylinders"] if not c["outline"]]
    assert [(c["kind"], c["radius"]) for c in whole] == [("bore", 3.0)]
    assert sum(c["outline"] for c in d["cylinders"]) == 4            # the four r 2 corners, each 90 deg
    rc, out, err = run_cli(capsys, "probe", "datums", tmp_path / "rounded.py")
    assert rc == 0 and "bore r 3" in out and "boss r 2" not in out and "4 round(s)" in out and "outline" in out


def test_datums_folds_a_slots_round_ends_into_the_window_as_the_census_does(assembly, capsys):
    (assembly / "slotted.py").write_text(SLOTTED)
    from maceff_agentcad import probe
    d = census.datums(probe.load_shape(assembly / "slotted.py"))
    ends = [c for c in d["cylinders"] if c.get("window_end")]
    assert len(ends) == 2 and all(not c["outline"] for c in ends)
    rc, out, err = run_cli(capsys, "probe", "datums", assembly / "slotted.py")
    assert rc == 0 and "bore r 3" not in out and out.count("window") >= 1 and "2 round end(s)" in out
