"""stage stamps what it wrote (<name>.stamp.json: writer, UTC time, md5), and any later reader says first when
another program changed the project; a restage keeps that copy (maceff_agentcad.targets.stamp)."""

import json
import re
import zipfile

from maceff_agentcad.targets import stamp
from tests.gcode_fixtures import run_cli
from tests.test_prusaslicer_target import base, job_for, private_config_folder, stl, write  # noqa: F401
from tests.test_stage_warnings import stage, tilted_plate  # noqa: F401


def resave_as_prusaslicer(project):
    """What PrusaSlicer 2.9.6 does to a project it saves: the model names it as the Application (checked with a real
    headless re-save, see the policy), the settings it holds are its own."""
    with zipfile.ZipFile(project) as z:
        members = {n: z.read(n) for n in z.namelist()}
    members["3D/3dmodel.model"] = members["3D/3dmodel.model"].replace(
        b">maceff-agentcad<", b">PrusaSlicer-2.9.6<")
    with zipfile.ZipFile(project, "w") as z:
        for name, data in members.items():
            z.writestr(name, data)


def test_stage_stamps_the_project_with_writer_time_and_md5(tmp_path, stl, base):
    project, _ = write(job_for(stl, base), tmp_path / "out")
    data = json.loads(stamp.stamp_path(project).read_text())
    assert data["writer"].startswith("maceff-agentcad ") and data["md5"] == stamp.md5_of(project)
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", data["written_utc"])
    assert data["application"] == "maceff-agentcad" and data["placement"] == "plate.placement.json"


def test_an_untouched_project_is_silent_and_one_without_a_stamp_too(tmp_path, stl, base):
    project, _ = write(job_for(stl, base), tmp_path / "out")
    assert stamp.changed_notice(project) is None
    resave_as_prusaslicer(project)
    stamp.stamp_path(project).unlink()                     # an older project: no stamp, nothing to compare
    assert stamp.changed_notice(project) is None


def test_a_project_another_program_saved_is_reported_before_it_is_read(tmp_path, stl, base, capsys):
    project, _ = write(job_for(stl, base), tmp_path / "out")
    resave_as_prusaslicer(project)
    notice = stamp.changed_notice(project)
    assert re.match(r"plate\.3mf was written by PrusaSlicer-2\.9\.6 at \d{4}-.*Z, not by maceff-agentcad \S+'s stage at "
                    r"\d{4}-.*Z;", notice), notice
    rc, out, err = run_cli(capsys, "gcode", "check", project)
    assert out.startswith("  warning: plate.3mf was written by PrusaSlicer-2.9.6"), out


def test_gcode_check_of_an_untouched_project_says_nothing_about_a_writer(tmp_path, stl, base, capsys):
    project, _ = write(job_for(stl, base), tmp_path / "out")
    rc, out, err = run_cli(capsys, "gcode", "check", project)
    assert "written by" not in out + err


def test_restaging_over_an_edited_project_keeps_the_operators_copy(tmp_path, monkeypatch, capsys, base):
    asm = tilted_plate(tmp_path, monkeypatch, capsys, [("arm", 35, None)])
    out = tmp_path / "s"
    rc, text, err = stage(capsys, asm, base, out)
    assert rc == 0, err
    project = out / "asm.3mf"
    resave_as_prusaslicer(project)
    edited = project.read_bytes()
    rc, text, err = stage(capsys, asm, base, out)
    assert rc == 0, err
    kept = list(out.glob("asm.edited-*.3mf"))
    assert len(kept) == 1 and kept[0].read_bytes() == edited, "the operator's copy is kept, byte for byte"
    assert f"kept as {kept[0].name}" in text
    assert stamp.changed_notice(project) is None and project.read_bytes() != edited, "the fresh project is stage's"
    rc, text, err = stage(capsys, asm, base, out)          # an unchanged restage keeps nothing more
    assert rc == 0 and len(list(out.glob("asm.edited-*.3mf"))) == 1 and "kept as" not in text


def test_a_resaved_project_without_its_settings_is_one_line_after_the_writer_warning(tmp_path, stl, base, capsys):
    project, _ = write(job_for(stl, base), tmp_path / "out")
    resave_as_prusaslicer(project)
    with zipfile.ZipFile(project) as z:                    # PrusaSlicer's headless export drops the settings
        members = {n: z.read(n) for n in z.namelist() if n != "Metadata/Slic3r_PE.config"}
    with zipfile.ZipFile(project, "w") as z:
        for name, data in members.items():
            z.writestr(name, data)
    rc, out, err = run_cli(capsys, "gcode", "check", project)
    assert rc == 1 and out.startswith("  warning: plate.3mf was written by PrusaSlicer-2.9.6"), out
    assert "Traceback" not in err and err.count("\n") == 1 and "Slic3r_PE.config" in err and "re-stage" in err, err
