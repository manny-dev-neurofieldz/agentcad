"""``maceff_agentcad stage`` on a print job's record: the items of a job.toml, from the job's own files."""

import re

import numpy as np
import pytest

from maceff_agentcad.commands.stage import _job_file
from tests import targetfixtures as tf
from tests.gcode_fixtures import run_cli
from tests.test_flag_contract import _write_box_stl
from tests.test_prusaslicer_target import PRUSA, SMALL_PRINTER, private_config_folder  # noqa: F401

ITEMS = """
[[item]]
part = "clip"
stl = "clip_a.stl"
quantity = 2

[[item]]
part = "clip"
stl = "clip_b.stl"
pose = { up = [1, 0, 0] }
"""
SETTINGS = """
[print]
layer_height = 0.2
printer_profile = "Synthetic printer"
[slice.prusaslicer]
brim_width = 3
[stage]
base_config = "base.ini"
"""


@pytest.fixture
def job(tmp_path):
    """A job folder with two meshes, 20 x 10 x 4 and 30 x 8 x 6, and the configuration it was staged with."""
    folder = tmp_path / "2026-02-01_clips"
    folder.mkdir()
    _write_box_stl(folder / "clip_a.stl", (0, 0, 0), (20, 10, 4))
    _write_box_stl(folder / "clip_b.stl", (5, 5, 5), (35, 13, 11))
    tf.write_ini(folder / "base.ini", tf.synthetic_config())
    record(folder)
    return folder


def record(folder, items=ITEMS, settings=SETTINGS, outcome=""):
    (folder / "job.toml").write_text('[job]\ndate = "2026-02-01"\n' + SMALL_PRINTER + items + settings + outcome)


def boxes(out, job):
    """The size of each instance as it stands on the bed, by the name of its mesh."""
    from maceff_agentcad.meshmeasure import read_stl
    from maceff_agentcad.targets.generic import read_plate
    found = {}
    for item in read_plate(out / f"{job.name}.3mf"):
        T, V = np.array(item["transform"]), read_stl(job / f"{item['name']}.stl")[0]
        P = V @ T[:3, :3].T + T[:3, 3]
        assert abs(P[:, 2].min()) < 1e-6                    # it stands on the bed
        found.setdefault(item["name"], []).append([round(float(v), 3) for v in np.ptp(P, axis=0)])
    return found


@pytest.mark.parametrize("named", ["folder", "file"])
def test_a_jobs_items_are_staged_with_its_own_settings_and_base(job, tmp_path, capsys, named):
    out = tmp_path / "s"
    rc, text, err = run_cli(capsys, "stage", job if named == "folder" else job / "job.toml", "--target", PRUSA, "-o", out)
    assert rc == 0, err
    assert f"staged {job.name} for prusaslicer" in text and "2 part(s), 3 instance(s)" in text and "base.ini" in text
    from maceff_agentcad.gcode import check
    settings = check.embedded_config(out / f"{job.name}.3mf")
    assert (settings["layer_height"], settings["brim_width"], settings["fill_pattern"]) == ("0.2", "3", "grid")
    rc, text, err = run_cli(capsys, "gcode", "check", out / f"{job.name}.3mf", "--intent", job / "job.toml")
    assert rc == 0, text + err


def test_an_items_pose_is_its_own_and_the_others_lie_as_their_mesh_does(job, tmp_path, capsys):
    rc, _, err = run_cli(capsys, "stage", job, "--target", "generic", "-o", tmp_path / "s")
    assert rc == 0, err
    assert boxes(tmp_path / "s", job) == {"clip_a": [[20, 10, 4]] * 2, "clip_b": [[6, 8, 30]]}


def test_the_jobs_pose_holds_where_an_item_has_none(job, tmp_path, capsys):
    record(job, settings=SETTINGS + "[qc]\npose = { up = [0, 1, 0] }\n")
    rc, _, err = run_cli(capsys, "stage", job, "--target", "generic", "-o", tmp_path / "s")
    assert rc == 0, err
    assert boxes(tmp_path / "s", job) == {"clip_a": [[20, 4, 10]] * 2, "clip_b": [[6, 8, 30]]}


def test_two_items_of_one_mesh_are_two_objects(job, tmp_path, capsys):
    record(job, items=ITEMS.replace("clip_b", "clip_a"))
    rc, text, err = run_cli(capsys, "stage", job, "--target", "generic", "-o", tmp_path / "s")
    assert rc == 0 and "2 part(s), 3 instance(s)" in text, err
    from maceff_agentcad.targets.generic import read_plate
    assert [i["name"] for i in read_plate(tmp_path / "s" / f"{job.name}.3mf")] == ["clip_a", "clip_a", "clip_a_2"]


@pytest.mark.parametrize("old, new, says", [
    ('stl = "clip_b.stl"\n', "", r"\[\[item\]\] 2 \(clip\) names no mesh"),
    ("clip_b.stl", "gone.stl", r"stl = 'gone.stl' is not an STL file"),
    ("quantity = 2", "quantity = 0", r"quantity = 0 is not a whole number"),
    ("quantity = 2", "quantity = 1.5", r"quantity = 1.5 is not a whole number"),
    ("up = [1, 0, 0]", "up = [0, 0, 0]", r"\[\[item\]\] 2 \(clip\): its pose cannot be used"),
    ("{ up = [1, 0, 0] }", '"on its side"', r"its pose cannot be used"),
    ("pose = { up = [1, 0, 0] }", 'pose = "flat"', r"it is a table, \{ up = \[x, y, z\] \}"),
    (ITEMS, "", r"lists no \[\[item\]\] to stage"),
    ('"base.ini"', '"base.ini (copied from the last job)"', r"base_config = 'base.ini \(copied .* is not a file"),
])
def test_a_job_that_cannot_be_staged_as_written_is_refused_before_a_file_is_written(job, tmp_path, capsys, old, new, says):
    text = (job / "job.toml").read_text()
    assert old in text
    (job / "job.toml").write_text(text.replace(old, new))
    rc, out, err = run_cli(capsys, "stage", job, "--target", PRUSA, "-o", tmp_path / "s")
    assert rc == 2 and re.search(says, err) and "nothing was staged" in err, err
    assert not (tmp_path / "s").exists() and not (job / "exports").exists()


@pytest.mark.parametrize("key, value", [("stage", '"x"'), ("outcome", "[1]"), ("print", "3"), ("qc", '"mk4"')])
def test_a_table_that_is_something_else_is_named(job, tmp_path, capsys, key, value):
    (job / "job.toml").write_text(f"{key} = {value}\n" + ITEMS)
    rc, _, err = run_cli(capsys, "stage", job, "--target", "generic", "-o", tmp_path / "s")
    assert rc == 2 and f"{key} is a table, [{key}]" in err and "nothing was staged" in err, err


@pytest.mark.parametrize("data, says", [(b"solid", "cannot be read as an STL mesh"), (None, "cannot be read as an STL mesh"),
                                        (b"\0" * 84, "holds no triangles")], ids=["no STL", "cut short", "empty"])
def test_a_mesh_that_cannot_be_read_is_named(job, tmp_path, capsys, data, says):
    mesh = job / "clip_b.stl"
    mesh.write_bytes(mesh.read_bytes()[:300] if data is None else data)
    rc, _, err = run_cli(capsys, "stage", job, "--target", "generic", "-o", tmp_path / "s")
    assert rc == 2 and says in err and "clip_b.stl" in err and not (tmp_path / "s").exists(), err


def test_a_second_mesh_of_one_name_takes_a_number_no_other_item_has(job, tmp_path, capsys):
    from maceff_agentcad.targets.generic import read_plate
    (job / "b").mkdir()
    for name in ("b/clip_a.stl", "clip_a_2.stl"):
        (job / name).write_bytes((job / "clip_b.stl").read_bytes())
    record(job, items="".join(f'[[item]]\npart = "clip"\nstl = "{n}"\n' for n in
                              ("clip_a.stl", "b/clip_a.stl", "clip_a_2.stl", "clip_a.stl")))
    rc, _, err = run_cli(capsys, "stage", job, "--target", "generic", "-o", tmp_path / "s")
    assert rc == 0, err
    assert [i["name"] for i in read_plate(tmp_path / "s" / f"{job.name}.3mf")] == ["clip_a", "clip_a_3", "clip_a_2", "clip_a_4"]


def test_a_printer_of_the_record_is_said_to_come_from_it(job):
    from maceff_agentcad import printers
    from maceff_agentcad.config import ProjectConfig
    assert printers.get("synth", ProjectConfig.load(job / "job.toml")).source == str(job / "job.toml")
    from maceff_agentcad.gcode.printer_check import intent_facts            # the way gcode check comes by
    assert printers.registry(intent_facts(job / "job.toml")[3])["synth"].source == str(job / "job.toml")


def test_eight_copies_that_ran_off_the_bed_from_its_middle_are_laid_in_rows(job, tmp_path, capsys):
    from maceff_agentcad.targets.generic import read_plate
    record(job, items='[[item]]\npart = "clip"\nstl = "clip_a.stl"\nquantity = 16\n')
    rc, out, err = run_cli(capsys, "stage", job, "--target", PRUSA, "-o", tmp_path / "s")
    assert rc == 0 and "16 instance(s)" in out, err
    corners = [i["transform"] for i in read_plate(tmp_path / "s" / f"{job.name}.3mf")]
    assert (min(T[0][3] for T in corners) + max(T[0][3] for T in corners) + 20) / 2 == pytest.approx(100)
    assert (min(T[1][3] for T in corners) + max(T[1][3] for T in corners) + 10) / 2 == pytest.approx(90)


def test_the_command_lines_base_and_copies_come_before_the_records(job, tmp_path, capsys):
    record(job, settings=SETTINGS.replace("base.ini", "as in January").replace('"Synthetic printer"', '"MK4"'))
    other = tf.write_ini(tmp_path / "other.ini", tf.synthetic_config(fill_pattern="gyroid"))
    rc, out, err = run_cli(capsys, "stage", job, "--target", PRUSA, "--base-config", other, "--copies", "1",
                           "-o", tmp_path / "s")
    assert rc == 0 and "2 instance(s)" in out and "other.ini" in out, err
    assert "QC judged" not in out                           # the beds differ, and no QC ran on a job's meshes


def test_what_the_record_says_of_the_last_print_and_what_is_not_read_is_noted(job, tmp_path, capsys):
    record(job, settings=SETTINGS + 'overrides = "no brim"\n', outcome='[outcome]\nverdict = "failed"\n')
    rc, out, err = run_cli(capsys, "stage", job, "--target", "generic", "-o", tmp_path / "s")
    assert rc == 0, err
    for said in ("verdict on this job is 'failed'", "[stage] overrides is not read", "[stage] base_config is not used"):
        assert sum(said in line for line in out.splitlines() if "note:" in line) == 1, out


def test_a_folder_with_a_project_file_is_a_project_even_beside_a_job_record(job):
    assert _job_file(str(job)) == job / "job.toml"
    (job / "maceff-agentcad.toml").write_text('[project]\nname = "clips"\n')
    assert _job_file(str(job)) is None and _job_file(str(job / "maceff-agentcad.toml")) is None
    assert _job_file(str(job / "job.toml")) == job / "job.toml" and _job_file("nowhere") is None


@pytest.mark.parametrize("program, in_file, item, says", [
    ("print_pose(up=(1, 0, 0))", "", "", "pose = { up = [1.0, 0.0, 0.0] } in its [[item]]"),
    ("print_pose(up=(0, 1, 0), spin_deg=30)", "", "", "pose = { up = [0.0, 1.0, 0.0], spin_deg = 30.0 } in its [[item]]"),
    ("print_pose(matrix=((0, 0, -1), (0, 1, 0), (1, 0, 0)))", "", "",
     "pose = { matrix = [[0.0, 0.0, -1.0], [0.0, 1.0, 0.0], [1.0, 0.0, 0.0]] } in its [[item]]"),
    ("", "pose = { up = [0, 1, 0] }", "", "[qc] pose of bar); it is placed as modelled"),
    ("", "", "", None),
    ("print_pose(up=(0, 0, 1))", "", "", None),
    ("print_pose(up=(1, 0, 0))", "", "pose = { up = [1, 0, 0] }", None),
    ("print_pose(up=(1, 0, 0))", "", "turned", None),
])
def test_an_unturned_export_of_a_part_judged_in_a_pose_is_warned_of(tmp_path, monkeypatch, capsys, program, in_file, item, says):
    """A job's item without a pose lay as modelled and nothing said so, though QC had judged the part in another pose."""
    from maceff_agentcad import cli
    from maceff_agentcad.engines import get_engine, list_engines
    if "build123d" not in list_engines() or not get_engine("build123d").available():
        pytest.skip("build123d backend not available")
    monkeypatch.setenv("MACEFF_AGENTCAD_DESIGNS_DIR", str(tmp_path))
    proj, folder = tmp_path / "bar", tmp_path / "2026-03-01_bars"
    proj.mkdir(), folder.mkdir()
    (proj / "maceff-agentcad.toml").write_text(
        f'[project]\nname = "bar"\nengine = "build123d"\n[output]\nbase_dir = "{tmp_path}"\nsub_dir = "."\n'
        f'default_views = ["iso"]\nimage_size = 64\n[qc]\nprinter = "mk4"\n{in_file}\n')
    (proj / "bar.py").write_text("from build123d import *\nfrom maceff_agentcad.annotate import print_pose\n"
                                 f"{program}\nresult = Box(10, 20, 40)\n")
    for argv in (["session", "start", "bar"], ["session", "iterate", "bar", str(proj / "bar.py")], ["session", "finalize", "bar"]):
        cli.main(argv)
    data = (proj / "exports" / "bar_v1.stl").read_bytes()
    if item == "turned":                                          # a mesh of the job's own: it may lie as it should
        _write_box_stl(folder / "bar.stl", (0, 0, 0), (40, 20, 10))
        item = ""
    else:
        (folder / "bar.stl").write_bytes(data)
    (folder / "job.toml").write_text(f'[qc]\nprinter = "mk4"\n[[item]]\npart = "bar"\nstl = "bar.stl"\n{item}\n')
    capsys.readouterr()
    rc, out, err = run_cli(capsys, "stage", folder, "--target", "generic", "-o", tmp_path / "out")
    assert rc == 0, err
    assert ("warning: [[item]] 1: bar.stl is bar_v1.stl as it was modelled" in out) is bool(says)
    assert not says or says in out
