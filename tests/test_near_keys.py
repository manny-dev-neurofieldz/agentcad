"""A misspelt key is named; a key its owner added is left alone."""

import pytest

from maceff_agentcad.config import ProjectConfig, generate_config_template
from maceff_agentcad.nearkeys import KNOWN, near


@pytest.mark.parametrize("data, said", [
    ({"qc": {"gat": True}}, ["[qc] gat is not read; is it gate?"]),
    ({"prnt": {"layer_height": 0.1}}, ["prnt is not read; is it print?"]),
    ({"qc": {"limits": {"min_wal_mm": 2}}}, ["[qc.limits] min_wal_mm is not read; is it min_wall_mm?"]),
    ({"qc": {"severity": {"min_walls": "error"}}}, ["[qc.severity] min_walls is not read; is it min_wall?"]),
    ({"mates": {"shaft": {"windw": [0] * 6, "axis": {"pont": [0, 0, 0]}}}},
     ["[mates.shaft] windw is not read; is it window?", "[mates.shaft.axis] pont is not read; is it point?"]),
    ({"item": [{"part": "a"}, {"quantiti": 3}]}, ["[[item]] 2 quantiti is not read; is it quantity?"]),
    ({"items": [{"part": "a"}]}, ["items is not read; is it item?"]),
    ({"Print": {"supports": True}}, ["Print is not read; is it print?"]),
    ({"print": {"layer_height_mm": 0.1}}, ["[print] layer_height_mm is not read; is it layer_height?"]),
    ({"print": {"infill": 20}}, ["[print] infill is not read; is it infill_percent?"]),
    ({"print": {"infill": "20%"}}, ["[print] infill is not read; is it infill_percent?"]),
    ({"mates": {"shaft": {"tol": 0.02}}}, ["[mates.shaft] tol is not read; is it tol_mm?"])])
def test_a_slip_of_the_hand_is_named_with_the_key_it_resembles(data, said):
    assert near(data) == said


@pytest.mark.parametrize("data", [
    {"slicer": {"scene_file": "a", "layer_um": 50}, "postprocess": {"wash": "5 min"}, "blocking": {"q1": "?"}},
    {"item": [{"part": "a", "step": "a.step", "variant": "b", "bbox_mm": [1, 2, 3]}], "job": {"planned": True}},
    {"print": {"walls": 3, "nozzle_colour": "red"}, "slice": {"brim_width": 5, "prusaslicer": {"x": 1}}},
    {"print": {"supports": True, "support": "tree"}},                        # both are there: the second is its owner's
    {"print": {"infill_percent": 20, "infill": 25}},
    {"print": {"infill": "gyroid"}, "printers": {"x": {"nozzle": "brass"}}, "mates": {"shaft": {"tol": "H7/g6"}}},
    {"outcome": {"date_printed": "2026-01-02", "date_printed_source": "photo", "verdict_source": "Dan"}},
    {"outcome": {"date_printed_note": "x"}, "stage": {"base_config_sha": "x"}, "print": {"first_layer_height": 0.2}},
    {"item": [{"part": "a", "quality": "good"}], "job": {"update": "x"}},
    {"mates": {"gate": {}, "pose": {}}, "printers": {"print": {}}, "project": "not a table", "item": ["x"]}])
def test_what_an_owner_adds_is_left_alone(data):
    assert near(data) == []


def test_a_new_project_file_has_nothing_to_say(tmp_path, capsys):
    path = tmp_path / "maceff-agentcad.toml"
    path.write_text(generate_config_template("x", "", "openscad"))
    ProjectConfig.load(path)
    assert capsys.readouterr().err == ""


def test_loading_a_file_says_it_once(tmp_path, capsys):
    path = tmp_path / "maceff-agentcad.toml"
    path.write_text('[project]\nname = "x"\n[qc]\ngat = true\n')
    for _ in range(3):
        ProjectConfig.load(path)
    assert capsys.readouterr().err == f"Warning: {path}: [qc] gat is not read; is it gate?\n"


def test_a_look_through_many_projects_names_no_slip_of_theirs(tmp_path, capsys, monkeypatch):
    from maceff_agentcad.gallery import collect
    from tests.gcode_fixtures import run_cli
    monkeypatch.setenv("MACEFF_AGENTCAD_DESIGNS_DIR", str(tmp_path))
    for name, more in (("mine", ""), ("other", "[qc]\ngat = true\n")):
        (tmp_path / name).mkdir()
        (tmp_path / name / "maceff-agentcad.toml").write_text(f'[project]\nname = "{name}"\n{more}')
    collect([tmp_path / "mine", tmp_path / "other"])
    for argv in (("projects",), ("status", "mine"), ("status", "nosuch")):
        assert "gat" not in run_cli(capsys, *argv)[2], argv
    assert "gat is not read" in run_cli(capsys, "status", "other")[2]


def test_the_other_commands_that_read_such_a_file_say_it_too(tmp_path, capsys, monkeypatch):
    from maceff_agentcad import mates
    from tests.gcode_fixtures import run_cli, write_files
    job = tmp_path / "j1" / "job.toml"
    job.parent.mkdir()
    job.write_text('[job]\ndate = 2026-01-02\n[[item]]\npart = "a"\nquantiti = 3\n[prnt]\nwalls = 3\n[mates.shaft]\nwindw = [0, 0, 0, 1, 1, 1]\n')
    rc, out, err = run_cli(capsys, "records", "check", job)
    assert out.count("is not read; is it") == 3 and "[[item]] 1 quantiti: is not read; is it quantity?" in out and err == ""
    mates.read_table(job)
    assert "[mates.shaft] windw is not read; is it window?" in capsys.readouterr().err
    monkeypatch.setattr("maceff_agentcad.config._SAID", set())
    assert "prnt is not read; is it print?" in run_cli(capsys, "gcode", "check", write_files(tmp_path)["a"], "--intent", job)[2]


def test_every_key_the_loader_reads_is_known(tmp_path):
    """A key added to a settings class and not here would be warned of when it resembles another."""
    from dataclasses import fields
    from maceff_agentcad import printers, qc
    from maceff_agentcad.config import OutputConfig, PrintConfig
    from maceff_agentcad.mates import Mate
    assert {f.name for f in fields(OutputConfig)} <= set(KNOWN["output"])
    assert {f.name for f in fields(PrintConfig)} <= set(KNOWN["print"])
    assert {f.name for f in fields(qc.QCSettings)} - {"pose_from"} <= set(KNOWN["qc"])
    assert {f.name for f in fields(Mate)} - {"name"} <= set(KNOWN["mates"]["*"])
    assert {f.name for f in fields(printers.Printer)} - {"name", "source", "bed_origin"} <= set(KNOWN["printers"]["*"])
    assert set(qc.LIMIT_OF.values()) == set(KNOWN["qc"]["limits"])
