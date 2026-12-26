"""``exact``: the mesh moved onto the shapes the part is made of, where the installed VoxelCAD can.

The record says which mesh it was, so a reader never takes the usual surface for the exact one; a VoxelCAD without
the option writes the usual mesh and says so."""

import inspect
import json

import pytest

from maceff_agentcad import cli
from maceff_agentcad.engines import get_engine, list_engines

pytestmark = pytest.mark.skipif("voxelcad" not in list_engines() or not get_engine("voxelcad").available(),
                                reason="voxelcad backend not available")

PLATE = ("from voxelcad import Cube, Cylinder\n"
         "def build():\n"
         "    return Cube([20, 12, 4]) - Cylinder(h=30, r=3, center=True).translate([10, 6, 0])\n")


def _can():
    from voxelcad import Cube
    return "exact" in inspect.signature(Cube(1).render_surface_mesh).parameters


def _top(path):
    """How far the points of the top face away from its edges are from z = 4."""
    import numpy as np
    from maceff_agentcad import qc
    points = qc.load_mesh(path).tri.reshape(-1, 3)
    x, y, z = points.T
    top = points[(z > 3.5) & (x > 1) & (x < 5) & (y > 1) & (y < 11)]
    return float(np.abs(top[:, 2] - 4.0).max())


@pytest.fixture
def plate(tmp_path):
    source = tmp_path / "plate.py"
    source.write_text(PLATE)
    (tmp_path / "maceff-agentcad.toml").write_text(
        '[project]\nname = "plate"\nengine = "voxelcad"\n[engine.voxelcad]\nvoxel_size = 0.4\n')
    return source


def test_the_default_is_the_usual_mesh_and_the_record_says_so(plate, tmp_path):
    result = get_engine("voxelcad", settings={"voxel_size": 0.4}).export(plate, tmp_path / "p.stl")
    assert result.success and result.metadata["surface"]["exact"] is False


def test_the_setting_gives_flat_faces_or_says_that_it_cannot(plate, tmp_path):
    engine = get_engine("voxelcad", settings={"voxel_size": 0.4, "exact": True})
    result = engine.export(plate, tmp_path / "p.stl")
    render = engine.render(plate, tmp_path / "r", views=["iso"], image_size=64)
    assert result.success and render.success, result.errors + render.errors
    for r in (result, render):
        assert r.metadata["surface"]["exact"] is _can()
        assert any("exact" in w and "ignored" in w for w in r.warnings) is not _can()
        assert ("build_warnings" in r.metadata) is not _can()
    if _can():
        assert _top(tmp_path / "p.stl") < 0.001 and result.metadata["surface"]["streaming"] is False


@pytest.mark.parametrize("command", ["export", "render"])
def test_the_flag_asks_for_it_without_a_change_to_the_project(plate, tmp_path, capsys, command):
    target = ["-o", str(tmp_path / "f.stl")] if command == "export" else ["-o", str(tmp_path / "f"), "-v", "iso", "-s", "64"]
    cli.main([command, str(plate), "--exact", *target])
    said = capsys.readouterr()
    assert ("--exact" in said.err and "ignored" in said.err) is not _can()
    if command == "render":
        assert f"'exact': {_can()}" in said.out
    elif _can():
        assert _top(tmp_path / "f.stl") < 0.001 and "exact faces" in said.out


def test_an_engine_without_the_setting_refuses_the_flag(tmp_path, capsys):
    source = tmp_path / "box.scad"
    source.write_text("cube(4);\n")
    if not get_engine("openscad").available():
        pytest.skip("openscad backend not available")
    with pytest.raises(SystemExit) as stop:
        cli.main(["export", str(source), "-e", "openscad", "--exact"])
    assert stop.value.code == 2 and "--exact" in capsys.readouterr().err


def test_qc_names_the_mesh_it_read(tmp_path, capsys):
    proj = tmp_path / "designs" / "plate"
    proj.mkdir(parents=True)
    (proj / "maceff-agentcad.toml").write_text(
        '[project]\nname = "plate"\nengine = "voxelcad"\n[engine.voxelcad]\nvoxel_size = 0.4\nexact = true\n'
        f'[output]\nbase_dir = "{tmp_path}"\nsub_dir = "designs"\nimage_size = 64\ndefault_views = ["iso"]\n')
    source = tmp_path / "plate.py"
    source.write_text(PLATE)
    cli.main(["session", "start", str(proj)])
    cli.main(["session", "iterate", str(proj), str(source)])
    cli.main(["session", "finalize", str(proj)])
    kept = json.loads((proj / "_work" / "session.json").read_text())["iterations"][0]["metadata"]["export_facts"]
    assert kept["surface"]["exact"] is _can()
    capsys.readouterr()
    cli.main(["qc", str(proj)])
    assert ("stride 2, exact faces)" in capsys.readouterr().out) is _can()
