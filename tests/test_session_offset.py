"""QC places the program's feature boxes against the mesh with the offset of the export that wrote that
mesh. A session iterated under one VoxelCAD frame and finalized under the other is judged by the
finalize export's offset, never by the iteration's: a stale offset slides the boxes off the part and a
0.3 mm plate's min_feature error disappears."""

import os
from pathlib import Path

import pytest

from maceff_agentcad import annotate
from maceff_agentcad.config import OutputConfig, ProjectConfig
from maceff_agentcad.engines import get_engine, list_engines
from maceff_agentcad.session import DesignSession

pytestmark = pytest.mark.skipif("voxelcad" not in list_engines() or not get_engine("voxelcad").available(),
                                reason="voxelcad backend not available")

PLATE = ("from maceff_agentcad.annotate import feature\n"
         "from voxelcad import Cube\n"
         "def build():\n"
         "    feature('plate', box=(20, 20, 20, 30, 30, 20.3), kind='wall')\n"
         "    return Cube(size=[10, 10, 0.3]).translate([20, 20, 20])\n")


@pytest.fixture(autouse=True)
def _clean_registry():
    annotate.reset()
    yield
    annotate.reset()


def _session(tmp_path):
    cfg = ProjectConfig(output=OutputConfig(base_dir=tmp_path, sub_dir="designs", default_views=["iso"], image_size=64))
    cfg.qc = {}
    source = tmp_path / "plate.py"
    source.write_text(PLATE)
    engine = get_engine("voxelcad", settings={"voxel_size": 0.1, "mc_stride": 2})
    return DesignSession("plate", engine, config=cfg), source


def _plate_errors(session):
    return [f for f in session.qc_report["findings"] if f["rule"] in ("min_feature", "min_wall") and f["severity"] == "error"]


def test_finalize_judges_by_the_offset_of_its_own_export_not_the_iterations(tmp_path):
    """The iteration's record carries the other frame's offset (zero); the export that wrote the STL says
    where the mesh really is. QC must use the export's."""
    session, source = _session(tmp_path)
    render = session.engine.render

    def stale_render(*args, **kwargs):
        result = render(*args, **kwargs)
        result.metadata["mesh_offset"] = [0.0, 0.0, 0.0] if result.metadata["mesh_offset"] != [0.0, 0.0, 0.0] \
            else list(result.metadata["bbox_min"])
        return result
    session.engine.render = stale_render
    session.iterate(source.read_text(), origin=source)
    session.engine.render = render
    session.finalize()
    assert _plate_errors(session), session.qc_report["findings"]
    assert session.qc_report["resolution"]["offset"] != session.iterations[-1].metadata["mesh_offset"]


def test_an_export_without_a_record_of_its_frame_is_made_again(tmp_path):
    """An export on disk that no record ties to an offset is not trusted: finalize writes it again."""
    session, source = _session(tmp_path)
    session.iterate(source.read_text(), origin=source)
    session.finalize()
    first = session.iterations[-1].metadata["export_facts"]
    assert "mesh_offset" in first
    del session.iterations[-1].metadata["export_facts"]
    session.finalize()
    assert session.iterations[-1].metadata["export_facts"]["mesh_offset"] == first["mesh_offset"]    # the record is back


def test_the_part_sits_at_the_same_place_under_either_frame(tmp_path):
    """mesh + mesh_offset is the part where the program built it, whichever frame the VoxelCAD writes."""
    import numpy as np
    from maceff_agentcad import qc
    source = tmp_path / "plate.py"
    source.write_text(PLATE)
    result = get_engine("voxelcad", settings={"voxel_size": 0.1, "mc_stride": 2}).export(source, tmp_path / "p.stl")
    assert result.success, result.errors
    mesh = qc.load_mesh(tmp_path / "p.stl")
    off = np.array(result.metadata.get("mesh_offset", [0, 0, 0]))
    assert np.abs(mesh.lo + off - (20, 20, 20)).max() <= 0.4
    assert np.abs(mesh.hi + off - (30, 30, 20.3)).max() <= 0.4


WORLD_SRC = os.environ.get("VOXELCAD_WORLD_SRC")


@pytest.mark.skipif(not WORLD_SRC or not Path(WORLD_SRC).is_dir(),
                    reason="set VOXELCAD_WORLD_SRC to a VoxelCAD source dir declaring EXPORT_FRAME = 'world'")
def test_iterated_under_the_old_frame_and_finalized_under_the_world_frame(tmp_path, monkeypatch):
    """Two real VoxelCADs: the installed one must write the old frame, the one named by the variable the new."""
    import subprocess
    import sys
    probe = "import voxelcad;print(getattr(voxelcad,'EXPORT_FRAME','grid'))"
    run = lambda path: subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True,
                                      env={**os.environ, "PYTHONPATH": path}).stdout.strip()
    old_path = os.environ.get("PYTHONPATH", "")
    if run(old_path) != "grid" or run(WORLD_SRC + os.pathsep + old_path) != "world":
        pytest.skip("need an installed old-frame VoxelCAD and a world-frame one at VOXELCAD_WORLD_SRC")
    session, source = _session(tmp_path)
    session.iterate(source.read_text(), origin=source)
    assert session.iterations[-1].metadata["mesh_offset"] != [0.0, 0.0, 0.0]
    monkeypatch.setenv("PYTHONPATH", WORLD_SRC + os.pathsep + old_path)
    session.finalize(export_all=True)
    assert session.qc_report["resolution"]["offset"] == [0.0, 0.0, 0.0]
    assert _plate_errors(session), session.qc_report["findings"]


def test_an_unknown_export_frame_is_the_old_frame_with_a_warning(monkeypatch):
    import voxelcad
    from maceff_agentcad.engines import voxelcad_worker as worker
    out = {"warnings": []}
    monkeypatch.setattr(voxelcad, "EXPORT_FRAME", "centred", raising=False)
    assert worker._mesh_in_world_frame(out) is False
    assert len(out["warnings"]) == 1 and "EXPORT_FRAME" in out["warnings"][0] and "'centred'" in out["warnings"][0]
    out = {"warnings": []}
    monkeypatch.setattr(voxelcad, "EXPORT_FRAME", "world", raising=False)
    assert worker._mesh_in_world_frame(out) is True and out["warnings"] == []
    monkeypatch.delattr(voxelcad, "EXPORT_FRAME")
    assert worker._mesh_in_world_frame(out) is False and out["warnings"] == []      # absent: the old frame, quietly
