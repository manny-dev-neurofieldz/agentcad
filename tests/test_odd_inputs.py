"""A wrong file, a plane beside the part, a slip in one's own printers.toml or targets.toml: each is named, none passes."""

import pytest

from maceff_agentcad import changes, config, printers
from maceff_agentcad.engines import get_engine, list_engines
from maceff_agentcad.targets import TargetError
from maceff_agentcad.targets.prusaslicer import user_base_config
from tests.gcode_fixtures import run_cli
from tests.test_damaged_files import TRIANGLES, binary

needs_kernel = pytest.mark.skipif("build123d" not in list_engines() or not get_engine("build123d").available(),
                                  reason="build123d backend not available")
BOX = "from build123d import *\npart = Box(20, 20, 10)\n"
HOLED = "from build123d import *\npart = Box(20, 20, 10) - Cylinder(3, 10)\n"


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(config, "_SAID", set())
    folder = tmp_path / "maceff-agentcad"
    folder.mkdir()
    return folder


def refused(capsys, code, *args):
    rc, out, err = run_cli(capsys, *args)
    assert rc == code and "Traceback" not in err, err
    return err


@pytest.mark.parametrize("name, says", [("nope.py", "no such file"), ("nope.stl", "no such file"), ("nope", "no such file"),
                                        ("a.json", "told by the end of its name"), ("folder.step", "is a folder")])
def test_compare_names_a_file_that_is_no_part(tmp_path, capsys, name, says):
    (tmp_path / "a.stl").write_bytes(binary(TRIANGLES))
    (tmp_path / "a.json").write_text("{}")
    (tmp_path / "folder.step").mkdir()
    for pair in ((tmp_path / "a.stl", tmp_path / name), (tmp_path / name, tmp_path / "a.stl")):
        err = refused(capsys, 1, "compare", *pair)
        assert name in err and says in err and len(err.strip().splitlines()) == 1


@needs_kernel
def test_a_program_that_leaves_no_part_is_named(tmp_path, capsys):
    (tmp_path / "box.py").write_text(BOX)
    (tmp_path / "none.py").write_text("x = 1\n")
    (tmp_path / "odd.py").write_text("def build(size=2.0):\n    return 3\n")
    assert "none.py: Source must define build" in refused(capsys, 1, "compare", tmp_path / "box.py", tmp_path / "none.py")
    assert "none.py: Source must define build" in refused(capsys, 2, "fit", tmp_path / "box.py", tmp_path / "none.py")
    assert "odd.py: build() returned int" in refused(capsys, 1, "probe", "inventory", tmp_path / "odd.py")
    assert "size=big" in refused(capsys, 1, "probe", "inventory", tmp_path / "odd.py", "-D", "size=big")


@needs_kernel
def test_a_gate_that_compares_nothing_does_not_pass(tmp_path, capsys):
    (tmp_path / "a.py").write_text(BOX)
    (tmp_path / "b.py").write_text(HOLED)
    pair = (tmp_path / "a.py", tmp_path / "b.py")
    assert "z=50: it cuts neither part" in refused(capsys, 2, "compare", *pair, "--planes", "z=mid", "z=50")
    assert "--max-loops 0" in refused(capsys, 2, "compare", *pair, "--planes", "z=mid", "--max-loops", "0")
    assert "FAILED" in refused(capsys, 1, "compare", *pair, "--planes", "z=mid", "--max-loops", "1")
    assert "FAILED" in refused(capsys, 1, "compare", *pair, "--planes", "z=5")         # on a face is still on the part


@needs_kernel
def test_a_plane_through_a_gap_in_both_parts_is_compared(tmp_path, capsys):
    (tmp_path / "two.py").write_text("from build123d import *\npart = Compound(children=[Box(5, 5, 5), Pos(20, 0, 0) * Box(5, 5, 5)])\n")
    rc, out, _ = run_cli(capsys, "compare", tmp_path / "two.py", tmp_path / "two.py", "--planes", "x=10")
    assert rc == 0 and "x=10: loops 0 vs 0 ok" in out


@pytest.mark.parametrize("factor, says", [(0.001, "1/1000 of"), (25.4, "25.4 times"), (10, "10 times"), (2, None), (0.999, None)])
def test_a_lost_unit_is_guessed_from_the_box(factor, says):
    a = {"bbox_min": [0, 0, 0], "bbox_size": [20.0, 30.0, 10.0]}
    line, = changes.fact_lines(a, {"bbox_min": [0, 0, 0], "bbox_size": [v * factor for v in a["bbox_size"]]})
    assert (says in line and "mixed up?" in line) if says else "mixed up" not in line


@needs_kernel
def test_fit_refuses_what_would_measure_nothing_or_hide_a_window(tmp_path, capsys):
    (tmp_path / "a.py").write_text(HOLED)
    a = tmp_path / "a.py"
    assert "--allow -1" in refused(capsys, 2, "fit", a, a, "--allow", "-1")
    assert "no such project" in refused(capsys, 2, "fit", a, a, "--mates-from", tmp_path / "nope")
    assert "a window w already" in refused(capsys, 2, "fit", a, a, "--window", "w=0,0,0,1,1,1", "--window", "w=1,1,1,2,2,2")


@pytest.mark.parametrize("text, says", [
    ('[my]\nprocess = "fdm"\nbuild_volume = [9, 9, 9]\n', "my is not read; a printer is a table [printers.my]"),
    ('process = "fdm"\n', "process is not read; a printer is a table [printers.NAME]"),
    ('[printers]\nmy = "mk4"\n', "printers.my is not read"), ('printers = 3\n', "printers is not read"),
    ('[printers.my]\nprocess = "fdm"\nbuild_volume = [9, 9, 9]\nnozle_mm = 0.6\n', "nozle_mm is not read; is it nozzle_mm?"),
    ('[printers.my]\nprocess = "fdm"\nbuild_volume = [true, 9, 9]\n', "build_volume must be three numbers")])
def test_a_slip_in_the_printers_file_is_named_once(settings, capsys, text, says):
    (settings / "printers.toml").write_text(text)
    rc, out, err = run_cli(capsys, "printers")
    assert rc == 0 and err.count(says) == 1 and "printers.toml" in err and "mk4" in out


def test_a_project_file_with_a_mistake_costs_the_list_only_its_own_printers(settings, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    for text, says in (('[output]\nimage_size = "big"\n', "image_size"), ("[printers.my\n", "maceff-agentcad.toml")):
        (tmp_path / "maceff-agentcad.toml").write_text(text)
        rc, out, err = run_cli(capsys, "printers", "--json")
        assert rc == 0 and '"mk4"' in out and says in err and "printers of this project are not listed" in err


def test_a_right_printers_file_says_nothing_and_a_folder_of_its_name_does(settings, capsys):
    path = settings / "printers.toml"
    path.write_text('[printers.my]\nprocess = "fdm"\nbuild_volume = [9, 9, 9]\nbought = 2024\n')
    assert "my" in printers.registry() and capsys.readouterr().err == ""
    path.unlink()
    path.mkdir()
    assert set(printers.registry()) == set(printers.BUILT_IN) and "is a folder" in capsys.readouterr().err


@pytest.mark.parametrize("text, says", [
    ('base_config = "a.ini"\n', "base_config is not read"),
    ('[prusaslicer]\nbase_config = "a.ini"\n', "which is not there"), ('[prusaslicer]\nbase_config = "."\n', "which is a folder")])
def test_a_slip_in_the_targets_file_is_named(settings, text, says):
    (settings / "targets.toml").write_text(text)
    with pytest.raises(TargetError, match=says):
        user_base_config()


def test_a_table_for_a_target_that_is_not_here_is_said_and_stops_nothing(settings, capsys):
    (settings / "a.ini").write_text("x = 1\n")
    (settings / "targets.toml").write_text('[prusaslicer]\nbase_config = "a.ini"\n[formlabs]\nprofile = "b"\n')
    assert user_base_config() == user_base_config() == settings / "a.ini"
    assert capsys.readouterr().err.count("[formlabs] is not read") == 1


@needs_kernel
def test_fit_finds_a_project_by_its_name(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("MACEFF_AGENTCAD_DESIGNS_DIR", str(tmp_path / "designs"))
    project = tmp_path / "designs" / "mm"
    (project / "exports").mkdir(parents=True)
    (project / "maceff-agentcad.toml").write_text('[project]\nname = "mm"\n[mates.bore]\nwindow = [-4, -4, -4, 4, 4, 4]\n')
    (tmp_path / "a.py").write_text(HOLED)
    (tmp_path / "pin.py").write_text("from build123d import *\npart = Cylinder(2.9, 20)\n")
    rc, out, err = run_cli(capsys, "fit", tmp_path / "a.py", tmp_path / "pin.py", "--mates-from", "mm", "--record", "mm")
    assert rc == 0 and "window bore: min 0.09997 mm" in out, out + err
    assert str(project) in out + err                    # recorded there, or said that nothing is there to record into


def test_a_right_targets_file_gives_its_base_and_a_folder_of_its_name_is_refused(settings):
    path = settings / "targets.toml"
    (settings / "a.ini").write_text("x = 1\n")
    path.write_text('[prusaslicer]\nbase_config = "a.ini"\n[generic]\n')
    assert user_base_config() == settings / "a.ini"
    path.unlink()
    path.mkdir()
    with pytest.raises(TargetError, match="is a folder"):
        user_base_config()


def test_a_tool_call_without_time_is_refused(capsys):
    assert "--timeout 0" in refused(capsys, 2, "tool", "run", "maceff_agentcad_printers", "--timeout", "0")
