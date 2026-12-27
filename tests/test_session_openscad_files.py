"""An OpenSCAD iteration carries the files its source includes and uses, and one that is missing fails it."""

import os
import subprocess
import sys

import pytest

from maceff_agentcad import carried
from maceff_agentcad.config import DESIGNS_ENV, OutputConfig, ProjectConfig
from maceff_agentcad.engines import get_engine
from maceff_agentcad.engines.openscad import OpenSCADEngine
from maceff_agentcad.session import DesignSession, missing_file_note

needs_openscad = pytest.mark.skipif(not get_engine("openscad").available(), reason="openscad not available")
BLOCK = "module block(w) { cube([w, 5, 3]); }\n"


def _write(folder, **files):
    for name, text in files.items():
        path = folder / name.replace("__", "/")
        path = path.with_name(path.name + ".scad")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def _session(tmp_path):
    cfg = ProjectConfig(output=OutputConfig(base_dir=tmp_path, sub_dir="designs", default_views=["iso"], image_size=64))
    cfg.engine = "openscad"
    return DesignSession("part", get_engine("openscad"), config=cfg)


def _names(code, source):
    return list(carried.scad_files_of(code, source)[0])


# --- which files ------------------------------------------------------------------------------------------------

def test_files_named_by_include_and_use_and_the_ones_those_name(tmp_path):
    _write(tmp_path, dims="use <lib/shapes.scad>\n", lib__shapes="include <round.scad>\ninclude <../top.scad>\n",
           lib__round="", top="", other="")
    found, files = carried.scad_files_of("a = 1; include\n <dims.scad>\n", tmp_path / "part.scad")
    assert list(found) == ["dims.scad", "lib/round.scad", "lib/shapes.scad", "top.scad"]
    assert files["lib/round.scad"] == str(tmp_path / "lib" / "round.scad") and found["lib/round.scad"] == b""


@pytest.mark.parametrize("code", [
    "// include <dims.scad>\n", "/* use\n<dims.scad> */\n", 'echo("include <dims.scad>");\n', "reuse <dims.scad>\n",
    'echo("a \\" include <dims.scad>");\n',
])
def test_a_name_in_a_comment_or_a_string_is_not_a_file(tmp_path, code):
    _write(tmp_path, dims="")
    assert _names(code, tmp_path / "part.scad") == []
    assert _names(code + "include <dims.scad>\n", tmp_path / "part.scad") == ["dims.scad"]


def test_a_library_a_folder_and_a_file_outside_are_not_carried(tmp_path):
    here = tmp_path / "here"
    _write(tmp_path, here__dims="", outside="")
    (here / "lib").mkdir()
    code = f"include <BOSL2/std.scad>\nuse <lib>\ninclude <../outside.scad>\ninclude <{here}/dims.scad>\n"
    assert _names(code, here / "part.scad") == []


def test_files_that_name_each_other_end(tmp_path):
    _write(tmp_path, a="include <b.scad>\n", b="include <a.scad>\ninclude <./b.scad>\n")
    assert _names("include <a.scad>\n", tmp_path / "part.scad") == ["a.scad", "b.scad"]


def test_a_font_is_carried_and_not_read_as_text(tmp_path):
    _write(tmp_path, dims="")
    (tmp_path / "Foo.TTF").write_bytes(b"\xff\x00 include <dims.scad>")
    assert _names("use <Foo.TTF>\n", tmp_path / "part.scad") == ["Foo.TTF"]


def test_a_linked_source_reads_beside_the_link(tmp_path):
    _write(tmp_path, real__part="", real__dims="real", linked__dims="linked")
    (tmp_path / "linked" / "part.scad").symlink_to(tmp_path / "real" / "part.scad")
    found, _ = carried.scad_files_of("include <dims.scad>\n", tmp_path / "linked" / "part.scad")
    assert found == {"dims.scad": b"linked"}


def test_what_python_leaves_in_the_folder_is_not_a_carried_file(tmp_path):
    source = tmp_path / "part.py"
    carried.write({"dims.py": b"W = 7", "__pycache__/dims.pyc": b"", "notes.scad": b""}, source)
    assert list(carried.read(source)) == ["dims.py", "notes.scad"]


# --- a session --------------------------------------------------------------------------------------------------

@needs_openscad
@pytest.mark.parametrize("word", ["include", "use"])
def test_an_iteration_keeps_the_files_it_was_built_with(tmp_path, word):
    _write(tmp_path, part=f"{word} <lib/shapes.scad>\ncube(2);\nblock(width());\n",
           lib__shapes="use <width.scad>\n" + BLOCK + "function width() = w();\n", lib__width="function w() = 7;\n")
    source, session = tmp_path / "part.scad", _session(tmp_path)
    first = session.iterate(source.read_text(), origin=source)
    assert first.render_result.success, first.render_result.errors
    assert sorted(first.modules) == ["lib/shapes.scad", "lib/width.scad"]
    assert first.metadata["bbox_size"][0] == pytest.approx(7)

    _write(tmp_path, lib__width="function w() = 9;\n")
    second = session.iterate(source.read_text(), origin=source)
    assert second.metadata["bbox_size"][0] == pytest.approx(9) and second.report.changed is not False

    (tmp_path / "lib" / "width.scad").unlink()
    again = session.iterate(first.source_path.read_text(), origin=first.source_path)       # back to version 1
    assert again.render_result.success and again.metadata["bbox_size"][0] == pytest.approx(7)
    assert again.source_hash == first.source_hash

    tag = session.tag("review")
    session.finalize()
    copies = [(first.source_path, 7), (second.source_path, 9), (tag / "source" / "part_v3.scad", 7),
              *((path, 9 if "_v2" in path.name else 7) for path in session.project.project_dir.glob("source/*.scad"))]
    assert len(copies) == 6
    for path, width in copies:
        result = session.engine.export(path, tmp_path / "out.stl", fmt="stl")
        assert result.success and result.metadata["bbox_size"][0] == pytest.approx(width), path


@needs_openscad
def test_a_carried_file_comes_before_a_library_of_that_name(tmp_path, monkeypatch):
    _write(tmp_path, part="include <dims.scad>\ncube([w, 5, h]);\n", dims="w = 7;\ninclude <height.scad>\n",
           library__dims="w = 1;\n", library__height="h = 4;\n")
    monkeypatch.setenv("OPENSCADPATH", str(tmp_path / "library"))
    source = tmp_path / "part.scad"
    it = _session(tmp_path).iterate(source.read_text(), origin=source)
    assert it.render_result.success and list(it.modules) == ["dims.scad"]
    assert it.metadata["bbox_size"] == pytest.approx([7, 5, 4])


# --- a missing file ---------------------------------------------------------------------------------------------

@needs_openscad
@pytest.mark.parametrize("line", ["include <gone.scad>", "use <gone.scad>", 'import("gone.stl");',
                                  'surface(file="gone.dat");'])
def test_a_part_built_without_one_of_its_files_is_an_error(tmp_path, line):
    source, engine = tmp_path / "part.scad", get_engine("openscad")
    source.write_text(line + "\ncube(2);\n")
    rendered = engine.render(source, tmp_path / "out", views=["iso", "top"], image_size=64)
    exported = engine.export(source, tmp_path / "out.stl", fmt="stl")
    for result in (rendered, exported):
        assert not result.success and len(result.errors) == 1 and "gone." in result.errors[0]
    assert "volume" not in _session(tmp_path).iterate(source.read_text(), origin=source).metadata


def test_another_warning_stays_a_warning():
    errors, warnings = [], []
    OpenSCADEngine._classify_stderr("WARNING: Ignoring unknown variable 'w' in file part.scad, line 2\n", errors, warnings)
    assert not errors and len(warnings) == 1


@needs_openscad
def test_the_command_says_how_to_name_a_file_it_does_not_carry(tmp_path):
    _write(tmp_path, here__part='include <../outside.scad>\ninclude <../outside.scad>\nimport("data.stl");\ncube(2);\n', outside="")
    (tmp_path / "here" / "data.stl").write_text("solid a\nendsolid a\n")
    env = {**os.environ, DESIGNS_ENV: str(tmp_path / "designs")}

    def run(*args):
        code = "import sys; from maceff_agentcad.cli import main; sys.exit(main())"
        return subprocess.run([sys.executable, "-c", code, *args], cwd=tmp_path, env=env, capture_output=True, text=True)

    assert run("new-project", "sib").returncode == 0
    assert run("session", "start", "sib", "--engine", "openscad").returncode == 0
    out = run("session", "iterate", "sib", str(tmp_path / "here" / "part.scad"))
    assert out.returncode == 1
    assert "error: ../outside.scad, data.stl: found from part.scad" in out.stderr and "full path" in out.stderr


def test_no_note_when_the_source_would_not_find_it_either(tmp_path):
    errors = ["WARNING: Can't find include file 'gone.scad'. in file part_v1.scad, line 1"]
    assert missing_file_note(errors, tmp_path / "work" / "part_v1.scad", tmp_path / "part.scad") is None
    assert missing_file_note(errors, tmp_path / "work" / "part_v1.scad", None) is None
