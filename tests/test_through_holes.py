"""The through holes of a part: counted in the mesh and by the kernel, and judged against the number the designer states."""
import numpy as np
import pytest

from maceff_agentcad.engines import get_engine
from maceff_agentcad.meshmeasure import count_through_holes, measure_stl, mesh_counts
from maceff_agentcad.report import feature_effect, rules_of


def _ring(n=8, m=5, first=0):
    """A closed tube of n x m squares, each two triangles: one way through."""
    at = lambda i, j: first + (i % n) * m + j % m
    return [t for i in range(n) for j in range(m)
            for t in ((at(i, j), at(i + 1, j), at(i + 1, j + 1)), (at(i, j), at(i + 1, j + 1), at(i, j + 1)))]


TETRA = [(0, 2, 1), (0, 1, 3), (1, 2, 3), (0, 3, 2)]


def _moved(tri, by):
    return [tuple(c + by for c in t) for t in tri]


@pytest.mark.parametrize("tri, holes", [
    ([], 0), (TETRA, 0), (_ring(), 1), (_ring() + _moved(TETRA, 40), 1), (_ring() + _ring(first=40), 2),
    (TETRA + [tuple({0: 0}.get(c, c + 3) for c in t) for t in TETRA], 0),       # two that touch at one point
    (TETRA[:3], None), (TETRA + TETRA, None),                                   # open; every edge shared by four
    (TETRA + [(0, 1, 1), (2, 2, 2)], 0),                                        # triangles welded to a line and a point
])
def test_through_holes_of_a_mesh(tri, holes):
    assert count_through_holes(np.array(tri, dtype=int).reshape(-1, 3)) == holes


def test_a_mesh_that_is_open_still_has_its_solids_counted():
    points = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1.0]])
    assert mesh_counts(points, np.array(TETRA[:3])) == {"solids": 1}


# --- the report ---------------------------------------------------------------

def _judge(holes, expected, **more):
    counts = {"solids": 1} if holes is None else {"solids": 1, "through_holes": holes}
    return feature_effect(None, {"volume": 1.0, "counts": counts}, expected_through_holes=expected, **more)


@pytest.mark.parametrize("holes, expected, says", [
    (4, None, None), (4, 4, None), (0, 0, None), (3, 4, "through holes 3 != expected 4"),
    (1, 0, "through holes 1 != expected 0"), (None, 4, "not counted"), (None, None, None)])
def test_the_stated_number_is_judged_and_no_number_is_no_judgment(holes, expected, says):
    rep = _judge(holes, expected, limits_from={"expected_through_holes": "project [engine] expected_through_holes"})
    found = [f for f in rep.findings if f.rule == "through_hole_count"]
    assert [says in f.message for f in found] == ([True] if says else [])
    assert all(f.layer == "project [engine] expected_through_holes" for f in found)


def test_the_tray_shows_the_change():
    rep = feature_effect({"volume": 2.0, "counts": {"solids": 1, "through_holes": 3}},
                         {"volume": 2.0, "counts": {"solids": 1, "through_holes": 4}}, source_changed=True)
    assert any(line.startswith("counts") and "through holes 4 (+1)" in line for line in rep.lines)
    assert rep.changed is True
    older = feature_effect({"volume": 2.0, "counts": {"solids": 1}}, {"volume": 2.0, "counts": {"solids": 1, "through_holes": 4}})
    assert any("through holes 4" in line and "through holes 4 (" not in line for line in older.lines)


@pytest.mark.parametrize("name", ["build123d", "openscad", "voxelcad"])
def test_every_engine_takes_the_setting_and_leaves_it_unset(name):
    assert rules_of(get_engine(name))["expected_through_holes"] is None
    assert rules_of(get_engine(name, settings={"expected_through_holes": 4}))["expected_through_holes"] == 4


# --- the engines --------------------------------------------------------------

SHAPES = {
    "a tube": ("Cylinder(5, 10) - Cylinder(3, 20)", 1),
    "a blind hole": ("Box(10, 10, 10) - Pos(0, 0, 3) * Cylinder(2, 8)", 0),
    "two holes that cross": ("Box(20, 20, 20) - Cylinder(3, 40) - Rot(90, 0, 0) * Cylinder(3, 40)", 3),
    "a hollow ball": ("Sphere(5) - Sphere(3)", 0),
    "a ball drilled aslant": ("Sphere(10) - Rot(20, 30, 0) * Cylinder(2, 40)", 1),
    "a cone": ("Cone(5, 0, 8)", 0),
    "a drilled post that touches two walls": ("Box(20, 20, 10) - Pos(0, 0, 2) * Box(16, 16, 10) + Pos(4, 4, 1) * "
                                              "(Cylinder(4, 8) - Cylinder(2, 8))", None),
    "a drilled torus": ("Torus(10, 3) - Pos(10, 0, 0) * Cylinder(1, 20)", 2),
    "two bodies": ("Compound([Box(1, 1, 1), Pos(9, 0, 0) * (Cylinder(3, 2) - Cylinder(1, 9))])", 1),
}


def test_the_kernels_count_is_the_meshs(tmp_path):
    b3d = pytest.importorskip("build123d")
    from maceff_agentcad.engines.build123d_worker import _through_holes
    for name, (text, holes) in SHAPES.items():
        shape = eval(text, vars(b3d).copy())
        b3d.export_stl(shape, str(tmp_path / "part.stl"), 0.05, 0.3)
        assert (_through_holes(shape), measure_stl(tmp_path / "part.stl")["counts"].get("through_holes")) == (holes, holes), name
    assert _through_holes(b3d.Face.make_rect(2, 2)) is None


def test_a_hole_that_the_voxel_mesh_closes_is_missed_against_the_stated_number(tmp_path):
    engine = get_engine("voxelcad", settings={"voxel_size": 0.25, "expected_through_holes": 2})
    if not engine.available():
        pytest.skip("VoxelCAD is not installed")
    part = tmp_path / "part.py"
    for radius, holes in ((1.0, 2), (0.15, 1)):         # 8 voxels wide, and little more than one
        part.write_text("from voxelcad import Cube, Cylinder\ndef build():\n    return (Cube(8.0) - Cylinder(h=20, r=1.0).translate([2, 2, -5])"
                        f"\n            - Cylinder(h=20, r={radius}).translate([6, 6, -5]))\n")
        for result in (engine.render(part, tmp_path / "out", views=["iso"], image_size=64), engine.export(part, tmp_path / "part.stl")):
            assert result.success, result.errors
            assert result.metadata["counts"] == {"solids": 1, "through_holes": holes}
            rules = [f.rule for f in feature_effect(None, result.metadata, **rules_of(engine)).findings]
            assert ("through_hole_count" in rules) == (holes == 1)
