"""Where two parts overlap and how deep: ordinary clashes whose depth is known by hand, turned any way."""

import json
import math

import pytest

from maceff_agentcad import cli, fit, overlaps
from maceff_agentcad.engines import get_engine, list_engines

pytestmark = pytest.mark.skipif("build123d" not in list_engines() or not get_engine("build123d").available(),
                                reason="build123d backend not available")


@pytest.fixture(scope="module")
def b3d():
    return fit._b3d()


def places(b3d, a, b, turned=True):
    where = b3d.Pos(31, -7, 12) * b3d.Rot(27, 41, 63) if turned else b3d.Pos(0, 0, 0)
    a, b = where * a, where * b
    volume, common = fit._shared(a, b)
    rows = overlaps.overlaps(a, b, common)
    assert sum(r["mm3"] for r in rows) == pytest.approx(volume, rel=1e-6)
    return rows, overlaps.swallowed(a, b, volume)


def test_a_peg_too_large_is_as_deep_as_its_radius_is_over(b3d):
    rows, inside = places(b3d, b3d.Box(40, 40, 10) - b3d.Cylinder(5, 10), b3d.Cylinder(5.05, 20))
    assert len(rows) == 1 and not inside and not rows[0]["to_middle"]
    assert rows[0]["depth_mm"] == pytest.approx(0.05, abs=0.001)


def test_a_ball_in_a_floor_is_deepest_at_its_lowest_point(b3d):
    rows, _ = places(b3d, b3d.Pos(0, 0, -5) * b3d.Box(40, 40, 10), b3d.Pos(0, 0, 4) * b3d.Sphere(5), turned=False)
    assert rows[0]["depth_mm"] == pytest.approx(1, abs=0.005)
    assert max(map(abs, rows[0]["deepest"][:2])) < 0.3


def test_two_balls_the_last_step_slides_along_the_round(b3d):
    rows, _ = places(b3d, b3d.Sphere(7), b3d.Pos(0, 9 - 0.31, 0) * b3d.Sphere(2))
    assert rows[0]["depth_mm"] == pytest.approx(0.31, abs=0.003)


def test_a_corner_goes_by_the_way_out_that_is_shortest(b3d):
    rows, _ = places(b3d, b3d.Box(10, 12, 14), b3d.Pos(10 - 0.6, 12 - 0.25, 14 - 1.5) * b3d.Box(10, 12, 14))
    assert rows[0]["depth_mm"] == pytest.approx(0.25, abs=0.003)


def test_an_end_past_the_middle_of_a_wall_is_as_deep_as_it_goes(b3d):
    """1.4 mm into a wall 2 mm thick: not the 1 mm to the middle of the wall."""
    rows, _ = places(b3d, b3d.Box(2, 30, 20), b3d.Pos(-11 + 1.4, 0, 0) * b3d.Box(20, 8, 8))
    assert rows[0]["depth_mm"] == pytest.approx(1.4, abs=0.01)
    assert rows[0]["part"] == "b" and not rows[0]["to_middle"]


def test_a_peg_through_solid_material_reaches_its_middle(b3d):
    rows, inside = places(b3d, b3d.Box(40, 40, 12), b3d.Cylinder(4, 30))
    assert rows[0]["to_middle"] and rows[0]["part"] == "b" and not inside
    assert rows[0]["depth_mm"] == pytest.approx(4, abs=0.05)
    rows, inside = places(b3d, b3d.Cylinder(4, 10), b3d.Box(40, 40, 40))
    assert inside == "a" and rows[0]["to_middle"] and rows[0]["part"] == "a"


def test_places_are_listed_apart_the_largest_first(b3d):
    plate = b3d.Box(60, 14, 6) - b3d.Compound([b3d.Pos(x, 0, 0) * b3d.Cylinder(3, 6) for x in (-20, 0, 20)])
    pegs = b3d.Compound([b3d.Pos(x, 0, 0) * b3d.Cylinder(r, 6) for x, r in ((-20, 3.1), (0, 2.9), (20, 3.3))])
    rows, _ = places(b3d, plate, pegs)
    assert [round(r["depth_mm"], 2) for r in rows] == [0.3, 0.1]


def test_the_command_says_the_places_and_records_them_all(tmp_path, capsys):
    (tmp_path / "a.py").write_text("from build123d import *\nresult = Box(120, 10, 5)\n")
    (tmp_path / "b.py").write_text("from build123d import *\nresult = GridLocations(12, 0, 9, 1) * Box(2, 12, 9)\n")
    with pytest.raises(SystemExit) as e:
        cli.main(["fit", str(tmp_path / "a.py"), str(tmp_path / "b.py"), "--contact-mm", "-1"])
    out = capsys.readouterr().out
    assert e.value.code == 1
    assert "overlap in 9 places:" in out and out.count("(to the middle of part B)") == overlaps.DEPTHS
    assert "and 3 smaller, 300 mm^3 together" in out
    res = fit.fit(tmp_path / "a.py", tmp_path / "b.py", contact_mm=None)
    assert len(res["overlaps"]) == 9 and "depth_mm" not in res["overlaps"][-1]
    json.dumps(res["overlaps"])
    record = fit.fit_record(res)
    assert record["overlap_places"] == 9 and math.isclose(record["overlaps"][0]["mm3"], 100, rel_tol=1e-6)


def test_a_pair_that_only_touches_has_no_places(tmp_path, capsys):
    (tmp_path / "a.py").write_text("from build123d import *\nresult = Box(20, 20, 20)\n")
    (tmp_path / "b.py").write_text("from build123d import *\nresult = Pos(20, 0, 0) * Box(20, 20, 20)\n")
    cli.main(["fit", str(tmp_path / "a.py"), str(tmp_path / "b.py")])
    assert "overlap in" not in capsys.readouterr().out
    assert overlaps.overlap_words([]) == []


def test_three_ends_in_the_words():
    row = {"mm3": 2.0, "min": [0, 0, 0], "max": [1, 1, 2], "depth_mm": 0.0004, "deepest": [0, -0.001, 1], "part": "a", "to_middle": False}
    head, line = overlaps.overlap_words([row], inside="b")
    assert head == "overlap in 1 place; all of part B is inside part A:"
    assert line == "  2 mm^3, 0.0004 mm deep at (0.00, 0.00, 1.00), box (0.00, 0.00, 0.00) to (1.00, 1.00, 2.00)"
