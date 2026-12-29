"""A source goes to the engine it is for: a Python program handed to OpenSCAD gave a syntax error per view."""
import pytest

from maceff_agentcad.engines import engines_of
from tests.gcode_fixtures import run_cli

BLOCK = "from build123d import *\ndef build(w=10.0):\n    return Box(w, 8, 6)\n"


@pytest.mark.parametrize("name,text,engines", [
    ("a.scad", "cube(5);", ["openscad"]),
    ("a.py", BLOCK, ["build123d"]),
    ("a.PY", "import build123d as bd\n", ["build123d"]),
    ("a.py", "def build():\n    from voxelcad.shapes import Sphere\n    return Sphere(5)\n", ["voxelcad"]),
    ("a.py", "import build123d, voxelcad\n", ["build123d", "voxelcad"]),
    ("a.py", "from helper import thing  # build123d\n", ["build123d", "voxelcad"]),
    ("a.py", "from .build123d import x\ndef build(:\n", ["build123d", "voxelcad"]),
    ("a.stl", "solid x", []), ("a", "", [])])
def test_the_engines_a_source_can_be_for(tmp_path, name, text, engines):
    source = tmp_path / name
    source.write_text(text)
    assert sorted(engines_of(source)) == engines


def _project(folder, engine):
    folder.mkdir(exist_ok=True)
    (folder / "maceff-agentcad.toml").write_text(f'[project]\nname = "{folder.name}"\nengine = "{engine}"\n')
    return folder


@pytest.mark.parametrize("engine", [None, "openscad"])
def test_a_loose_python_part_is_rendered_and_exported_by_build123d(tmp_path, capsys, engine):
    pytest.importorskip("build123d")
    folder = _project(tmp_path / "p", engine) if engine else tmp_path
    source = folder / "block.py"
    source.write_text(BLOCK)
    rc, out, err = run_cli(capsys, "render", source, "-v", "iso", "-s", "64", "-D", "w=12", "-o", tmp_path / "out")
    assert rc == 0 and "volume: 576" in out and (tmp_path / "out" / "block_iso.png").is_file(), out + err
    assert ("not the project's openscad" in err) == bool(engine), err
    rc, out, err = run_cli(capsys, "export", source, "-o", tmp_path / "block.step")
    assert rc == 0 and (tmp_path / "block.step").is_file(), out + err


@pytest.mark.parametrize("name,text,said", [
    ("x.stl", "solid x", "no engine reads x.stl; a source is a .py or .scad file"),
    ("x.py", "from helper import thing\n", "so its engine can't be told. Fix: name it with --engine")])
@pytest.mark.parametrize("command", ["render", "export"])
def test_a_source_whose_engine_cannot_be_told_is_refused_in_one_line(tmp_path, capsys, command, name, text, said):
    (tmp_path / name).write_text(text)
    rc, out, err = run_cli(capsys, command, tmp_path / name)
    assert rc == 2 and out == "" and said in err and err.count("\n") == 1, out + err
    assert [f.name for f in tmp_path.iterdir()] == [name]                       # no output folder left behind


def test_a_session_refuses_a_source_for_another_engine_before_it_records_anything(tmp_path, capsys, monkeypatch):
    """It was copied to NAME_v1.scad, failed on its first line in every view, and was kept as iteration v1."""
    monkeypatch.setenv("MACEFF_AGENTCAD_DESIGNS_DIR", str(tmp_path))
    rc, out, err = run_cli(capsys, "new-project", "part")
    assert rc in (0, None), out + err
    rc, out, err = run_cli(capsys, "session", "start", "part")
    assert rc in (0, None), out + err
    source = tmp_path / "block.py"
    source.write_text(BLOCK)
    rc, out, err = run_cli(capsys, "session", "iterate", "part", source)
    assert rc == 2 and "block.py is a source for build123d; this project's engine is openscad" in err, out + err
    assert 'Fix: set engine = "build123d" under [project] in' in err and "recorded" not in out
    assert not list(tmp_path.rglob("part_v1*"))


@pytest.mark.parametrize("size", ["0", "-5", "300x200", "99999"])
def test_an_image_size_that_is_none_is_a_usage_error(tmp_path, capsys, size):
    (tmp_path / "a.scad").write_text("cube(5);")
    rc, out, err = run_cli(capsys, "render", tmp_path / "a.scad", f"--size={size}")
    assert rc == 2 and "is not a size" in err, out + err
