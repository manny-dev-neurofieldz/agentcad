"""VoxelCAD engine: behaviour beyond the shared contract.

The contract cases in test_engine_contract.py cover render, export,
validation, overrides and settings through the registry. These tests pin
what is specific to a subprocess-hosted voxel engine: the resolution
settings actually reaching the model (a grid target by default, an explicit
voxel size when given), the oversize-grid warning, the timeout, and the
measured metadata (volume from the occupied count, solids from the mesh).
"""

import time
from pathlib import Path

import pytest

from maceff_agentcad.engines import get_engine, list_engines

pytestmark = pytest.mark.skipif("voxelcad" not in list_engines(), reason="voxelcad engine not registered")

CUBE = (
    "from voxelcad import Cube\n"
    "\n"
    "def build(size=10):\n"
    "    return Cube(size=size, center=True)\n"
)

TWO_CUBES = (
    "from voxelcad import Cube\n"
    "\n"
    "def build(size=4, gap=6):\n"
    "    a = Cube(size=size, center=True)\n"
    "    b = Cube(size=size, center=True).translate([size + gap, 0, 0])\n"
    "    return a | b\n"
)

MODEL_ONLY = (
    "from voxelcad import Sphere\n"
    "model = Sphere(r=5)\n"
)

HANG = "import time\ntime.sleep(60)\n"


@pytest.fixture
def engine():
    eng = get_engine("voxelcad")
    if not eng.available():
        pytest.skip("voxelcad backend not available")
    return eng


@pytest.fixture
def cube_source(tmp_path) -> Path:
    p = tmp_path / "cube.py"
    p.write_text(CUBE)
    return p


def test_capabilities(engine):
    assert engine.file_extension == ".py"
    assert engine.supported_export_formats == ("stl",)
    assert engine.syntax_language == "python"
    assert isinstance(engine.version(), str)
    for key in ("voxel_size", "grid", "warn_voxels", "timeout", "export_timeout"):
        assert key in engine.known_settings, key


def test_default_grid_target_sizes_the_model(engine, cube_source, tmp_path):
    """With no voxel_size given, the longest side of the model spans about `grid` voxels."""
    result = engine.export(cube_source, tmp_path / "cube.stl")
    assert result.success, result.errors
    md = result.metadata
    assert md["grid_target"] == 256
    longest = max(md["grid_resolution"])
    assert 250 <= longest <= 262, md["grid_resolution"]
    assert md["voxel_size"][0] == pytest.approx(10.0 / 256, rel=0.05)


def test_a_program_that_hands_the_voxel_size_on_to_a_small_shape_is_sized(engine, tmp_path):
    """The first pass reads the extent at voxels of 1 mm, and a VoxelCAD that refuses a voxel larger than the shape
    it is for refuses the 0.8 mm ball there; the pass is made again with finer voxels, and the part is built."""
    src = tmp_path / "dimple.py"
    src.write_text("from voxelcad import Cube, Sphere\n"
                   "import voxelcad.environment as ENV\n"
                   "def build(size=20.0):\n"
                   "    dimple = Sphere(r=0.4, voxel_size=ENV.voxel_size).translate([0, 0, size / 2])\n"
                   "    return Cube(size, center=True) - dimple\n")
    result = engine.export(src, tmp_path / "dimple.stl")
    assert result.success, result.errors
    assert result.metadata["voxel_size"][0] == pytest.approx(20.0 / 256, rel=0.05)
    assert result.metadata["volume"] == pytest.approx(8000.0, rel=0.03)


def test_a_program_that_is_wrong_at_every_voxel_size_reports_its_own_error(engine, tmp_path):
    src = tmp_path / "wrong.py"
    src.write_text("def build():\n    raise ValueError('voxel_size: no such thing here')\n")
    result = engine.export(src, tmp_path / "wrong.stl")
    assert not result.success and result.errors == ["ValueError: voxel_size: no such thing here (wrong.py line 2)"]


def test_explicit_voxel_size_is_applied_and_an_oversize_grid_warns(cube_source, tmp_path):
    eng = get_engine("voxelcad", settings={"voxel_size": 0.1, "warn_voxels": 100_000})
    if not eng.available():
        pytest.skip("voxelcad backend not available")
    result = engine_export = eng.export(cube_source, tmp_path / "cube.stl")
    assert result.success, result.errors
    res = result.metadata["grid_resolution"]
    assert all(98 <= r <= 102 for r in res), res
    assert any("voxels" in w and "0.1" in w for w in result.warnings), result.warnings
    del engine_export


def test_hanging_source_times_out_as_an_error_result(tmp_path):
    engine = get_engine("voxelcad", settings={"timeout": 2})
    if not engine.available():
        pytest.skip("voxelcad backend not available")
    src = tmp_path / "hang.py"
    src.write_text(HANG)
    t0 = time.monotonic()
    result = engine.render(src, tmp_path / "out", views=["iso"], image_size=64)
    elapsed = time.monotonic() - t0
    assert result.success is False
    assert any("timed out" in e for e in result.errors), result.errors
    assert elapsed < 15, elapsed


def test_override_changes_the_measured_volume(engine, cube_source, tmp_path):
    base = engine.export(cube_source, tmp_path / "a.stl")
    big = engine.export(cube_source, tmp_path / "b.stl", defines={"size": "20"})
    assert base.success and big.success, (base.errors, big.errors)
    assert base.metadata["volume"] == pytest.approx(1000.0, rel=0.03)
    assert big.metadata["volume"] == pytest.approx(8000.0, rel=0.03)
    assert base.metadata["counts"]["solids"] == 1
    assert base.metadata["bbox_size"] == pytest.approx([10.0, 10.0, 10.0], abs=0.2)


def test_the_box_is_the_parts_and_not_the_grids(tmp_path):
    """A tool that reaches out of the part makes the grid of some VoxelCADs larger, and others round it up; the box
    in the report is that of the part either way."""
    src = tmp_path / "plate.py"
    src.write_text("from voxelcad import Cube, Cylinder\n"
                   "def build():\n"
                   "    return Cube([20, 10, 3]) - Cylinder(h=30, r=2, center=True).translate([10, 5, 0])\n")
    result = get_engine("voxelcad", settings={"voxel_size": 0.25}).export(src, tmp_path / "plate.stl")
    assert result.success, result.errors
    assert result.metadata["bbox_size"] == pytest.approx([20, 10, 3], abs=0.26)
    assert result.metadata["bbox_min"] == pytest.approx([0, 0, 0], abs=0.13)
    low, high = zip(*result.metadata["bbox"])
    assert [b - a for a, b in zip(low, high)] == pytest.approx(result.metadata["bbox_size"])


def test_a_program_that_sets_its_own_voxels_is_said_to_set_the_grid(tmp_path):
    src = tmp_path / "own.py"
    src.write_text("from voxelcad import Cube\ndef build():\n    return Cube(10.0, voxel_size=0.1)\n")
    result = get_engine("voxelcad", settings={"grid": 40}).export(src, tmp_path / "own.stl")
    assert result.success, result.errors
    said = [w for w in result.warnings if "grid" in w]
    assert len(said) == 1 and "the program's own voxel_size" in said[0] and "grid = 40" in said[0], result.warnings


def test_two_separated_bodies_count_as_two_solids(engine, tmp_path):
    src = tmp_path / "two.py"
    src.write_text(TWO_CUBES)
    result = engine.export(src, tmp_path / "two.stl")
    assert result.success, result.errors
    assert result.metadata["counts"]["solids"] == 2
    assert result.metadata["volume"] == pytest.approx(2 * 64.0, rel=0.05)


#: a body, and beside it what the mesh drops, what the grid alone joins, or a hollow: (source, pieces on the grid, solids)
BODIES = {
    "a speck the filter smooths away": (
        "from voxelcad import Cube\ndef build():\n"
        "    return Cube(10.0) | Cube([0.3, 0.3, 0.3]).translate([13, 5, 5])\n", 2, 1),
    "a neck the mesh loses": (
        "from voxelcad import Cube\ndef build():\n"
        "    return Cube(5.0) | Cube(5.0).translate([10, 0, 0]) | Cube([7, 0.3, 0.3]).translate([4, 2.5, 2.5])\n", 1, 2),
    "a hollow": (
        "from voxelcad import Cube, Sphere\ndef build():\n"
        "    return Cube(10.0) - Sphere(r=3).translate([5, 5, 5])\n", 1, 1),
}


@pytest.mark.parametrize("method", ["fast_smooth", "cdt"])
@pytest.mark.parametrize("case", BODIES)
def test_the_solid_count_is_the_meshs_and_the_grids_pieces_stand_beside_it(tmp_path, case, method):
    text, pieces, solids = BODIES[case]
    src = tmp_path / "part.py"
    src.write_text(text)
    engine = get_engine("voxelcad", settings={"voxel_size": 0.25, "surface_method": method})
    drawn = engine.render(src, tmp_path / "out", views=["iso"], image_size=64)
    written = engine.export(src, tmp_path / "part.stl")
    for result in (drawn, written):
        assert result.success, result.errors
        assert (result.metadata["voxel_pieces"], result.metadata["counts"]["solids"]) == (pieces, solids)


def test_a_part_the_mesh_loses_whole_counts_no_solid_and_the_render_says_so(tmp_path):
    src = tmp_path / "speck.py"
    src.write_text("from voxelcad import Cube\ndef build():\n    return Cube([0.3, 0.3, 0.3])\n")
    engine = get_engine("voxelcad", settings={"voxel_size": 0.25})
    drawn = engine.render(src, tmp_path / "out", views=["iso"], image_size=64)
    assert not drawn.success and drawn.errors == ["the mesh is empty: nothing of the part is left to draw"]
    written = engine.export(src, tmp_path / "speck.stl")
    assert drawn.metadata["counts"] == written.metadata["counts"] == {"solids": 0, "through_holes": 0}


def test_module_level_model_is_harvested_and_overrides_are_reported(engine, tmp_path):
    src = tmp_path / "model.py"
    src.write_text(MODEL_ONLY)
    plain = engine.export(src, tmp_path / "m.stl")
    assert plain.success, plain.errors
    assert plain.metadata["volume"] == pytest.approx(4.0 / 3.0 * 3.14159265 * 125, rel=0.03)

    with_defines = engine.render(src, tmp_path / "out", views=["iso"], image_size=64,
                                 defines={"r": "9"})
    assert any("ignored" in w for w in with_defines.warnings), with_defines.warnings


def test_surface_pipeline_settings_reach_export_and_are_recorded(cube_source, tmp_path):
    """The export records which surface pipeline ran; the stride setting changes the triangle count;
    a render carries the same record, so the picture and the file come from one pipeline."""
    from maceff_agentcad.engines.voxelcad import VoxelCADEngine
    fine = VoxelCADEngine(settings={"grid": 64, "mc_stride": 1}).export(cube_source, tmp_path / "s1.stl")
    coarse = VoxelCADEngine(settings={"grid": 64, "mc_stride": 2}).export(cube_source, tmp_path / "s2.stl")
    assert fine.success and coarse.success, (fine.errors, coarse.errors)
    for r, stride in ((fine, 1), (coarse, 2)):
        rec = r.metadata["surface"]
        assert rec["mc_stride"] == stride and rec["method"] in ("fast_smooth", "cdt")
        assert rec["triangles"] == r.facet_count and rec["seconds"] >= 0
        assert rec["streaming"] == (rec["kernels"] and rec["method"] == "fast_smooth")
    assert fine.facet_count > 2 * coarse.facet_count
    render = VoxelCADEngine(settings={"grid": 64, "mc_stride": 2}).render(cube_source, tmp_path / "r", views=["iso"])
    assert render.success, render.errors
    assert render.metadata["surface"]["mc_stride"] == 2 and render.metadata["surface"]["triangles"] > 0
    cdt = VoxelCADEngine(settings={"grid": 64, "surface_method": "cdt"}).export(cube_source, tmp_path / "s3.stl")
    assert cdt.success and cdt.metadata["surface"]["method"] == "cdt" and cdt.metadata["surface"]["streaming"] is False
