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
    stl = session.project.exports_dir / "plate_v1.stl"
    before = stl.stat().st_mtime_ns
    session.finalize()
    assert stl.stat().st_mtime_ns > before and session.exports_rewritten == 1       # the file was written again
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
    from maceff_agentcad import qc
    mesh = qc.load_mesh(session.project.exports_dir / "plate_v1.stl")
    assert abs(mesh.lo.min() - 20.0) <= 0.4, "the world-frame mesh is where the program built the plate"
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


# --- the review's three edges -------------------------------------------------------------------------------

def _cli_project(root):
    """A started and iterated VoxelCAD project on disk, the plate program read from a file elsewhere."""
    from maceff_agentcad import cli
    proj = root / "designs" / "plate"
    proj.mkdir(parents=True)
    (proj / "maceff-agentcad.toml").write_text(
        '[project]\nname = "plate"\nengine = "voxelcad"\n[engine.voxelcad]\nvoxel_size = 0.1\nmc_stride = 2\n'
        f'[output]\nbase_dir = "{root}"\nsub_dir = "designs"\nimage_size = 64\ndefault_views = ["iso"]\n[qc]\nprinter = "mk4"\n')
    source = root / "elsewhere" / "plate.py"
    source.parent.mkdir()
    source.write_text(PLATE)
    cli.main(["session", "start", str(proj)])
    cli.main(["session", "iterate", str(proj), str(source)])
    return proj


def _forget_records(proj):
    """Make the session look like one an older release saved: no record of what its exports said."""
    import json
    state = proj / "_work" / "session.json"
    data = json.loads(state.read_text())
    for it in data["iterations"]:
        it["metadata"].pop("export_facts", None)
    state.write_text(json.dumps(data))


def test_an_unknown_export_frame_is_said_on_finalize_and_on_qc(tmp_path, monkeypatch, capsys):
    """The warning is in the export's result; finalize and qc print it, not only iterate.

    qc's exit status is not asserted on purpose: with EXPORT_FRAME faked as unknown, the mesh is read in the old
    frame, so where it lands, and whether the thin plate fails QC, depends on the frame the installed VoxelCAD
    really writes (an old-frame VoxelCAD: exit 1; a world-frame one, since cversek/voxelcad#11: shifted, a warning
    only). The warning is the behaviour under test."""
    from maceff_agentcad import cli
    proj = _cli_project(tmp_path / "p")
    patch = tmp_path / "patch"
    patch.mkdir()
    (patch / "sitecustomize.py").write_text("import voxelcad\nvoxelcad.EXPORT_FRAME = 'centred'\n")
    monkeypatch.setenv("PYTHONPATH", str(patch) + os.pathsep + os.environ.get("PYTHONPATH", ""))
    capsys.readouterr()
    try:
        cli.main(["session", "finalize", str(proj)])
    except SystemExit:
        pass
    err = capsys.readouterr().err
    assert "EXPORT_FRAME = 'centred'" in err, err
    (proj / "exports" / "plate_v1.stl").unlink()
    # Whether QC then fails the plate depends on which frame the installed VoxelCAD really writes: an old-frame
    # mesh read as old-frame is judged where it is, a world-frame mesh read as old-frame lands shifted. The warning
    # is what this test is about.
    try:
        cli.main(["qc", str(proj)])
    except SystemExit:
        pass
    assert "EXPORT_FRAME = 'centred'" in capsys.readouterr().err


def test_a_session_from_before_the_record_has_its_voxel_exports_written_again_and_says_so(tmp_path, capsys):
    from maceff_agentcad import cli
    proj = _cli_project(tmp_path / "p")
    cli.main(["session", "finalize", str(proj)])
    _forget_records(proj)
    capsys.readouterr()
    cli.main(["session", "finalize", str(proj)])
    out = capsys.readouterr().out
    assert "1 existing export(s) written again" in out and "frame" in out, out
    assert "existing exports reused" not in out


def test_an_engine_with_no_frame_keeps_its_existing_export(tmp_path):
    """OpenSCAD writes its mesh where the program built it: a session from before the record keeps its export."""
    from maceff_agentcad.engines import get_engine as get
    scad = get("openscad")
    if not scad.available():
        pytest.skip("OpenSCAD backend not available")
    cfg = ProjectConfig(output=OutputConfig(base_dir=tmp_path, sub_dir="designs", default_views=["iso"], image_size=64))
    cfg.qc = {}
    session = DesignSession("block", scad, config=cfg)
    session.iterate("cube([5, 5, 5]);\n")
    session.finalize()
    session.iterations[-1].metadata.pop("export_facts", None)
    stl = session.project.exports_dir / "block_v1.stl"
    before = stl.stat().st_mtime_ns
    session.finalize()
    assert stl.stat().st_mtime_ns == before and session.exports_rewritten == 0


def test_a_grid_engine_iteration_without_the_frame_keys_is_still_a_grid_engines(tmp_path):
    """The engine decides whether a mesh has a frame, not which keys its iteration happens to carry."""
    session, source = _session(tmp_path)
    session.iterate(source.read_text(), origin=source)
    session.finalize()
    md = session.iterations[-1].metadata
    for key in ("export_facts", "mesh_offset", "resolution_mm", "voxel_size"):
        md.pop(key, None)
    stl = session.project.exports_dir / "plate_v1.stl"
    before = stl.stat().st_mtime_ns
    session.finalize()
    assert stl.stat().st_mtime_ns > before and session.exports_rewritten == 1
    assert _plate_errors(session)                                 # judged by the new export's offset, not as exact


def test_when_the_export_cannot_be_made_again_the_mesh_is_not_judged_by_the_iteration(tmp_path):
    session, source = _session(tmp_path)
    session.iterate(source.read_text(), origin=source)
    session.finalize()
    del session.iterations[-1].metadata["export_facts"]
    export = session.engine.export

    def failing(*args, **kwargs):
        result = export(*args, **kwargs)
        result.success, result.errors = False, ["worker gone"]
        return result
    session.engine.export = failing
    session.finalize()
    nm = session.qc_report["not_measured"]
    assert "min_feature" in nm and "export" in nm["min_feature"] and "not judged" in nm["min_feature"], nm
    assert not _plate_errors(session)


def test_finalize_and_qc_read_an_empty_record_the_same_way():
    """An empty record is an exact mesh with no offset, for both; a record that is not a mapping is no record."""
    from maceff_agentcad import qc
    assert qc.judged_facts({"export_facts": {}}, True) == {}
    assert qc.judged_facts({"export_facts": "x"}, True) is None
    assert qc.judged_facts({"export_facts": {"resolution_mm_error": "boom"}}, False) is None
    assert qc.judged_facts({}, True) is None                              # a grid engine, no record: unknown
    assert qc.judged_facts({"mesh_offset": [1, 2, 3]}, True) is None
    assert qc.judged_facts({}, False) == {}                               # an engine with no frame: nothing to know
    assert qc.judged_facts({"export_facts": {"mesh_offset": [1, 2, 3]}}, True) == {"mesh_offset": [1, 2, 3]}


def _break_export(session):
    export = session.engine.export

    def failing(*args, **kwargs):
        result = export(*args, **kwargs)
        result.success, result.errors = False, ["worker gone"]
        return result
    session.engine.export = failing


def _gated(tmp_path, gate):
    session, source = _session(tmp_path)
    session.config.qc = {"gate": gate, "printer": "mk4"}
    session.iterate(source.read_text(), origin=source)
    session.finalize()
    del session.iterations[-1].metadata["export_facts"]
    _break_export(session)
    return session


def test_a_mesh_that_cannot_be_judged_holds_the_gate_like_an_error(tmp_path):
    session = _gated(tmp_path, True)
    session.finalize()
    assert session.qc_failed and "not judged" in session.project.banner
    assert not (session.project.exports_dir / "plate.print.json").exists()
    assert "not judged" in session.qc_report["not_judged"]


def test_with_the_gate_off_a_mesh_that_cannot_be_judged_is_said_not_held(tmp_path):
    session = _gated(tmp_path, False)
    session.finalize()
    assert not session.qc_failed and "not judged" in session.qc_report["not_judged"]


def test_finalize_and_qc_print_why_the_mesh_was_not_judged_and_qc_fails_on_the_gate(tmp_path, capsys):
    from maceff_agentcad import cli
    proj = _cli_project(tmp_path / "p")
    (proj / "maceff-agentcad.toml").write_text((proj / "maceff-agentcad.toml").read_text().replace(
        'printer = "mk4"', 'printer = "mk4"\ngate = true'))
    try:
        cli.main(["session", "finalize", str(proj)])
    except SystemExit:
        pass
    _forget_records(proj)
    import json
    data = json.loads((proj / "_work" / "session.json").read_text())
    Path(data["iterations"][-1]["source_path"]).write_text("this is not python (\n")
    capsys.readouterr()
    with pytest.raises(SystemExit) as held:
        cli.main(["session", "finalize", str(proj)])
    cap = capsys.readouterr()
    assert held.value.code == 1 and "not judged" in cap.out + cap.err and "Session finalized." not in cap.out
    with pytest.raises(SystemExit) as failed:
        cli.main(["qc", str(proj)])
    cap = capsys.readouterr()
    assert failed.value.code == 1 and "not judged" in cap.out + cap.err


def test_exports_are_counted_as_written_again_only_when_they_were(tmp_path):
    session = _gated(tmp_path, False)
    session.finalize()
    assert session.exports_rewritten == 0 and session.exports_unwritten == 1
