"""A twisted face turns about a line of its own: a loft whose sections rotated against each other, not a bent tube."""
import importlib.util
import math
from pathlib import Path

import pytest

b3d = pytest.importorskip("build123d")

from maceff_agentcad.engines.build123d_worker import _twisted_faces  # noqa: E402

SPRING = Path(__file__).resolve().parent.parent / "examples" / "compression_spring" / "source" / "compression_spring.py"


def turned(angle, height=20, side=10):
    return b3d.Solid.extrude_linear_with_rotation(b3d.Rectangle(side, side).face(), (0, 0, 0), (0, 0, height), angle)


def loft(a, b, height=20):
    return b3d.loft([a, b3d.Plane.XY.offset(height) * b])


def tube():
    path = b3d.Spline((0, 0, 0), (10, 5, 8), (25, 0, 12), (30, 10, 30))
    return b3d.sweep(b3d.Plane(origin=path @ 0, z_dir=path % 0) * b3d.Circle(2), path=path)


def spring(**kw):
    spec = importlib.util.spec_from_file_location("compression_spring", SPRING)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.build(**kw)


@pytest.mark.parametrize("angle, faces", [(30, 0), (90, 4), (180, 4)])
def test_a_twisted_prism_is_told_with_its_angle(angle, faces):
    found = _twisted_faces(b3d, turned(angle))
    assert len(found) == faces
    if angle == 90:
        assert all(60 < d["max_turn_deg"] <= 90 and d["area_frac"] > 0.15 for d in found)


@pytest.mark.parametrize("part", [
    tube, spring, lambda: loft(b3d.Ellipse(12, 5), b3d.Ellipse(9, 6)), lambda: loft(b3d.RegularPolygon(10, 6), b3d.Circle(6)),
    lambda: loft(b3d.Rectangle(10, 10), b3d.Rectangle(8, 8)), lambda: loft(b3d.Rectangle(40, 10), b3d.Circle(10)),
    lambda: loft(b3d.Rectangle(40, 4), b3d.Circle(8), 80), lambda: loft(b3d.SlotOverall(30, 8), b3d.Circle(6), 15)],
    ids=["tube", "spring", "ellipses", "hexagon to circle", "square", "duct", "flat duct", "slot to circle"])
def test_a_face_that_only_bends_is_not_twisted(part):
    """In a duct from a rectangle to a circle the lines on the two halves of a side turn opposite ways (Bez)."""
    assert _twisted_faces(b3d, part()) == []


# --- the gallery's spring -------------------------------------------------------

@pytest.mark.parametrize("kw", [{}, dict(wire_d=1.0, coil_d=8.0, free_length=20.0, active=8.0), dict(closed=2.0, free_length=45.0)])
def test_the_spring_is_one_solid_of_its_length_on_two_flats(kw):
    part = spring(**kw)
    length, wire, coil = kw.get("free_length", 36.0), kw.get("wire_d", 2.0), kw.get("coil_d", 16.0)
    assert len(part.solids()) == 1 and part.is_valid
    ends = {round(f.center().Z, 3): f.area for f in part.faces() if f.geom_type == b3d.GeomType.PLANE and f.area > wire ** 2}
    assert set(ends) == {0.0, length}
    # Ground over more than half a turn of a wire whose flat is at most its diameter wide
    assert all(area > 0.5 * math.pi * coil * wire * 0.86 for area in ends.values())


def test_a_spring_with_no_room_for_its_turns_is_refused():
    with pytest.raises(ValueError, match="don't leave a gap"):
        spring(active=30.0)
