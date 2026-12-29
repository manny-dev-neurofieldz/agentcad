"""What VoxelCAD warns about reaches the person: the output of every command that builds the part, the iteration's
record and tray, and QC, which judges a mesh and cannot see what the mesh lost.

The first cases raise the warnings from the program itself, so they hold for every VoxelCAD; the ones on a real
thin wall need a VoxelCAD that compares its mesh with its voxels, and say so."""

import json
from pathlib import Path

import pytest

from maceff_agentcad import cli
from maceff_agentcad.engines import get_engine, list_engines

pytestmark = pytest.mark.skipif("voxelcad" not in list_engines() or not get_engine("voxelcad").available(),
                                reason="voxelcad backend not available")

SAYS = ("import warnings\n"
        "from voxelcad import Cube\n"
        "def build(size=6.0):\n"
        "    warnings.warn('the lid is a guess')\n"
        "    warnings.warn('old name', DeprecationWarning)\n"
        "    return Cube(size, center=True)\n")
#: a plate with a fin of one voxel at 0.2 mm, which marching cubes at stride 2 loses
FIN = ("from voxelcad import Cube\n"
       "def build(fin=0.2):\n"
       "    return Cube([20, 20, 2]) | Cube([fin, 20, 14]).translate([10, 0, 0])\n")


def _checks_its_mesh():
    import voxelcad
    return hasattr(voxelcad, "ThinWallWarning")


checked = pytest.mark.skipif("voxelcad" not in list_engines() or not get_engine("voxelcad").available()
                             or not _checks_its_mesh(), reason="this VoxelCAD does not check its mesh for lost walls")


def _project(root: Path, code: str, qc: str = "") -> tuple:
    proj = root / "designs" / "part"
    proj.mkdir(parents=True)
    (proj / "maceff-agentcad.toml").write_text(
        '[project]\nname = "part"\nengine = "voxelcad"\n[engine.voxelcad]\nvoxel_size = 0.2\n'
        f'[output]\nbase_dir = "{root}"\nsub_dir = "designs"\nimage_size = 64\ndefault_views = ["iso"]\n'
        f'[qc]\nprinter = "mk4"\n{qc}')
    source = root / "part.py"
    source.write_text(code)
    return proj, source


def _run(capsys, *argv):
    capsys.readouterr()
    try:
        code = cli.main(list(argv)) or 0
    except SystemExit as e:
        code = e.code
    said = capsys.readouterr()
    return code, said.out, said.err


def _iterated(root, capsys, code, qc=""):
    proj, source = _project(root, code, qc)
    _run(capsys, "session", "start", str(proj))
    status, out, err = _run(capsys, "session", "iterate", str(proj), str(source))
    assert status == 0, out + err
    return proj, out, err


# --- the worker keeps them ---------------------------------------------------------------------------------

@pytest.mark.parametrize("settings", [{"voxel_size": 0.5}, {"grid": 24}])
def test_a_warning_is_reported_once_with_its_line_however_often_the_source_is_run(tmp_path, settings):
    source = tmp_path / "says.py"
    source.write_text(SAYS)
    result = get_engine("voxelcad", settings=settings).export(source, tmp_path / "says.stl")
    assert result.success, result.errors
    assert result.warnings == ["the lid is a guess (line 4 of the program)"]     # no deprecation: not the user's matter
    assert result.metadata["build_warnings"] == [
        {"category": "UserWarning", "message": "the lid is a guess", "line": 4, "about": "build", "hint": ""}]


def test_a_program_that_silences_a_warning_is_heard(tmp_path):
    source = tmp_path / "quiet.py"
    source.write_text(SAYS.replace("def build", "warnings.simplefilter('ignore')\ndef build"))
    result = get_engine("voxelcad", settings={"voxel_size": 0.5}).export(source, tmp_path / "quiet.stl")
    assert result.success and result.warnings == [] and "build_warnings" not in result.metadata


def test_a_build_that_fails_still_reports_what_was_warned_before(tmp_path):
    source = tmp_path / "fails.py"
    source.write_text(SAYS.replace("    return Cube(size, center=True)", "    raise MemoryError('too many voxels')"))
    result = get_engine("voxelcad", settings={"voxel_size": 0.5}).export(source, tmp_path / "fails.stl")
    assert result.errors == ["MemoryError: too many voxels (fails.py line 6)"]
    assert result.warnings == ["the lid is a guess (line 4 of the program)"]


# --- the commands show them and the record keeps them -------------------------------------------------------

def test_iterate_prints_a_warning_once_and_records_it_with_the_iteration(tmp_path, capsys):
    proj, out, err = _iterated(tmp_path, capsys, SAYS)
    assert (out + err).count("the lid is a guess") == 1 and "warning: the lid is a guess" in err
    it = json.loads((proj / "_work" / "session.json").read_text())["iterations"][0]
    assert it["metadata"]["build_warnings"][0]["message"] == "the lid is a guess"
    assert any("the lid is a guess" in w for w in it["report"]["warnings"])
    assert [f["rule"] for f in it["judgments"]["findings"]] == ["build_warning"]


@pytest.mark.parametrize("flags", [(), ("--report",)])
def test_render_prints_a_warning_once(tmp_path, capsys, flags):
    _, source = _project(tmp_path, SAYS)
    code, out, err = _run(capsys, "render", str(source), "-e", "voxelcad", "-v", "iso", "-s", "64",
                          "-o", str(tmp_path / "r"), *flags)
    assert code == 0 and (out + err).count("the lid is a guess") == 1 and "the lid is a guess" in err


def test_a_failed_iteration_records_the_error(tmp_path, capsys):
    proj, source = _project(tmp_path, "def build():\n    raise MemoryError('use a larger voxel_size')\n")
    _run(capsys, "session", "start", str(proj))
    code, out, err = _run(capsys, "session", "iterate", str(proj), str(source))
    assert code == 1 and "MemoryError: use a larger voxel_size" in err
    it = json.loads((proj / "_work" / "session.json").read_text())["iterations"][0]
    assert "MemoryError: use a larger voxel_size" in json.dumps(it["metadata"])


# --- a wall the mesh lost -----------------------------------------------------------------------------------

@checked
def test_a_lost_wall_is_in_the_tray_and_a_qc_finding(tmp_path, capsys):
    proj, _, err = _iterated(tmp_path, capsys, FIN)
    assert "ThinWallWarning" in err and "mc_stride=1" in err and "[engine.voxelcad]" in err
    code, out, err = _run(capsys, "qc", str(proj), "--json")
    lost = [f for f in json.loads(out)["findings"] if f["rule"] == "mesh_complete"]
    assert len(lost) == 1 and lost[0]["severity"] == "warning" and "missing from the mesh" in lost[0]["sentence"]
    code, out, err = _run(capsys, "qc", str(proj))
    assert (out + err).count("missing from the mesh") == 1


@checked
def test_the_gate_can_hold_a_part_whose_mesh_lost_a_wall(tmp_path, capsys):
    proj, _, _ = _iterated(tmp_path, capsys, FIN, 'gate = true\nseverity = { mesh_complete = "error" }\n')
    code, out, err = _run(capsys, "session", "finalize", str(proj))
    assert code == 1 and "held by the QC gate" in out + err
    state = json.loads((proj / "_work" / "session.json").read_text())
    kept = state["iterations"][0]["metadata"]["export_facts"]["build_warnings"]
    assert kept[0]["category"] == "ThinWallWarning" and kept[0]["about"] == "mesh"
    # judged again from the record alone, with no new export
    code, out, _ = _run(capsys, "qc", str(proj))
    assert code == 1 and "ERROR: mesh_complete" in out


@checked
def test_a_program_accepts_a_lost_wall_with_a_reason(tmp_path, capsys):
    proj, _, _ = _iterated(tmp_path, capsys, FIN.replace(
        "def build(fin=0.2):\n", "from maceff_agentcad.annotate import suppress\ndef build(fin=0.2):\n"
        "    suppress('mesh_complete', why='the fin is a marker for the drawing')\n"))
    _, out, _ = _run(capsys, "qc", str(proj), "--json")
    report = json.loads(out)
    assert not [f for f in report["findings"] if f["rule"] == "mesh_complete"]
    assert report["suppressed"][0]["rule"] == "mesh_complete"


@checked
@pytest.mark.parametrize("accepted", [False, True])
def test_stage_says_that_the_staged_mesh_lost_a_wall_unless_the_program_accepts_it(tmp_path, capsys, accepted):
    code = FIN.replace("def build(fin=0.2):\n", "from maceff_agentcad.annotate import suppress\ndef build(fin=0.2):\n"
                       "    suppress('mesh_complete', why='a marker')\n") if accepted else FIN
    proj, _, _ = _iterated(tmp_path, capsys, code)
    _run(capsys, "session", "finalize", str(proj))
    status, out, err = _run(capsys, "stage", str(proj), "--target", "generic")
    assert status == 0, out + err
    assert ("warning: part: ThinWallWarning: Part of the solid is missing" in out) is not accepted


def test_a_mesh_with_nothing_missing_has_no_such_finding(tmp_path, capsys):
    proj, _, err = _iterated(tmp_path, capsys, FIN.replace("fin=0.2", "fin=2.0"))
    assert "Warning" not in err
    _, out, _ = _run(capsys, "qc", str(proj), "--json")
    assert not [f for f in json.loads(out)["findings"] if f["rule"] == "mesh_complete"]


def test_the_report_says_when_nobody_compared_the_mesh(tmp_path, capsys):
    """Without the check a lost wall leaves no finding, and the report read as if the mesh had been found whole."""
    proj, _, _ = _iterated(tmp_path, capsys, FIN)
    not_measured = json.loads(_run(capsys, "qc", str(proj), "--json")[1])["not_measured"]
    assert ("mesh_complete" in not_measured) is not _checks_its_mesh()
    _run(capsys, "session", "finalize", str(proj))                    # and from the record of the finalize export
    not_measured = json.loads(_run(capsys, "qc", str(proj), "--json")[1])["not_measured"]
    assert ("mesh_complete" in not_measured) is not _checks_its_mesh()


@pytest.mark.parametrize("resolution, checked, listed", [(0.2, False, True), (0.2, True, False), (None, False, False)])
def test_an_unchecked_mesh_is_listed_only_where_it_was_read_off_a_grid(tmp_path, resolution, checked, listed):
    from maceff_agentcad import qc
    from maceff_agentcad.config import find_project
    proj, _ = _project(tmp_path, FIN)
    cfg = find_project(proj)
    stl = tmp_path / "cube.stl"
    build123d = pytest.importorskip("build123d")
    build123d.export_stl(build123d.Box(10, 10, 10), str(stl))
    report = qc.run(cfg, stl, qc.settings(cfg), resolution_mm=resolution, mesh_checked=checked)
    assert ("mesh_complete" in report["not_measured"]) is listed


def test_accepting_a_lost_wall_takes_no_box():
    from maceff_agentcad import annotate
    with pytest.raises(ValueError, match="leave box out"):
        annotate.suppress("mesh_complete", why="a marker", box=(0, 0, 0, 1, 1, 1))


# --- the record and the output of a session ---------------------------------------------------------------------

@checked
def test_finalize_prints_a_lost_wall_once(tmp_path, capsys):
    proj, _, _ = _iterated(tmp_path, capsys, FIN)
    _, out, err = _run(capsys, "session", "finalize", str(proj))
    assert (out + err).count("missing from the mesh") == 1 and "QC warning: ThinWallWarning" in out


@checked
def test_finalize_without_the_rule_still_prints_a_lost_wall(tmp_path, capsys):
    proj, _, _ = _iterated(tmp_path, capsys, FIN, 'severity = { mesh_complete = "off" }\n')
    _, out, err = _run(capsys, "session", "finalize", str(proj))
    assert (out + err).count("missing from the mesh") == 1 and "v1 export: ThinWallWarning" in err


def test_a_tag_prints_what_its_export_warned_about(tmp_path, capsys):
    proj, _, _ = _iterated(tmp_path, capsys, SAYS)
    _, _, err = _run(capsys, "session", "tag", str(proj), "round1")
    assert err.count("the lid is a guess") == 1


@checked
def test_the_viewer_keeps_the_trays_word_when_there_is_no_export_to_judge(tmp_path, capsys):
    proj, _, _ = _iterated(tmp_path, capsys, FIN)
    config = proj / "maceff-agentcad.toml"
    config.write_text(config.read_text().replace("voxel_size = 0.2\n", "voxel_size = 0.2\nexport_timeout = 0.01\n"))
    _, _, err = _run(capsys, "session", "finalize", str(proj))
    assert "STL export failed" in err and "missing from the mesh" in (proj / "index.html").read_text()


def test_a_render_that_fails_after_the_measurement_is_on_record(tmp_path, capsys, monkeypatch):
    from maceff_agentcad.engine import RenderResult
    from maceff_agentcad.engines.voxelcad import VoxelCADEngine
    proj, source = _project(tmp_path, SAYS)
    _run(capsys, "session", "start", str(proj))
    monkeypatch.setattr(VoxelCADEngine, "render", lambda *a, **k: RenderResult(
        images={}, success=False, errors=["ValueError: no exact faces here"], warnings=[], render_time_ms=1.0,
        metadata={"volume": 8.0}))
    code, _, _ = _run(capsys, "session", "iterate", str(proj), str(source))
    it = json.loads((proj / "_work" / "session.json").read_text())["iterations"][0]
    assert code == 1 and any("no exact faces here" in w for w in it["report"]["warnings"])


def test_a_part_of_an_assembly_prints_the_warnings_its_tray_lacks(tmp_path, capsys, monkeypatch):
    from maceff_agentcad.engine import RenderResult
    from maceff_agentcad.engines.voxelcad import VoxelCADEngine
    proj, source = _project(tmp_path, SAYS)
    config = proj / "maceff-agentcad.toml"
    part = proj / "parts" / "lid"
    part.mkdir(parents=True)
    (part / "maceff-agentcad.toml").write_text(config.read_text().replace('name = "part"', 'name = "lid"')
                                               .replace(f'base_dir = "{tmp_path}"', f'base_dir = "{proj}"')
                                               .replace('sub_dir = "designs"', 'sub_dir = "parts"'))
    config.write_text(config.read_text().replace('name = "part"', 'name = "part"\nparts = ["parts/*"]'))
    for folder in (proj, part):
        _run(capsys, "session", "start", str(folder))
    monkeypatch.setattr(VoxelCADEngine, "render", lambda *a, **k: RenderResult(
        images={}, success=True, errors=[], warnings=["300 voxels, not 256"], render_time_ms=1.0, metadata={"volume": 8.0}))
    _, _, err = _run(capsys, "session", "iterate", str(proj), str(source), "--all")
    assert err.count("300 voxels, not 256") == 2                        # the part's and the project's


def test_the_box_of_an_older_record_is_not_compared():
    """An older agentcad recorded the box of the grid, so the step to the part's box is no change of the part."""
    from maceff_agentcad.report import feature_effect
    new = {"volume": 8.0, "bbox_size": [2.0, 2.0, 2.0], "surface": {"mc_stride": 2, "exact": False}}
    old = dict(new, bbox_size=[2.4, 2.4, 2.4], surface={"mc_stride": 2})
    rep = feature_effect(old, new, source_changed=True)
    assert "bbox_size" not in rep.deltas and rep.changed is False
    assert feature_effect(dict(new, bbox_size=[3.0, 2.0, 2.0]), new).deltas["bbox_size"] == [-1.0, 0.0, 0.0]
