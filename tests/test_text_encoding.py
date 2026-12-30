"""Text is read and written as UTF-8, whatever encoding the machine's own settings name."""
import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest

import maceff_agentcad
from maceff_agentcad import flex, mates, printers, sketches
from maceff_agentcad.cli import main
from maceff_agentcad.config import CONFIG_FILENAME, DESIGNS_ENV, ProjectConfig, list_projects
from maceff_agentcad.engines import build123d_worker, get_engine, voxelcad_worker
from maceff_agentcad.engines.subprocess_worker import run_worker
from maceff_agentcad.gcode import supports
from maceff_agentcad.output import DesignProject
from maceff_agentcad.textfile import FileError, NotUtf8, read_toml, read_utf8
from maceff_agentcad.viewer import generate_html, regenerate_from_project_dir

PACKAGE = Path(maceff_agentcad.__file__).parent
FILES_BY_MODE = {"open": (1, "r"), "fdopen": (1, "r"), "NamedTemporaryFile": (0, "w+b"), "TemporaryFile": (0, "w+b")}


def _unnamed(tree):
    """The calls that read or write text and name no encoding."""
    for call in (n for n in ast.walk(tree) if isinstance(n, ast.Call)):
        name = getattr(call.func, "attr", getattr(call.func, "id", ""))
        given = {k.arg: k.value for k in call.keywords}
        if "encoding" in given or ast.dump(call.func) == ast.dump(ast.parse("os.open", mode="eval").body):
            continue
        if name in ("read_text", "write_text"):
            yield call
        elif name in FILES_BY_MODE:
            at, default = FILES_BY_MODE[name]
            mode = given.get("mode", call.args[at] if len(call.args) > at else ast.Constant(default))
            if not (isinstance(mode, ast.Constant) and "b" in mode.value):
                yield call
        elif any(getattr(given.get(k), "value", None) is True for k in ("text", "universal_newlines")):
            yield call


@pytest.mark.parametrize("code, found", [
    ("p.read_text()", 1), ("p.write_text(t)", 1), ("open(p)", 1), ("open(p, 'w')", 1), ("open(p, mode=m)", 1),
    ("run(c, text=True)", 1), ("NamedTemporaryFile('w')", 1), ("open(p, 'rb')", 0), ("open(p, encoding='utf-8')", 0),
    ("NamedTemporaryFile()", 0), ("os.open(p, 0)", 0), ("run(c, capture_output=True)", 0), ("Entry(text=t)", 0),
])
def test_the_search_finds_the_calls_that_name_no_encoding(code, found):
    assert len(list(_unnamed(ast.parse(code)))) == found


def test_every_text_file_and_every_programs_text_is_read_and_written_with_a_named_encoding():
    unnamed = [f"{path.relative_to(PACKAGE)}:{call.lineno}" for path in sorted(PACKAGE.rglob("*.py"))
               for call in _unnamed(ast.parse(path.read_text(encoding="utf-8")))]
    assert not unnamed, f"name encoding=\"utf-8\" at {', '.join(unnamed)}"


@pytest.mark.skipif(not get_engine("openscad").available(), reason="openscad not available")
def test_a_session_keeps_a_source_with_other_letters_where_the_locale_is_ascii(tmp_path):
    source = tmp_path / "part.scad"
    source.write_text("// Bohrung \u00d8 5 mm\ncube(5);\n", encoding="utf-8")
    env = {**os.environ, "LC_ALL": "POSIX", "PYTHONUTF8": "0", "PYTHONCOERCECLOCALE": "0",
           DESIGNS_ENV: str(tmp_path / "designs"), "PYTHONPATH": os.pathsep.join([str(PACKAGE.parent), *sys.path[1:]])}
    env.pop("PYTHONIOENCODING", None)
    for argv in (["new-project", "part"], ["session", "start", "part"], ["session", "iterate", "part", str(source)],
                 ["session", "finalize", "part"]):
        run = "import sys; from maceff_agentcad.cli import main; sys.exit(main())"
        done = subprocess.run([sys.executable, "-c", run, *argv], capture_output=True, encoding="utf-8", errors="replace", env=env, cwd=tmp_path)
        assert done.returncode == 0, (argv, done.stderr)
    assert "Bohrung \u00d8" in (tmp_path / "designs" / "part" / "index.html").read_text(encoding="utf-8")


LATIN_1 = "// ring\n// Bohrung \u00d8\ncube(5);\n".encode("latin-1")


def test_a_file_in_another_encoding_is_named_with_its_line_and_what_to_do(tmp_path):
    path = tmp_path / "part.scad"
    path.write_bytes(LATIN_1)
    with pytest.raises(NotUtf8) as said:
        read_utf8(path)
    assert str(said.value) == f"{path}: line 2 is not UTF-8 text (byte 0xd8); save the file as UTF-8"
    path.write_bytes("a \u00d8\r\nb\rc\n".encode("utf-8"))
    assert read_utf8(path) == "a \u00d8\nb\nc\n"


@pytest.mark.parametrize("read, error", [
    (flex.load_spec, flex.SpecError), (sketches.load_dump, sketches.DumpError), (supports.load_placement, NotUtf8),
    (build123d_worker._execute, NotUtf8), (voxelcad_worker._execute, NotUtf8),
])
def test_each_reader_of_a_written_file_says_so(read, error, tmp_path):
    path = tmp_path / "written"
    path.write_bytes(LATIN_1)
    with pytest.raises(error, match="written: line 2 is not UTF-8 text"):
        read(str(path))


def test_session_iterate_names_the_file_without_a_traceback(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(DESIGNS_ENV, str(tmp_path / "designs"))
    source = tmp_path / "part.scad"
    source.write_bytes(LATIN_1)
    main(["new-project", "part"])
    monkeypatch.setattr("maceff_agentcad.engines.openscad.OpenSCADEngine.available", lambda self: True)
    main(["session", "start", "part"])
    capsys.readouterr()
    with pytest.raises(SystemExit) as end:
        main(["session", "iterate", "part", str(source)])
    assert end.value.code == 1
    assert capsys.readouterr().err == f"Error: {source}: line 2 is not UTF-8 text (byte 0xd8); save the file as UTF-8\n"


def test_an_old_version_in_another_encoding_is_still_shown(tmp_path):
    source = tmp_path / "v1.scad"
    source.write_bytes(LATIN_1)
    project = DesignProject("part")
    project.add_variant("v1", {}, source_path=source)
    assert "Bohrung \ufffd" in generate_html(project)
    copy = tmp_path / "part" / "source" / "part_v1.scad"
    copy.parent.mkdir(parents=True)
    copy.write_bytes(LATIN_1)
    assert "Bohrung \ufffd" in regenerate_from_project_dir(tmp_path / "part").read_text(encoding="utf-8")


def test_a_worker_is_asked_to_write_utf_8(monkeypatch):
    monkeypatch.setenv("PYTHONIOENCODING", "latin-1")
    seen = {}

    def run(cmd, **given):
        seen.update(given)
        return subprocess.CompletedProcess(cmd, 1, "", "no \u00d8")

    monkeypatch.setattr(subprocess, "run", run)
    assert run_worker("m", {}, 1, label="x")["errors"] == ["x worker produced no result (exit status 1): no \u00d8"]
    assert seen["env"]["PYTHONIOENCODING"] == seen["encoding"] == "utf-8"


def test_the_mark_an_editor_puts_before_the_text_is_no_text(tmp_path):
    path = tmp_path / "part.toml"
    path.write_bytes(b"\xef\xbb\xbfa = 1\n")
    assert read_toml(path) == {"a": 1}
    path.write_bytes(b"\xef\xbb\xbfa = 1\n# \xd8\n")
    with pytest.raises(NotUtf8, match=r"line 2 is not UTF-8 text \(byte 0xd8\)"):
        read_toml(path)


@pytest.mark.parametrize("content, said", [
    (b"[print\n", "cannot be read as TOML: "), ("# \u00d8\n".encode("latin-1"), "line 1 is not UTF-8 text")])
def test_a_toml_file_with_a_mistake_is_named_and_the_others_still_listed(content, said, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(DESIGNS_ENV, str(tmp_path))
    main(["new-project", "good"])
    main(["new-project", "bad"])
    bad = tmp_path / "bad" / CONFIG_FILENAME
    bad.write_bytes(content)
    capsys.readouterr()
    for read in (ProjectConfig.load, mates.read_table, printers._read_tables):
        with pytest.raises(FileError) as error:
            read(bad)
        assert str(error.value).startswith(f"{bad}: {said}")
    with pytest.raises(SystemExit) as end:
        main(["session", "start", "bad"])
    assert end.value.code == 1
    assert capsys.readouterr().err.startswith(f"Error: {bad}: {said}")
    assert [cfg.name for cfg in list_projects(tmp_path)] == ["good"]
    assert capsys.readouterr().err.startswith(f"Warning: {bad}: {said}")


def test_a_part_that_cannot_be_read_does_not_hide_the_other_parts(tmp_path, capsys):
    for folder, text in [("kit", 'parts = ["p*"]'), ("kit/p1", ""), ("kit/p2", "[print"), ("kit/p3", "")]:
        (tmp_path / folder).mkdir()
        (tmp_path / folder / CONFIG_FILENAME).write_text(f'[project]\nname = "{Path(folder).name}"\n{text}\n',
                                                         encoding="utf-8")
    assert [cfg.name for cfg in list_projects(tmp_path)] == ["kit", "p1", "p3"]
    assert capsys.readouterr().err.startswith(f"Warning: {tmp_path / 'kit' / 'p2' / CONFIG_FILENAME}: ")
    with pytest.raises(FileError):
        ProjectConfig.load(tmp_path / "kit" / CONFIG_FILENAME).part_projects()


def test_every_toml_file_is_read_through_the_one_function():
    """But the printer hosts' file: it is opened once, so that the mode checked is that of the file read."""
    readers = {str(p.relative_to(PACKAGE)) for p in PACKAGE.rglob("*.py")
               if "tomllib.load" in p.read_text(encoding="utf-8")}
    assert readers == {"textfile.py", "flex.py", str(Path("hosts", "credentials.py"))}


def test_a_project_file_that_may_not_be_read_is_left_out_of_the_list(tmp_path, monkeypatch, capsys):
    from maceff_agentcad import config
    for name in ("mine", "theirs"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "maceff-agentcad.toml").write_text(f'[project]\nname = "{name}"\n', encoding="utf-8")
    find = config.find_project

    def refused(folder, **kw):                                      # as a file without read permission does; root may read any
        if folder.name == "theirs":
            raise PermissionError(13, "Permission denied", str(folder / "maceff-agentcad.toml"))
        return find(folder)
    monkeypatch.setattr(config, "find_project", refused)
    assert [p.name for p in config.list_projects(tmp_path)] == ["mine"]
    said = capsys.readouterr().err
    assert "Permission denied" in said and "theirs" in said and "left out" in said
