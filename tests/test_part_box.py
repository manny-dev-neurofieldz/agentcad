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
    duct = b.loft([b.Rectangle(40, 40), b.Pos(0, 0, 30) * b.Circle(12)])
    for part, size in ((b.Box(1, 2, 3), (1, 2, 3)), (b.Rot(20, 30, 0) * b.Cylinder(5, 20), None), (ball, (25, 20, 30)),
                       (duct, (40, 40, 30))):
        bb = part.bounding_box()
        low, got, corrected = part_box(part)
        assert not corrected and got == pytest.approx([bb.size.X, bb.size.Y, bb.size.Z], abs=1e-12) and low == [bb.min.X, bb.min.Y, bb.min.Z]
        assert size is None or got == pytest.approx(size, abs=1e-3)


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
