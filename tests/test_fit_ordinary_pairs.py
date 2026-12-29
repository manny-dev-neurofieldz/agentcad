"""What fit says of ordinary pairs: a snap on its way in, a body swallowed by another, a gap of the contact distance."""

import pytest

from maceff_agentcad import cli, fit
from maceff_agentcad.engines import get_engine, list_engines

pytestmark = pytest.mark.skipif("build123d" not in list_engines() or not get_engine("build123d").available(),
                                reason="build123d backend not available")
HEAD = "from build123d import *\nM = (Align.CENTER, Align.CENTER, Align.MIN)\n"


def said(tmp_path, capsys, a, b, *args):
    for name, body in (("a", a), ("b", b)):
        (tmp_path / f"{name}.py").write_text(HEAD + f"result = {body}\n")
    code = 0
    try:
        cli.main(["fit", str(tmp_path / "a.py"), str(tmp_path / "b.py"), *args])
    except SystemExit as e:
        code = e.code or 0
    return code, capsys.readouterr().out


SOCKET = "Box(20, 20, 10, align=M) - Cylinder(4, 30) - Pos(0, 0, 4) * Cylinder(5, 3, align=M)"
SNAP = "Cylinder(3.9, 10, align=M) + Pos(0, 0, 4.2) * Cylinder(4.6, 2.6, align=M)"


def test_a_snap_overlaps_on_the_way_in_and_is_free_in_place(tmp_path, capsys):
    code, out = said(tmp_path, capsys, SOCKET, SNAP, "--sweep", "z", "--travel", "12")
    assert code == 0 and "insertion: overlaps at 4.8 to 1.2 mm out, 35.66 mm^3 at most, though it is free in place" in out


def test_a_pin_is_free_all_the_way_and_one_too_large_is_not(tmp_path, capsys):
    hole = "Box(20, 20, 10, align=M) - Cylinder(3.1, 30)"
    _, out = said(tmp_path, capsys, hole, "Cylinder(3, 10, align=M)", "--sweep", "z", "--travel", "10", "--sweep-steps", "5")
    assert "insertion: free at all 6 positions tried, 2 mm apart" in out
    code, out = said(tmp_path, capsys, hole, "Cylinder(3.2, 10, align=M)", "--sweep", "z", "--travel", "12", "--sweep-steps", "4")
    assert code == 1 and "overlaps at 9 to 0 mm out" in out and "and in place" in out


@pytest.mark.parametrize("rows, words", [
    ([{"offset_mm": 1, "interference_mm3": None, "unresolved": True}, {"offset_mm": 0, "interference_mm3": 0}], ""),
    ([{"offset_mm": 0, "interference_mm3": 0}], ""),
    ([{"offset_mm": 1, "interference_mm3": float("nan")}, {"offset_mm": 0, "interference_mm3": 0}], ""),     # a cut that failed
    ([{"offset_mm": 1, "interference_mm3": 2.0}, {"offset_mm": 0, "interference_mm3": 0}], "overlaps at 1 mm out, 2 mm^3 at most, though"),
])
def test_a_sweep_in_words(rows, words):
    assert fit.sweep_words(rows).startswith(words) and bool(fit.sweep_words(rows)) is bool(words)


def test_a_body_inside_anothers_material_has_no_clearance(tmp_path, capsys):
    code, out = said(tmp_path, capsys, "Box(30, 30, 30)", "Sphere(5)")
    assert code == 1 and "clearance 0 mm" in out
    code, out = said(tmp_path, capsys, "Box(30, 30, 30) - Box(20, 20, 20)", "Box(10, 10, 10)")
    assert code == 0 and "clearance 5 mm" in out


def test_a_gap_of_the_contact_distance_is_within_it_on_both_sides(tmp_path, capsys):
    """A key 0.05 mm clear on both sides: 0.05 rounds up on some points of its sides and down on others."""
    _, out = said(tmp_path, capsys, "Cylinder(10, 20) - Pos(10, 0, 0) * Box(8, 4.1, 30)", "Pos(9, 0, 0) * Box(5.8, 4, 20)")
    boxes = [line.split("box ")[1].split(", closest")[0] for line in out.splitlines() if "box (" in line]
    ends = [[float(v) for v in b.replace("(", "").replace(")", "").replace(" to ", ", ").split(", ")] for b in boxes]
    assert len(ends) == 2 and ends[0][0] == ends[1][0] and ends[0][3] == ends[1][3]
