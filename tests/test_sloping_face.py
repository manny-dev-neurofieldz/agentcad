"""A screw's head on a face that leans: it lies on one edge, and that is said."""

import math

import pytest

from maceff_agentcad import hardware, holes, screws
from maceff_agentcad.engines import get_engine, list_engines

pytestmark = pytest.mark.skipif("build123d" not in list_engines() or not get_engine("build123d").available(),
                                reason="build123d backend not available")
TURNS = [(0, 0, 0), (20, 35, 50)]


@pytest.fixture
def b():
    import build123d
    return build123d


def lid(b, name):
    plain = b.Box(20, 20, 10) - b.Cylinder(1.7, 10)

    def sloped(degrees):
        return b.Box(20, 20, 10) - b.Pos(0, 0, 2) * b.Rot(0, degrees, 0) * b.Pos(0, 0, 10) * b.Box(60, 60, 20) - b.Cylinder(1.7, 12)
    return {"plain": lambda: plain, "10": lambda: sloped(10), "3": lambda: sloped(3), "0.5": lambda: sloped(0.5),
            "pocket": lambda: sloped(10) - b.Pos(0, 0, 3) * b.Cylinder(3.25, 6),
            "step": lambda: plain - b.Pos(7, 0, 5) * b.Box(10, 30, 2), "edge": lambda: plain - b.Pos(12, 0, 0) * b.Box(20, 30, 20),
            "chamfer": lambda: plain - b.Pos(0, 0, 4.75) * b.Cone(1.7, 2.2, 0.5),
            "wall": lambda: plain + b.Pos(4, 0, 9) * b.Box(4, 20, 8)}[name]()


@pytest.mark.parametrize("turn", TURNS)
@pytest.mark.parametrize("name, lean", [("plain", 0), ("10", 10), ("3", 3), ("0.5", 0.5), ("step", None), ("edge", None), ("chamfer", 0), ("wall", None)])
def test_the_lean_of_a_face_is_measured(b, name, lean, turn):
    hole = next(h for h in holes.read_holes(b.Rot(*turn) * lid(b, name)) if h["what"] == "hole")
    up = sum(x * y for x, y in zip(hole["axis"], tuple((b.Rot(*turn) * b.Pos(0, 0, 1)).position))) > 0
    top, bottom = hole["leans"]()[::-1 if up else 1]
    assert top is None if lean is None else abs(top - lean) < 0.05
    assert bottom is None if name == "edge" else abs(bottom) < 0.05


@pytest.mark.parametrize("name, told", [("plain", False), ("10", True), ("3", True), ("0.5", False), ("pocket", False), ("chamfer", False)])
def test_a_head_on_a_leaning_face_is_told(b, name, told):
    says = " | ".join(hardware.in_part("M3", holes.read_holes(lid(b, name)))["holes"][0]["says"])
    assert ("at its +z end the face leans" in says) is told and "-z end the face" not in says
    if name == "10":
        across = min(hardware.TABLE["M3"][h][0] for h in ("socket", "button"))
        assert f"leans 10 degrees: a head lies on one edge, {across * math.tan(math.radians(10)):.2f} over the face" in says


@pytest.mark.parametrize("name, told", [("plain", False), ("10", True), ("pocket", False)])
def test_a_screw_through_two_parts_says_it_and_goes_through_all_the_same(b, name, told):
    base = b.Pos(0, 0, -10) * (b.Box(20, 20, 10) - b.Cylinder(1.25, 10))
    place, = screws.screws(lid(b, name), base, "M3")["places"]
    assert place["verdict"] == "through" and ("under the head, on part A, the face leans 10 degrees" in " ".join(place["says"])) is told
