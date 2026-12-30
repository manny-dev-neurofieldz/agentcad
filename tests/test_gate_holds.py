"""What the QC gate holds back is not staged, and a project file's value of the wrong kind is named, not guessed at."""

import json

import pytest

from maceff_agentcad.config import ProjectConfig, generate_config_template, list_projects
from maceff_agentcad.textfile import FileError
from tests.gcode_fixtures import run_cli

BRIDGE = "from build123d import *\npart = Box(40, 10, 20) - Pos(0, 0, -3) * Box(30, 10, 14)\n"
SOLID = "from build123d import *\npart = Box(40, 10, 20)\n"
HEAD = '[project]\nname = "k"\nengine = "build123d"\n[output]\nbase_dir = ".."\nsub_dir = "."\ndefault_views = ["iso"]\n'
GATE = '[print]\nsupports = false\n[qc]\ngate = true\nseverity = { max_bridge = "error" }\n'


@pytest.fixture
def k(tmp_path, monkeypatch):
    """A project k that asks for the gate, in a designs folder of its own."""
    monkeypatch.setenv("MACEFF_AGENTCAD_DESIGNS_DIR", str(tmp_path))
    folder = tmp_path / "k"
    folder.mkdir()
    (folder / "maceff-agentcad.toml").write_text(HEAD + GATE)
    return folder


def test_a_part_the_gate_holds_back_is_not_staged_until_a_finalize_passes(k, tmp_path, capsys):
    pytest.importorskip("build123d")
    source, out = tmp_path / "part.py", tmp_path / "out"
    source.write_text(BRIDGE)
    assert run_cli(capsys, "session", "start", "k")[0] == 0
    assert run_cli(capsys, "session", "iterate", "k", source)[0] == 0
    assert run_cli(capsys, "session", "finalize", "k")[0] == 1
    rc, _, err = run_cli(capsys, "stage", "k", "--target", "generic", "-o", out)
    assert rc == 2 and "k: the QC gate holds v1 back; nothing was staged" in err and "mm" in err and "finalize again" in err, err
    assert not out.exists()
    # nor by a job record that names the mesh where finalize left it, or a copy of it with the part's name
    job = tmp_path / "job"
    job.mkdir()
    (job / "copy.stl").write_bytes((k / "exports" / "k_v1.stl").read_bytes())
    for item in ('stl = "../k/exports/k_v1.stl"', 'part = "k"\nstl = "copy.stl"'):
        (job / "job.toml").write_text(f"[[item]]\n{item}\n")
        rc, _, err = run_cli(capsys, "stage", job, "--target", "generic", "-o", out)
        assert rc == 2 and "k: the QC gate holds v1 back" in err and not out.exists(), err
    source.write_text(SOLID)
    assert run_cli(capsys, "session", "iterate", "k", source)[0] == 0
    assert "finalize it first" in run_cli(capsys, "stage", "k", "--target", "generic", "-o", out)[2]
    assert run_cli(capsys, "session", "finalize", "k")[0] == 0
    rc, text, err = run_cli(capsys, "stage", "k", "--target", "generic", "-o", out)
    assert rc == 0 and "1 part(s)" in text, err
    (job / "job.toml").write_text('[[item]]\nstl = "../k/exports/k_v2.stl"\n[[item]]\nstl = "copy.stl"\n')      # a mesh nobody can place
    assert run_cli(capsys, "stage", job, "--target", "generic", "-o", tmp_path / "out2")[0] == 0


@pytest.mark.parametrize("text, says", [
    ('[print]\nsupports = "false"\n', "[print] supports is true or false, without quotes, not 'false'"),
    ('[print]\nsupports = 0\n', "[print] supports is true or false"),
    ('[print]\nlayer_height = -0.2\n', "[print] layer_height is a number over 0, not -0.2"),
    ('[print]\nlayer_height = nan\n', "[print] layer_height is a number over 0, not nan"),
    ('[print]\nlayer_height = "thin"\n', "[print] layer_height is a number over 0, not 'thin'"),
    ('[print]\ninfill_percent = 120\n', "[print] infill_percent is a number from 0 to 100, not 120"),
    ('[project]\nquantity = "two"\n', "[project] quantity is a whole number of at least 1, not 'two'"),
    ('[project]\nquantity = -2\n', "[project] quantity is a whole number of at least 1, not -2"),
    ('[project]\nquantity = 2.9\n', "[project] quantity is a whole number of at least 1, not 2.9"),
    ('[project]\nquantity = 0\n', "[project] quantity is a whole number of at least 1, not 0"),
    ('[project]\nquantity = true\n', "[project] quantity is a whole number of at least 1, not True"),
    ('[project]\nparts = [5]\n', "[project] parts is a list of texts, not [5]"),
    ('[output]\nbase_dir = 5\n', "[output] base_dir is text in quotes, not 5"),
    ('[output]\nviewer_embed_mb = "x"\n', "[output] viewer_embed_mb is a number of at least 0, not 'x'"),
    ('[output]\ndefault_views = ["isoo"]\n', "[output] default_views: 'isoo' is no view; there are iso,"),
    ('[output]\nimage_size = 5\n', "[output] image_size is a whole number of pixels from 16 to 16384, not 5"),
    ('[engine.voxelcad]\nexact = "false"\n', "[engine.voxelcad] exact is true or false, without quotes, not 'false'"),
    ('[engine.voxelcad]\nvoxel_size = "a"\n', "[engine.voxelcad] voxel_size is a number over 0, not 'a'"),
    ('[engine.build123d]\ntolerance = -1\n', "[engine.build123d] tolerance is a number over 0, not -1"),
    ('[engine.build123d]\ntimeout = 0\n', "[engine.build123d] timeout is a number over 0, not 0"),
    ('[engine.build123d]\nshading = "flatt"\n', """[engine.build123d] shading is "smooth" or "flat", not 'flatt'"""),
    ('[engine.build123d]\ncolor = [1, 2]\n', "[engine.build123d] color is a colour's name in quotes, or three or four numbers from 0 to 1, not [1, 2]"),
    ('print = 3\n', "print is a table, [print], not 3"), ('mates = 4\n', "mates is a table, [mates], not 4"),
    ('qc = 5\n', "qc is a table, [qc], not 5"), ('printers = 6\n', "printers is a table, [printers], not 6")])
def test_a_value_of_the_wrong_kind_is_named_with_its_file_and_key(tmp_path, text, says):
    path = tmp_path / "maceff-agentcad.toml"
    path.write_text(text)
    with pytest.raises(FileError) as e:
        ProjectConfig.load(path)
    assert str(e.value).startswith(f"{path}: ") and says in str(e.value)


def test_right_values_and_keys_of_ones_own_are_taken(tmp_path):
    path = tmp_path / "maceff-agentcad.toml"
    path.write_text('[project]\nparts = "parts/*"\nquantity = 3.0\nowner = 7\n[output]\ndefault_views = "iso"\nviewer_embed_mb = 0\n'
                    '[print]\nlayer_height = 1\ninfill_percent = 12.5\nsupports = true\nbrim = "none"\n[engine.mine]\ntolerance = "any"\n[engine.build123d]\nshading = "Flat"\ncolor = [0.2, 0.4, 0.9]\n')
    cfg = ProjectConfig.load(path)
    assert (cfg.parts, cfg.quantity, cfg.output.default_views) == (["parts/*"], 3, ["iso"])
    assert isinstance(cfg.quantity, int) and cfg.print.supports is True and cfg.print.layer_height == 1


@pytest.mark.parametrize("table, says", [
    ('gate = "false"', "[qc] gate is true or false, without quotes, not 'false'"),
    ("limits = { max_bridge_mm = nan }", "[qc] limits: max_bridge_mm is a number of at least 0, not nan"),
    ("limits = { min_wall_mm = -1 }", "[qc] limits: min_wall_mm is a number of at least 0, not -1")])
def test_a_gate_in_quotes_and_a_limit_that_is_none_are_refused(k, tmp_path, capsys, table, says):
    (k / "maceff-agentcad.toml").write_text(HEAD + f"[qc]\n{table}\n")
    (tmp_path / "part.stl").write_text("solid x\nendsolid x\n")
    rc, _, err = run_cli(capsys, "qc", "k")
    assert rc != 0 and says in err and "maceff-agentcad.toml" in err and "Traceback" not in err, err


def test_one_projects_wrong_value_leaves_the_others_alone(k, tmp_path, capsys):
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "maceff-agentcad.toml").write_text('[project]\nname = "bad"\nquantity = "two"\n')
    assert [c.name for c in list_projects(tmp_path)] == ["k"]
    assert "quantity is a whole number" in capsys.readouterr().err
    rc, text, err = run_cli(capsys, "gallery", "build", "-o", tmp_path / "site")
    assert rc == 0 and "1 project(s)" in text and "quantity is a whole number" in err, text + err


@pytest.mark.parametrize("name", ['say "hi" \\ back', "bs\\n1", '10" rack lid', "two\nlines\tand a tab", "\x01 \x7f"])
def test_a_name_with_quotes_makes_a_file_that_reads_back(tmp_path, name):
    path = tmp_path / "maceff-agentcad.toml"
    path.write_text(generate_config_template(name, name), encoding="utf-8")
    cfg = ProjectConfig.load(path)
    assert (cfg.name, cfg.description) == (name, name)


def test_a_session_started_with_a_view_that_never_was_goes_on_once_the_file_is_right(k, capsys):
    assert run_cli(capsys, "session", "start", "k")[0] == 0
    record = k / "_work" / "session.json"
    record.write_text(json.dumps({**json.loads(record.read_text()), "views": ["isoo"]}))
    from maceff_agentcad.engines import get_engine
    from maceff_agentcad.session import DesignSession
    cfg = ProjectConfig.load(k / "maceff-agentcad.toml")
    assert DesignSession.load_state("k", engine=get_engine("build123d"), config=cfg).views == ["iso"]


def test_a_gallery_shows_a_project_named_twice_once_and_says_where_there_is_none(k, tmp_path, capsys):
    rc, text, err = run_cli(capsys, "gallery", "build", "-o", tmp_path / "site", "--projects", k, k, tmp_path / "nothere")
    assert rc == 0 and "1 project(s)" in text and f"{tmp_path / 'nothere'}: no project there" in err, text + err
