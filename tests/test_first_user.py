"""What someone meets on the first walk from a new project to a staged part, mistakes included."""

import json
import zipfile

import pytest

from maceff_agentcad import cli, engines
from maceff_agentcad.report import feature_effect
from tests.test_session import BreakableEngine


def run(capsys, *argv):
    capsys.readouterr()
    try:
        rc = cli.main(list(argv)) or 0
    except SystemExit as e:
        rc = e.code or 0
    cap = capsys.readouterr()
    return rc, cap.out, cap.err


@pytest.fixture
def widget(tmp_path, monkeypatch, capsys):
    """A started project on an engine whose source fails when it says ``broken``; call it with sources to iterate."""
    monkeypatch.setitem(engines._REGISTRY, "fake", BreakableEngine)
    monkeypatch.setenv("MACEFF_AGENTCAD_DESIGNS_DIR", str(tmp_path / "designs"))
    assert run(capsys, "new-project", "widget", "-e", "fake")[0] == 0
    run(capsys, "session", "start", "widget")

    def iterate(*texts, define=None):
        for i, text in enumerate(texts):
            src = tmp_path / f"s{i}.fake"
            src.write_text(text + "\n")
            run(capsys, "session", "iterate", "widget", str(src), *(["-D", define] if define else []))
    iterate.dir = tmp_path / "designs" / "widget"
    return iterate


# --- finalize ---

def test_finalize_before_any_iteration_is_a_sentence_and_changes_nothing(widget, capsys):
    before = (widget.dir / "_work" / "session.json").read_text()
    rc, out, err = run(capsys, "session", "finalize", "widget")
    assert rc == 1 and "no iteration to finalize" in err and "session iterate widget" in err and "finalized." not in out
    assert (widget.dir / "_work" / "session.json").read_text() == before


def test_a_latest_iteration_that_did_not_build_is_not_finalized(widget, capsys):
    widget("volume = 10", "broken")
    rc, out, err = run(capsys, "session", "finalize", "widget")
    assert rc == 1 and "v2, the latest iteration, did not build" in err and "syntax error" in err
    assert "Session finalized" not in out and not (widget.dir / "exports" / "widget.print.json").exists()
    assert "Not finalized: v2" in (widget.dir / "index.html").read_text()
    assert not json.loads((widget.dir / "_work" / "session.json").read_text())["finalized"]


def test_the_way_back_it_names_works_and_keeps_the_overrides(widget, capsys):
    import shlex
    widget("volume = 10", define="color=red")
    widget("broken")
    err = run(capsys, "session", "finalize", "widget")[2]
    command = shlex.split(err.split("To go back to v1: ")[1].splitlines()[0])
    assert command[-2:] == ["-D", "color=red"]
    assert run(capsys, *command[1:])[0] == 0
    rc, out, err = run(capsys, "session", "finalize", "widget")
    assert rc == 0 and "Session finalized." in out
    assert "v2 left no part: no mesh in the viewer" in out and "could not be written" not in err
    manifest = json.loads((widget.dir / "exports" / "widget.print.json").read_text())
    assert (widget.dir / "exports" / manifest["stl_filename"]).is_file()
    assert "Not finalized" not in (widget.dir / "index.html").read_text()


def test_a_failed_iteration_is_built_again_only_when_every_export_is(widget, capsys, monkeypatch):
    built = []
    real = BreakableEngine.export
    monkeypatch.setattr(BreakableEngine, "export", lambda self, src, *a, **k: built.append(src.name) or real(self, src, *a, **k))
    widget("broken", "volume = 10")
    built.clear()
    run(capsys, "session", "finalize", "widget")
    assert built == ["widget_v2.fake"]
    built.clear()
    run(capsys, "session", "finalize", "widget", "--export-all")
    assert sorted(built) == ["widget_v1.fake", "widget_v2.fake"]


def test_a_part_that_did_not_build_is_named_and_the_rest_are_finalized(widget, capsys):
    widget("volume = 10")
    for name, text in (("good", "volume = 3"), ("bad", "broken")):
        folder = widget.dir / "parts" / name
        folder.mkdir(parents=True)
        (folder / "maceff-agentcad.toml").write_text(
            f'[project]\nname = "{name}"\nengine = "fake"\n[output]\nbase_dir = ".."\nsub_dir = "."\n')
        src = folder / f"{name}.fake"
        src.write_text(text + "\n")
        run(capsys, "session", "start", str(folder))
        run(capsys, "session", "iterate", str(folder), str(src))
    toml = widget.dir / "maceff-agentcad.toml"
    toml.write_text(toml.read_text().replace("[project]", '[project]\nparts = ["parts/good", "parts/bad"]', 1))
    rc, out, err = run(capsys, "session", "finalize", "widget", "--all")
    assert rc == 1 and "part good: finalized" in out and "part bad: finalized" not in out
    assert "part bad: Not finalized: v1" in err and "held back or failed: bad" in err


def test_status_says_which_iteration_failed_and_why_also_for_an_older_record(widget, capsys):
    widget("volume = 10", "broken")
    out = run(capsys, "session", "status", "widget")[1]
    assert "v1: [OK]" in out and "v2: [FAILED]" in out and "syntax error" in out
    record = widget.dir / "_work" / "session.json"
    data = json.loads(record.read_text())
    del data["iterations"][1]["metadata"]["failed"]
    record.write_text(json.dumps(data))
    assert "v2: [FAILED]" in run(capsys, "session", "status", "widget")[1]


@pytest.mark.parametrize("argv, code", [(("qc", "widget"), 2), (("poses", "widget"), 2),
                                        (("stage", "widget", "--target", "generic"), 2)])
def test_nothing_is_judged_or_staged_of_an_iteration_that_did_not_build(widget, capsys, argv, code):
    widget("volume = 10", "broken")
    rc, out, err = run(capsys, *argv)
    assert rc == code and "v2" in err and "0 error(s)" not in out and "finalize it first" not in err


def test_an_iteration_that_renders_and_makes_no_mesh_is_not_finalized_either(widget, capsys, monkeypatch):
    """A flat or empty OpenSCAD program: five pictures, no STL."""
    from maceff_agentcad.engine import ExportResult, RenderResult
    render = BreakableEngine.render
    monkeypatch.setattr(BreakableEngine, "render", lambda self, *a, **k: RenderResult(images=render(self, *a, **k).images))
    monkeypatch.setattr(BreakableEngine, "export", lambda self, src, out, fmt="stl", defines=None: ExportResult(
        format=fmt, success=False, errors=["not a 3D object"]))
    widget("flat")
    assert "v1: [NO PART]" in run(capsys, "session", "status", "widget")[1]
    rc, out, err = run(capsys, "session", "finalize", "widget")
    assert rc == 1 and "v1, the latest iteration, is flat or empty" in err and "not a 3D object" in err
    assert "To go back" not in err and not (widget.dir / "exports" / "widget.print.json").exists()
    rc, out, err = run(capsys, "qc", "widget")
    assert rc == 2 and "is flat or empty" in err and "0 error(s)" not in out


@pytest.mark.parametrize("why", ["stl export timed out", "No space left on device"])
def test_a_part_nobody_could_measure_is_not_called_flat_and_gets_another_try(widget, capsys, monkeypatch, why):
    from maceff_agentcad.engine import ExportResult, RenderResult
    render, export = BreakableEngine.render, BreakableEngine.export
    monkeypatch.setattr(BreakableEngine, "render", lambda self, *a, **k: RenderResult(images=render(self, *a, **k).images))
    monkeypatch.setattr(BreakableEngine, "export", lambda self, src, out, fmt="stl", defines=None: ExportResult(
        format=fmt, success=False, errors=[why]))
    widget("volume = 10")
    for argv, code in ((("session", "finalize", "widget"), 1), (("qc", "widget"), 2)):
        rc, out, err = run(capsys, *argv)
        assert rc == code and "could not be measured" in err and why in err and "flat" not in err, argv
        assert "To go back" not in err, "v1 is the version it just refused"
    assert not (widget.dir / "exports" / "widget.print.json").exists()
    monkeypatch.setattr(BreakableEngine, "export", export)                    # there is time, or room, now
    rc, out, err = run(capsys, "session", "finalize", "widget")
    assert rc == 0 and (widget.dir / "exports" / "widget_v1.stl").is_file(), err


def test_the_way_back_leads_past_every_part_nobody_could_measure(widget, capsys, monkeypatch):
    from maceff_agentcad.engine import ExportResult, RenderResult
    widget("volume = 10")
    render = BreakableEngine.render
    monkeypatch.setattr(BreakableEngine, "render", lambda self, *a, **k: RenderResult(images=render(self, *a, **k).images))
    monkeypatch.setattr(BreakableEngine, "export", lambda self, src, out, fmt="stl", defines=None: ExportResult(
        format=fmt, success=False, errors=["stl export timed out"]))
    widget("volume = 11", "volume = 12")
    err = run(capsys, "session", "finalize", "widget")[2]
    assert "v3, the latest iteration, could not be measured" in err and "To go back to v1: " in err
    assert "Finalize again to try the export once more, or iterate." in err and "Iterate again" not in err


def test_an_empty_part_whose_file_can_be_written_is_no_part_either(widget, capsys):
    """Cuts that took everything away: the engine writes an STL with nothing in it, and QC had no fault to find."""
    widget("volume = 0")
    rc, out, err = run(capsys, "session", "finalize", "widget")
    assert rc == 1 and "is flat or empty" in err and "its volume is 0" in err
    assert not list((widget.dir / "exports").iterdir())
    (widget.dir / "exports" / "widget_v1.stl").write_text("solid x\nendsolid x\n")       # as an earlier version wrote it
    assert run(capsys, "session", "finalize", "widget")[0] == 1
    for argv in (("qc", "widget"), ("poses", "widget"), ("stage", "widget", "--target", "generic")):
        rc, out, err = run(capsys, *argv)
        assert rc == 2 and "is flat or empty" in err and not out, argv


# --- a new project ---

@pytest.mark.parametrize("name", ["", ".", "..", "../up", "a/b", "/tmp/x"])
def test_a_project_name_is_one_folder_name(tmp_path, monkeypatch, capsys, name):
    monkeypatch.setenv("MACEFF_AGENTCAD_DESIGNS_DIR", str(tmp_path / "designs"))
    rc, _, err = run(capsys, "new-project", name)
    assert rc == 2 and "is not a project name" in err and not list(tmp_path.iterdir())


def test_an_engine_nobody_registered_makes_no_project(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MACEFF_AGENTCAD_DESIGNS_DIR", str(tmp_path / "designs"))
    rc, _, err = run(capsys, "new-project", "x", "-e", "solidworks")
    assert rc == 2 and "'solidworks'" in err and "openscad" in err and not list(tmp_path.iterdir())


def test_the_next_step_a_new_project_names_works_as_printed(tmp_path, monkeypatch, capsys):
    import shlex
    monkeypatch.setenv("MACEFF_AGENTCAD_DESIGNS_DIR", str(tmp_path / "designs"))
    for argv in (["my clip"], ["other", "-b", str(tmp_path / "else where")]):
        out = run(capsys, "new-project", *argv)[1]
        command = shlex.split(out.split("then `")[1].split("`")[0])
        assert run(capsys, *command[1:])[0] == 0, command


# --- small words ---

def test_a_flat_part_is_not_called_in_pieces():
    said = {n: " ".join(feature_effect(None, {"volume": n, "counts": {"solids": n}}, expected_solids=1).warnings) for n in (0, 2)}
    assert "nothing solid" in said[0] and "in pieces" not in said[0]
    assert "in pieces" in said[2] and "nothing solid" not in said[2]


def test_only_a_slicer_project_is_asked_for_its_overrides(tmp_path):
    from maceff_agentcad.targets.prusaslicer_3mf import is_plain
    plain, project, broken = (tmp_path / f"{n}.3mf" for n in ("plain", "project", "broken"))
    for path, names in ((plain, ["3D/3dmodel.model"]), (project, ["3D/3dmodel.model", "Metadata/Slic3r_PE.config"])):
        with zipfile.ZipFile(path, "w") as z:
            for n in names:
                z.writestr(n, "x")
    broken.write_bytes(b"not a zip")
    assert [is_plain(p) for p in (plain, project, broken)] == [True, False, False]


def test_a_missing_base_configuration_names_the_command_that_makes_one(monkeypatch):
    from maceff_agentcad.targets import TargetError, prusaslicer
    monkeypatch.setattr(prusaslicer, "user_base_config", lambda: None)
    with pytest.raises(TargetError, match="maceff_agentcad base-config"):
        prusaslicer.base_config_path({})


def test_openscad_says_a_mistake_once_however_many_views(tmp_path, monkeypatch):
    import subprocess
    from maceff_agentcad.engines.openscad import OpenSCADEngine
    engine = OpenSCADEngine()
    said = "ERROR: Parser error: line 1\nWARNING: Ignoring unknown module 'x'\n"
    monkeypatch.setattr(engine, "_run", lambda args, **k: subprocess.CompletedProcess(args, 1, "", said))
    result = engine.render(tmp_path / "p.scad", tmp_path / "r", views=["iso", "top", "front"])
    assert result.errors == ["ERROR: Parser error: line 1", "iso, top, front: render failed (exit 1)"]
    assert result.warnings == ["WARNING: Ignoring unknown module 'x'"] and not result.success


def test_what_is_not_a_voxelcad_model_is_named_as_that():
    from types import SimpleNamespace
    from maceff_agentcad.engines.voxelcad_worker import _harvest
    for namespace, said in (({"build": lambda: 3}, "build() returned int"), ({"build": lambda: None}, "build() returned None"),
                            ({"model": [1]}, "'model' is list")):
        with pytest.raises(TypeError) as e:
            _harvest(namespace, {}, [], report=True)
        assert str(e.value) == f"{said}, not a VoxelCAD model"
    model = SimpleNamespace(grid=None)
    assert _harvest({"model": model}, {}, [], report=True) is model
