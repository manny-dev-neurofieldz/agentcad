"""What an earlier session, an earlier mate or a damaged record leaves behind is not taken for the work at hand."""

import json
from pathlib import Path

import pytest

from maceff_agentcad import printers
from maceff_agentcad.fit import forget_fits
from maceff_agentcad.manifest import PrintManifest
from tests.gcode_fixtures import run_cli

HEAD = '[project]\nname = "%s"\nengine = "build123d"\n[output]\nbase_dir = "%s"\nsub_dir = "."\ndefault_views = ["iso"]\n'
BOX = "from build123d import *\npart = Box(%s, 10, 10)\n"


@pytest.fixture
def k(tmp_path, monkeypatch):
    monkeypatch.setenv("MACEFF_AGENTCAD_DESIGNS_DIR", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    folder = tmp_path / "k"
    folder.mkdir()
    (folder / "maceff-agentcad.toml").write_text(HEAD % ("k", ".."))
    return folder


def made(capsys, source, *sizes, start=()):
    """A session of k with a box of each size, finalized."""
    pytest.importorskip("build123d")
    assert run_cli(capsys, "session", "start", "k", *start)[0] == 0
    for size in sizes:
        source.write_text(BOX % size)
        assert run_cli(capsys, "session", "iterate", "k", source)[0] == 0
    return run_cli(capsys, "session", "finalize", "k")


def test_the_viewer_and_the_gallery_show_the_session_at_hand_after_a_new_start(k, tmp_path, capsys):
    rc, out, _ = made(capsys, tmp_path / "p.py", 11, 12, 13)
    assert rc == 0 and "k_v3.stl" in out
    assert made(capsys, tmp_path / "p.py", 20, start=("--force",))[0] == 0
    # the earlier session keeps its pictures and exports, which the new v1 would have replaced
    (archive,) = (k / "_work").glob("archive_*")
    assert {p.name for p in archive.glob("exports/*.stl")} == {"k_v1.stl", "k_v2.stl", "k_v3.stl"}
    assert (archive / "renders" / "k_v3_iso.png").is_file() and not (k / "exports" / "k_v3.stl").exists()
    # where files of one before it are there all the same, they are not shown
    for name in ("renders/k_v3_iso.png", "exports/k_v2.stl"):
        (k / name).write_bytes((archive / name).read_bytes())
    rc, _, err = run_cli(capsys, "viewer", "k")
    page = (k / "index.html").read_text()
    assert rc == 0 and "v2, v3 left out" in err and "v1 (latest)" in page and "v3 (latest)" not in page
    rc, _, err = run_cli(capsys, "gallery", "build", "-o", tmp_path / "site")
    card = (tmp_path / "site" / "index.html").read_text()
    assert rc == 0 and "k_v1_iso.png" in card and "k_v3_iso.png" not in card, err
    # a picture that went missing costs the viewer a picture, not the finalize
    record = json.loads((k / "_work" / "session.json").read_text())
    for picture in record["iterations"][0]["image_paths"].values():
        Path(picture).unlink()
    assert run_cli(capsys, "session", "reopen", "k")[0] == 0
    rc, _, err = run_cli(capsys, "session", "finalize", "k")
    assert rc == 0 and "is not there any more" in err, err


def test_an_earlier_sessions_mesh_is_neither_staged_nor_judged_for_the_new_part(k, tmp_path, capsys):
    source, out = tmp_path / "p.py", tmp_path / "out"
    assert made(capsys, source, 11)[0] == 0
    assert run_cli(capsys, "session", "start", "k", "--force", "--no-archive")[0] == 0
    source.write_text(BOX % 30)
    assert run_cli(capsys, "session", "iterate", "k", source)[0] == 0
    rc, _, err = run_cli(capsys, "stage", "k", "--target", "generic", "-o", out)
    assert rc == 2 and "finalize it first" in err and not out.exists(), err
    rc, text, _ = run_cli(capsys, "qc", "k", "--json")
    assert rc == 0 and Path(json.loads(text)["mesh"]).parent != k / "exports" and "30.0 x 10.0 x 10.0" in text
    assert run_cli(capsys, "session", "finalize", "k")[0] == 0
    assert run_cli(capsys, "stage", "k", "--target", "generic", "-o", out)[0] == 0


def test_an_iteration_that_failed_is_not_shown_with_an_earlier_ones_picture(k, tmp_path, capsys):
    assert made(capsys, tmp_path / "p.py", 11)[0] == 0
    assert run_cli(capsys, "session", "start", "k", "--force", "--no-archive")[0] == 0
    (tmp_path / "p.py").write_text("part = (")
    run_cli(capsys, "session", "iterate", "k", tmp_path / "p.py")
    assert (k / "renders" / "k_v1_iso.png").is_file() and (k / "exports" / "k_v1.stl").is_file()
    assert run_cli(capsys, "viewer", "k")[0] == 0 and "k_v1_iso.png" not in (k / "index.html").read_text()
    assert "k_v1.stl" not in (k / "index.html").read_text()
    assert run_cli(capsys, "gallery", "build", "-o", tmp_path / "site")[0] == 0
    assert "k_v1_iso.png" not in (tmp_path / "site" / "index.html").read_text()


@pytest.mark.parametrize("text", ["", '{"name": "k", "iter', "[]", '{"iterations": 3}'])
def test_a_damaged_session_record_is_named_with_the_way_on(k, tmp_path, capsys, text):
    record = k / "_work" / "session.json"
    record.parent.mkdir()
    record.write_text(text)
    for command in (("session", "status", "k"), ("session", "finalize", "k"), ("qc", "k"), ("stage", "k", "--target", "generic")):
        rc, _, err = run_cli(capsys, *command)
        assert rc and str(record) in err and "is no whole session record" in err and "--force" in err, (command, err)
    assert run_cli(capsys, "gallery", "build", "-o", tmp_path / "site")[0] == 0
    assert run_cli(capsys, "session", "start", "k", "--force")[0] == 0
    assert [p.read_text() for p in (k / "_work").glob("archive_*/session.json")] == [text]


def test_a_folder_for_a_program_and_a_session_of_no_iterations_are_refused(k, capsys):
    rc, _, err = run_cli(capsys, "session", "start", "k", "--max-iter", "0")
    assert rc == 2 and "at least 1 iteration" in err and not (k / "_work").exists()
    assert run_cli(capsys, "session", "start", "k")[0] == 0
    rc, _, err = run_cli(capsys, "session", "iterate", "k", k)
    assert rc == 1 and "is a folder: name the program in it" in err


def test_a_mesh_of_no_triangles_is_named(tmp_path, capsys):
    for name in ("a.stl", "b.stl"):
        (tmp_path / name).write_text("solid x\nendsolid x\n")
    rc, _, err = run_cli(capsys, "compare", tmp_path / "a.stl", tmp_path / "b.stl")
    assert rc and "a.stl: the mesh holds no triangles" in err, err


def _fit(mate, folder, *files):
    a, b = (str(folder / f) for f in files)
    return {"mate": mate, "a": a, "b": b, "verdict": "pass"}


def test_the_fit_of_a_mate_nobody_declares_any_more_is_dropped_and_no_other(tmp_path):
    asm, peg = tmp_path / "asm", tmp_path / "asm" / "parts" / "peg"
    for folder in (asm, peg):
        (folder / "exports").mkdir(parents=True)
    (peg / "maceff-agentcad.toml").write_text("[mates.own]\nnominal_mm = 0.2\n")
    session, other = ("parts/peg/_work/peg_v1.py", "_work/asm_v1.py"), tmp_path / "other"
    fits = [_fit("hol", asm, *session), _fit("hole", asm, *session), _fit("own", asm, *session),
            _fit("hol", asm, "parts/peg/source/peg.py", "source/asm.py"), _fit("hol", other, "a/_work/a.py", "b/_work/b.py"),
            {"mate": None, **{k: v for k, v in _fit("x", asm, *session).items() if k != "mate"}}]
    for folder in (asm, peg):
        PrintManifest(part_name=folder.name, project_name=folder.name, stl_filename="x.stl", fit=fits).save(
            folder / "exports" / f"{folder.name}.print.json")
    # an assembly above that has the same two parts keeps its mate
    (tmp_path / "maceff-agentcad.toml").write_text("[mates.hol]\nnominal_mm = 0.2\n")
    assert forget_fits(asm, {"hole"}, [peg]) == {}
    (tmp_path / "maceff-agentcad.toml").unlink()
    assert forget_fits(asm, {"hole"}, [peg]) == {"hol": 2}
    for folder in (asm, peg):
        assert PrintManifest.load(folder / "exports" / f"{folder.name}.print.json").fit == fits[1:]
    assert forget_fits(asm, {"hole"}, [peg]) == {}


@pytest.mark.parametrize("text, says", [
    ('[printer.my]\nprocess = "fdm"\n', "a printer is a table [printers.my]"),
    ('["my printer"]\nprocess = "fdm"\n', 'a printer is a table [printers."my printer"]'),
    ('[printers]\nprocess = "fdm"\n', "a printer is a table [printers.NAME], and process a line in it")])
def test_the_advice_for_the_printers_file_is_right_to_follow(k, tmp_path, capsys, text, says):
    path = printers.user_config_dir() / "printers.toml"
    path.parent.mkdir(parents=True)
    path.write_text(text)
    printers.registry()
    assert says in capsys.readouterr().err


def test_a_flat_part_is_no_ok_in_the_status(k, tmp_path, capsys):
    from maceff_agentcad.config import ProjectConfig
    from maceff_agentcad.engines import get_engine
    from maceff_agentcad.session import DesignSession, Iteration
    cfg = ProjectConfig.load(k / "maceff-agentcad.toml")
    session = DesignSession(name="k", engine=get_engine("build123d"), config=cfg)
    session.iterations.append(Iteration.from_dict({"number": 1, "timestamp": "2026-12-30T09:00:00", "metadata": {"volume": 0.0}, "image_paths": {"iso": "x.png"}}))
    assert "v1: [NO PART]" in session.summary() and "is flat or empty" in session.summary()


def test_a_pose_of_no_known_word_is_refused(k, capsys):
    (k / "maceff-agentcad.toml").write_text(HEAD % ("k", "..") + "[qc]\npose = { upp = [1, 0, 0] }\n")
    rc, _, err = run_cli(capsys, "qc", "k")
    assert rc == 2 and "[qc] pose states up, spin_deg or matrix, not upp" in err


def test_fixes_that_have_nothing_to_try_say_so(k, tmp_path, capsys):
    assert made(capsys, tmp_path / "p.py", 11)[0] == 0
    rc, _, err = run_cli(capsys, "qc", "k", "--fixes")
    assert rc == 0 and "nothing was tried" in err
    rc, _, err = run_cli(capsys, "qc", "k", "--fixes", "--max-runs", "0")
    assert rc == 2 and "--max-runs 0" in err


def test_a_render_that_ran_out_of_time_is_not_waited_for_twice(k, tmp_path, capsys, monkeypatch):
    from maceff_agentcad.engine import RenderResult
    from maceff_agentcad.engines.build123d import Build123dEngine
    monkeypatch.setattr(Build123dEngine, "render", lambda self, *a, **kw: RenderResult(
        success=False, images={}, errors=["build123d worker timed out after 15s"]))
    monkeypatch.setattr(Build123dEngine, "export", lambda self, *a, **kw: pytest.fail("the program was built again"))
    source = tmp_path / "p.py"
    source.write_text(BOX % 11)
    assert run_cli(capsys, "session", "start", "k")[0] == 0
    run_cli(capsys, "session", "iterate", "k", source)
    assert "timed out after 15s" in (k / "_work" / "session.json").read_text()
