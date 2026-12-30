"""A project folder that was copied, renamed or moved works on itself: its record names another folder, and iterations of
the copy went into the original, whose record they replaced."""

import json
import shutil

import pytest

from tests.test_first_user import run, widget       # noqa: F401 (a fixture)


def tree(folder):
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


@pytest.fixture
def copy(widget, capsys):
    widget("volume = 10", "volume = 12")
    assert run(capsys, "session", "finalize", "widget")[0] == 0
    return shutil.copytree(widget.dir, widget.dir.with_name("gadget"))


def test_work_in_a_copy_leaves_the_original_alone(widget, copy, tmp_path, capsys):
    before = tree(widget.dir)
    source = tmp_path / "new.fake"
    source.write_text("volume = 20\n")
    for argv in (("reopen", "gadget"), ("iterate", "gadget", str(source)), ("note", "gadget", "mine"), ("tag", "gadget", "r1"),
                 ("finalize", "gadget")):
        rc, out, err = run(capsys, "session", *argv)
        assert rc == 0 and "widget" not in out + err, (argv, out, err)
    assert tree(widget.dir) == before
    assert (copy / "exports" / "gadget_v3.stl").read_text() == "volume = 20\n" and (copy / "tags" / "r1" / "TAG.json").exists()
    record = json.loads((copy / "_work" / "session.json").read_text())
    assert record["name"] == "gadget" and "widget/" not in json.dumps(record["iterations"])


def test_a_renamed_project_finds_its_files_and_the_old_folder_stays_gone(widget, tmp_path, capsys):
    widget("volume = 10", "volume = 12")
    new = widget.dir.rename(widget.dir.with_name("gadget"))
    rc, out, err = run(capsys, "session", "finalize", "gadget")
    assert rc == 0 and "Session finalized." in out and not widget.dir.exists()
    assert (new / "exports" / "gadget_v2.stl").read_text() == "volume = 12\n"
    assert "volume = 12" in (new / "index.html").read_text()            # the source of the version is on the page
    assert run(capsys, "qc", "gadget")[0] == 0 and not widget.dir.exists()


def test_a_project_reached_by_a_link_or_in_other_capitals_keeps_its_name(widget, tmp_path, capsys):
    widget("volume = 10")
    others = [widget.dir.with_name("alias")]
    others[0].symlink_to(widget.dir)
    if widget.dir.with_name("WIDGET").exists():                         # a file system that takes capitals for the same
        others.append(widget.dir.with_name("WIDGET"))
    for n, other in enumerate(others, 2):
        assert run(capsys, "session", "iterate", other.name, str(tmp_path / "s0.fake"))[0] == 0
        assert (widget.dir / "_work" / f"widget_v{n}.fake").is_file()
    assert json.loads((widget.dir / "_work" / "session.json").read_text())["name"] == "widget"
    assert not [p for p in widget.dir.rglob("*") if p.name.startswith(("alias", "WIDGET"))]


def test_a_file_kept_elsewhere_keeps_its_path_and_a_record_from_windows_is_read():
    from pathlib import Path

    from maceff_agentcad.session import _found_here
    for root, sep in (("/old/p", "/"), ("C:\\old\\p", "\\")):
        def at(*parts):
            return sep.join((root, *parts))
        here = Path(__file__).parent
        data = {"source_path": at("_work", "p_v1.py"), "origin": at(Path(__file__).name),
                "image_paths": {"iso": at("_work", "v1", "gone.png")}, "modules": {"m.py": "/lib/m.py"}}
        _found_here(data, here)
        assert data["origin"] == str(here / Path(__file__).name)
        assert data["source_path"] == at("_work", "p_v1.py") and data["image_paths"]["iso"] == at("_work", "v1", "gone.png")
        assert data["modules"] == {"m.py": "/lib/m.py"}
    data = {"source_path": None}
    _found_here(data, Path("/x"))
    assert data == {"source_path": None}


def test_a_part_of_a_copied_assembly_is_not_taken_for_the_one_of_the_original(widget, tmp_path, capsys):
    from maceff_agentcad.plugin_hooks import _project_dir
    designs = widget.dir.parent
    (designs / "asm" / "parts").mkdir(parents=True)
    (designs / "asm" / "maceff-agentcad.toml").write_text('[project]\nname = "asm"\nengine = "fake"\nparts = ["parts/*"]\n')
    widget.dir.rename(designs / "asm" / "parts" / "widget")
    assert run(capsys, "session", "status", "widget")[0] == 0 and _project_dir("widget", None)
    (designs / "link").symlink_to(designs / "asm")
    assert run(capsys, "session", "status", "widget")[0] == 0           # the same part twice is one
    shutil.copytree(designs / "asm", designs / "asm2")
    rc, out, err = run(capsys, "session", "status", "widget")
    assert rc == 2 and "2 designs have a part widget" in err and str(designs / "asm2" / "parts" / "widget") in err
    assert _project_dir("widget", None) is None
    assert run(capsys, "session", "status", str(designs / "asm2" / "parts" / "widget"))[0] == 0


def test_the_list_names_the_folder_a_command_takes(copy, capsys):
    out = run(capsys, "projects")[1]
    assert "gadget (widget)" in out and "\nwidget " in out
