"""A VoxelCAD that does not declare EXPORT_FRAME = "world" is refused before anything is built."""

import os

import pytest

from maceff_agentcad.engines import get_engine, list_engines

pytestmark = pytest.mark.skipif("voxelcad" not in list_engines() or not get_engine("voxelcad").available(),
                                reason="voxelcad backend not available")

CUBE = "from voxelcad import Cube\ndef build():\n    return Cube(size=[4, 4, 4]).translate([10, 20, 30])\n"


def _job(tmp_path, mode):
    src = tmp_path / "cube.py"
    src.write_text(CUBE)
    job = {"mode": mode, "source_path": str(src), "defines": {}, "result_path": str(tmp_path / "r.json"),
           "resolution": {"voxel_size": 0.5, "grid": 64, "warn_voxels": 0},
           "surface": {"method": "auto", "lowpass_cutoff": 0.25, "lowpass_order": 4, "mc_stride": 2,
                       "only_largest_component": False}}
    if mode == "export":
        job["export"] = {"output_path": str(tmp_path / "c.stl"), "fmt": "stl"}
    else:
        job["render"] = {"output_dir": str(tmp_path), "stem": "c", "image_size": 32, "views": [],
                         "color": "white", "background": "black"}
    return job


@pytest.mark.parametrize("mode", ["export", "render"])
@pytest.mark.parametrize("frame", ["missing", "centred", "grid", ""])
def test_a_voxelcad_not_declaring_world_is_refused_before_building(tmp_path, monkeypatch, mode, frame):
    import voxelcad
    from maceff_agentcad.engines import voxelcad_worker as worker
    if frame == "missing":
        monkeypatch.delattr(voxelcad, "EXPORT_FRAME")
    else:
        monkeypatch.setattr(voxelcad, "EXPORT_FRAME", frame, raising=False)
    built = []
    monkeypatch.setattr(worker, "_build_at_resolution", lambda *a, **k: built.append(1))
    job = _job(tmp_path, mode)
    import json
    (tmp_path / "job.json").write_text(json.dumps(job))
    assert worker.main([str(tmp_path / "job.json")]) == 0
    result = json.loads((tmp_path / "r.json").read_text())
    assert built == [] and not (tmp_path / "c.stl").exists()
    assert len(result["errors"]) == 1
    msg = result["errors"][0]
    assert "EXPORT_FRAME" in msg and ("no EXPORT_FRAME declared" in msg if frame == "missing" else repr(frame) in msg)
    assert "position" in msg and "https://github.com/cversek/voxelcad" in msg and "build_ext --inplace" in msg


def test_the_engine_reports_the_refusal_as_a_failed_run(tmp_path):
    patch = tmp_path / "patch"
    patch.mkdir()
    (patch / "sitecustomize.py").write_text("import voxelcad\nvoxelcad.EXPORT_FRAME = 'centred'\n")
    src = tmp_path / "cube.py"
    src.write_text(CUBE)
    old = os.environ.get("PYTHONPATH")
    os.environ["PYTHONPATH"] = str(patch) + os.pathsep + (old or "")
    try:
        result = get_engine("voxelcad", settings={"voxel_size": 0.5}).export(src, tmp_path / "c.stl")
    finally:
        if old is None:
            os.environ.pop("PYTHONPATH")
        else:
            os.environ["PYTHONPATH"] = old
    assert not result.success and any("EXPORT_FRAME" in e and "'centred'" in e for e in result.errors)
    assert not (tmp_path / "c.stl").exists()


def test_a_world_frame_export_still_records_a_zero_offset(tmp_path):
    """A new record says it measured the frame: mesh_offset is [0, 0, 0], not an absent key."""
    src = tmp_path / "cube.py"
    src.write_text(CUBE)
    result = get_engine("voxelcad", settings={"voxel_size": 0.5}).export(src, tmp_path / "c.stl")
    assert result.success, result.errors
    assert result.metadata["mesh_offset"] == [0.0, 0.0, 0.0]
