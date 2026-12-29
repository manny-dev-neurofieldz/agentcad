"""The box a build123d part is told to fill, on cut free-form faces, where the kernel's own is wrong."""

import importlib.util
from pathlib import Path

import pytest

from maceff_agentcad.engines import get_engine, list_engines

pytestmark = pytest.mark.skipif("build123d" not in list_engines() or not get_engine("build123d").available(),
                                reason="build123d backend not available")
SPRING = Path(__file__).parent.parent / "examples" / "compression_spring" / "source" / "compression_spring.py"


@pytest.mark.parametrize("grind", [0.4, 0.6, 0.75])
def test_a_ground_spring_is_as_long_and_as_wide_as_it_was_asked(grind):
    from maceff_agentcad.extent import part_box
    spec = importlib.util.spec_from_file_location("a_spring", SPRING)
    spring = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(spring)
    low, size, corrected = part_box(spring.build(grind=grind))
    assert size == pytest.approx([18, 18, 36], abs=0.03)
    assert low == pytest.approx([-9, -9, 0], abs=0.03) and corrected


def test_a_right_box_is_left_as_the_kernel_gives_it():
    import build123d as b
    from maceff_agentcad.extent import part_box
    ball = b.scale(b.Sphere(10), by=(2, 1, 1.5)) - b.Pos(15, 0, 0) * b.Box(20, 40, 40)      # a free-form face, cut
    # some builds of OpenCASCADE 8 (8.0.1.2.0 on x86_64) have it 0.17 mm short of its round end, others have it right
    low, got, corrected = part_box(ball)
    assert got == pytest.approx((25, 20, 30), abs=1e-3) and corrected == (abs(ball.bounding_box().size.X - 25) > 1e-3)
    duct = b.loft([b.Rectangle(40, 40), b.Pos(0, 0, 30) * b.Circle(12)])
    for part, size in ((b.Box(1, 2, 3), (1, 2, 3)), (b.Rot(20, 30, 0) * b.Cylinder(5, 20), None), (duct, (40, 40, 30))):
        bb = part.bounding_box()
        low, got, corrected = part_box(part)
        assert not corrected and got == pytest.approx([bb.size.X, bb.size.Y, bb.size.Z], abs=1e-12) and low == [bb.min.X, bb.min.Y, bb.min.Z]
        assert size is None or got == pytest.approx(size, abs=1e-3)


@pytest.mark.parametrize("turn", [(20, 35, 0), (50, 10, 0), (75, 40, 0), (10, 80, 0), (-35, 25, 0), (120, 30, 0)])
def test_a_ball_cut_askew_is_as_large_as_can_be_calculated(turn):
    """The kernel had one of 14.1 mm as 18.0 (Bez, on #158)."""
    import math
    import build123d as b
    from maceff_agentcad.extent import part_box
    r, at = 9.0, -3.0                                        # what lies below a plane 3 mm under the middle
    place = b.Rot(*turn)
    part = place * (b.Sphere(r) - b.Pos(0, 0, 20 + at) * b.Box(40, 40, 40))
    n = (place * b.Pos(0, 0, 1)).position
    low, size, _ = part_box(part)
    for i, up in enumerate((n.X, n.Y, n.Z)):
        # an end of the ball counts where it lies under the plane, else the rim of the cut reaches furthest there
        rim = math.sqrt(r * r - at * at) * math.sqrt(max(0.0, 1 - up * up))
        high = r if up * r <= at else at * up + rim
        least = -r if -up * r <= at else at * up - rim
        assert low[i] == pytest.approx(least, abs=0.02) and low[i] + size[i] == pytest.approx(high, abs=0.02)


def test_a_whole_ellipsoid_keeps_the_kernels_box():
    import build123d as b
    from maceff_agentcad.extent import part_box
    for half, turn in (((40, 3, 9), (20, 35, 50)), ((30, 1, 4), (60, 10, 5)), ((25, 12, 2), (5, 70, 33)), ((1, 40, 17), (45, 45, 45)),
                       ((11.99, 28.79, 2.3), (40, 25, 10)), *(((45, 40, 1.5), (7 * k, 11 * k, 5 * k)) for k in range(1, 13))):
        assert not part_box(b.Rot(*turn) * b.scale(b.Sphere(1), by=half))[2], (half, turn)


def test_a_face_the_kernel_cannot_mesh_leaves_the_kernels_box(monkeypatch):
    import build123d as b
    from maceff_agentcad.extent import part_box
    duct = b.loft([b.Rectangle(40, 40), b.Pos(0, 0, 30) * b.Circle(12)])

    def no_mesh(self, *a, **k):
        raise AttributeError("'NoneType' object has no attribute 'NbNodes'")
    monkeypatch.setattr(b.Compound, "tessellate", no_mesh)
    assert part_box(duct)[1] == pytest.approx([40, 40, 30]) and not part_box(duct)[2]


def test_measuring_leaves_no_mesh_on_the_part():
    import build123d as b
    from OCP.BRepTools import BRepTools
    from maceff_agentcad.extent import part_box
    duct = b.loft([b.Rectangle(40, 40), b.Pos(0, 0, 30) * b.Circle(12)])
    part_box(duct)
    assert not BRepTools.Triangulation_s(duct.wrapped, 1e6)


def test_a_wire_and_a_flat_face_have_a_box():
    import build123d as b
    from maceff_agentcad.extent import part_box
    assert part_box(b.Circle(4))[1] == pytest.approx([8, 8, 0], abs=1e-3)
    assert part_box(b.Spline((0, 0), (5, 3), (10, 0)))[1][0] == pytest.approx(10, abs=1e-3)
