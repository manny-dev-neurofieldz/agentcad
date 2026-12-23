"""stage stamps what it wrote (<name>.stamp.json: writer, UTC time, md5), and any later reader says first when
another program changed the project; a restage keeps that copy (maceff_agentcad.targets.stamp)."""

import json
import time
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


# --- review round 1 ---------------------------------------------------------------------------------------

import os
import shutil
from pathlib import Path

import pytest

from maceff_agentcad.targets import stamp as stampmod


def second_project(tmp_path, monkeypatch, capsys):
    """A second finalized assembly, named other, beside tilted_plate's asm."""
    return tilted_plate(tmp_path / "b", monkeypatch, capsys, [("arm", 35, None)], name="other")


def test_restaging_another_project_into_the_folder_leaves_an_edited_neighbour_alone(tmp_path, monkeypatch, capsys, base):
    asm = tilted_plate(tmp_path / "a", monkeypatch, capsys, [("arm", 35, None)])
    other = second_project(tmp_path, monkeypatch, capsys)
    out = tmp_path / "s"
    assert stage(capsys, asm, base, out)[0] == 0
    resave_as_prusaslicer(out / "asm.3mf")
    edited = (out / "asm.3mf").read_bytes()
    rc, text, err = stage(capsys, other, base, out)
    assert rc == 0, err
    assert (out / "asm.3mf").read_bytes() == edited and not list(out.glob("*.edited-*")), "asm.3mf is not other's"
    assert "kept as" not in text and (out / "other.3mf").is_file()


def staged_and_edited(tmp_path, monkeypatch, capsys, base):
    asm = tilted_plate(tmp_path, monkeypatch, capsys, [("arm", 35, None)])
    out = tmp_path / "s"
    assert stage(capsys, asm, base, out)[0] == 0
    return asm, out


def restage_with_two_copies(capsys, project, base, out):
    return run_cli(capsys, "stage", project, "--target", "prusaslicer", "--base-config", base, "-o", out,
                   "--copies", "2")


def snapshot(out):
    return {p.name: p.read_bytes() for p in sorted(out.iterdir())}


def failing_stamp(monkeypatch, exc):
    def boom(*a, **k):
        raise exc
    monkeypatch.setattr(stampmod, "write_stamp", boom)


def test_a_failed_stamp_on_an_untouched_project_leaves_the_old_trio_whole(tmp_path, monkeypatch, capsys, base):
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    before = snapshot(out)
    failing_stamp(monkeypatch, OSError(28, "No space left on device"))
    rc, text, err = restage_with_two_copies(capsys, asm, base, out)      # different bytes than the first run
    assert rc == 2 and "Traceback" not in err, (rc, err)
    assert snapshot(out) == before, "nothing of the failed run is left beside the old project, stamp and placement"
    assert stampmod.changed_notice(out / "asm.3mf") is None


@pytest.mark.parametrize("exc", [OSError(28, "No space left on device"), RuntimeError("anything")])
def test_a_failure_after_the_edited_copy_was_moved_puts_it_back_whole(tmp_path, monkeypatch, capsys, base, exc):
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    resave_as_prusaslicer(out / "asm.3mf")
    before = snapshot(out)
    failing_stamp(monkeypatch, exc)
    try:
        rc, text, err = restage_with_two_copies(capsys, asm, base, out)
    except RuntimeError:
        pass                                               # an unexpected error surfaces, after the put-back
    assert snapshot(out) == before, "the edited project is back, beside the placement and stamp it had"


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes into a read-only folder")
def test_a_read_only_folder_with_an_edited_project_says_what_could_not_be_kept(tmp_path, monkeypatch, capsys, base):
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    resave_as_prusaslicer(out / "asm.3mf")
    before = snapshot(out)
    out.chmod(0o555)
    try:
        rc, text, err = stage(capsys, asm, base, out)
    finally:
        out.chmod(0o755)
    assert rc == 2 and "Traceback" not in err and "asm.3mf" in err and "nothing was staged" in err, (rc, err)
    assert snapshot(out) == before


def test_what_a_project_says_about_itself_is_echoed_as_one_bounded_line(tmp_path, stl, base):
    project, _ = write(job_for(stl, base), tmp_path / "out")
    with zipfile.ZipFile(project) as z:
        members = {n: z.read(n) for n in z.namelist()}
    members["3D/3dmodel.model"] = members["3D/3dmodel.model"].replace(
        b">maceff-agentcad<", b">Evil\n  note: forged &amp; " + b"x" * 500 + b"<")
    with zipfile.ZipFile(project, "w") as z:
        for name, data in members.items():
            z.writestr(name, data)
    notice = stampmod.changed_notice(project)
    assert "\n" not in notice and len(notice) < 400 and "Evil" in notice, notice


def test_a_damaged_bgcode_keeps_main_s_message_with_the_path_and_the_no_verify_hint(tmp_path, capsys):
    src = Path(__file__).parent / "data" / "golden_pair" / "peg.bgcode"
    raw = bytearray(src.read_bytes())
    raw[len(raw) // 2] ^= 0xFF
    bad = tmp_path / "bad.bgcode"
    bad.write_bytes(bytes(raw))
    rc, out, err = run_cli(capsys, "gcode", "check", bad)
    assert rc == 1 and str(bad) in err and "--no-verify" in err and "Traceback" not in err, err


def listing(out):
    return {p.name: (p.read_bytes() if p.is_file() else "dir") for p in sorted(out.iterdir())}


def test_a_directory_at_a_final_name_refuses_before_anything_moves(tmp_path, monkeypatch, capsys, base):
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    resave_as_prusaslicer(out / "asm.3mf")
    (out / "asm.placement.json").unlink()
    (out / "asm.placement.json").mkdir()
    before = listing(out)
    rc, text, err = restage_with_two_copies(capsys, asm, base, out)
    assert rc == 2 and "Traceback" not in err, (rc, err)
    assert "asm.placement.json" in err and "directory" in err, err
    assert listing(out) == before, "nothing moved: the edited project is where it was, no .prev or .tmp left"


def test_a_held_file_that_cannot_be_put_back_is_named_with_where_it_sits(tmp_path, monkeypatch, capsys):
    (tmp_path / "p.3mf").write_text("old project")
    (tmp_path / "p.stamp.json").write_text("old stamp")
    (tmp_path / "p.3mf.tmp").write_text("new project")
    (tmp_path / "p.stamp.json.tmp").write_text("new stamp")
    real = os.replace

    def replace(src, dst):
        src, dst = Path(src), Path(dst)
        if src.name == "p.stamp.json.tmp" or (src.name.endswith(".prev") and "p.3mf" in src.name):
            raise OSError(5, "Input/output error")      # the stamp cannot go in, and the held project cannot go back
        return real(src, dst)
    monkeypatch.setattr(stampmod.os, "replace", replace)
    with pytest.raises(OSError):
        stampmod.install([(tmp_path / "p.3mf.tmp", tmp_path / "p.3mf"),
                          (tmp_path / "p.stamp.json.tmp", tmp_path / "p.stamp.json")])
    err = capsys.readouterr().err
    held = [q for q in tmp_path.iterdir() if q.name.endswith(".prev")]
    assert len(held) == 1 and held[0].read_text() == "old project"
    assert "p.3mf" in err and str(held[0]) in err, err


def test_a_hold_that_cannot_be_removed_after_a_complete_install_is_a_note(tmp_path, monkeypatch, capsys):
    (tmp_path / "p.3mf").write_text("old project")
    (tmp_path / "p.3mf.tmp").write_text("new project")
    real = Path.unlink

    def unlink(self, missing_ok=False):
        if self.name.endswith(".prev"):
            raise OSError(13, "Permission denied")
        return real(self, missing_ok=missing_ok)
    monkeypatch.setattr(Path, "unlink", unlink)
    stampmod.install([(tmp_path / "p.3mf.tmp", tmp_path / "p.3mf")])         # no exception: the install is done
    assert (tmp_path / "p.3mf").read_text() == "new project"
    err = capsys.readouterr().err
    assert "note:" in err and ".prev" in err, err


# --- follow-ups: other people's names, read-only folders, links -----------------------------------------------

def test_a_users_own_tmp_and_prev_files_are_never_touched(tmp_path, monkeypatch, capsys, base):
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    mine = {n: f"mine {n}".encode() for n in ("asm.3mf.tmp", "asm.3mf.prev", "asm.placement.json.tmp",
                                               "asm.placement.json.prev", "asm.stamp.json.tmp",
                                               "asm.stamp.json.prev")}
    for n, data in mine.items():
        (out / n).write_bytes(data)
    rc, text, err = restage_with_two_copies(capsys, asm, base, out)
    assert rc == 0, err
    assert {n: (out / n).read_bytes() for n in mine} == mine, "the user's own files are as they were"
    assert sorted(q.name for q in out.iterdir()) == sorted(["asm.3mf", "asm.placement.json", "asm.stamp.json"] + list(mine))


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes into a read-only folder")
def test_an_untouched_project_in_a_read_only_folder_is_rewritten_in_place_as_before(tmp_path, monkeypatch, capsys, base):
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    before = snapshot(out)
    out.chmod(0o555)
    try:
        rc, text, err = restage_with_two_copies(capsys, asm, base, out)
    finally:
        out.chmod(0o755)
    assert rc == 0 and "Traceback" not in err, (rc, err)
    after = snapshot(out)
    assert sorted(after) == sorted(before) and after["asm.3mf"] != before["asm.3mf"], "the same files, rewritten"
    assert stampmod.changed_notice(out / "asm.3mf") is None, "the stamp describes the new project"


def test_an_untouched_project_that_is_a_link_stays_a_link_and_its_target_is_updated(tmp_path, monkeypatch, capsys, base):
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    real = tmp_path / "elsewhere"
    real.mkdir()
    shutil.move(str(out / "asm.3mf"), str(real / "asm.3mf"))
    (out / "asm.3mf").symlink_to(real / "asm.3mf")
    old = (real / "asm.3mf").read_bytes()
    rc, text, err = restage_with_two_copies(capsys, asm, base, out)
    assert rc == 0, err
    assert (out / "asm.3mf").is_symlink(), "the link is still a link"
    assert (real / "asm.3mf").read_bytes() != old and (out / "asm.3mf").read_bytes() == (real / "asm.3mf").read_bytes()
    assert stampmod.changed_notice(out / "asm.3mf") is None
    assert not [q for q in list(out.iterdir()) + list(real.iterdir()) if q.name.endswith((".tmp", ".prev"))]


# --- follow-ups, round 1 ----------------------------------------------------------------------------------

def test_an_edited_project_that_is_a_link_stays_a_link_and_the_edited_bytes_are_kept_as_a_copy(
        tmp_path, monkeypatch, capsys, base):
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    real = tmp_path / "elsewhere"
    real.mkdir()
    shutil.move(str(out / "asm.3mf"), str(real / "asm.3mf"))
    (out / "asm.3mf").symlink_to(real / "asm.3mf")
    resave_as_prusaslicer(real / "asm.3mf")
    edited = (real / "asm.3mf").read_bytes()
    rc, text, err = restage_with_two_copies(capsys, asm, base, out)
    assert rc == 0, err
    assert (out / "asm.3mf").is_symlink(), "the link is still a link"
    kept = list(out.glob("asm.edited-*.3mf"))
    assert len(kept) == 1 and not kept[0].is_symlink() and kept[0].read_bytes() == edited
    assert (real / "asm.3mf").read_bytes() != edited, "the target holds the fresh project"
    assert stampmod.changed_notice(out / "asm.3mf") is None and f"kept as {kept[0].name}" in text


def test_an_in_place_rewrite_that_stops_part_way_says_which_files_are_new_and_which_old(tmp_path):
    (tmp_path / "a").write_text("old a")
    (tmp_path / "b").write_text("old b")
    (tmp_path / "c").write_text("old c")
    for n in "abc":
        (tmp_path / f"src_{n}").write_text(f"new {n}")
    (tmp_path / "b").chmod(0o444)
    if os.geteuid() == 0:
        pytest.skip("root writes anywhere")
    with pytest.raises(OSError) as e:
        stampmod.install_in_place([(tmp_path / f"src_{n}", tmp_path / n) for n in "abc"])
    msg = str(e.value.strerror)
    assert "Permission denied" in msg and "already rewritten: a" in msg and "still old: b, c" in msg, msg


def test_a_leftover_of_an_interrupted_stage_is_named_on_the_next_run_and_left_alone(tmp_path, monkeypatch, capsys, base):
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    left = out / ".asm.3mf.99999999.abcdef0123.prev"          # a pid that is not running
    left.write_text("earlier copy")
    mine = out / ".asm.3mf.notmypattern.prev"
    mine.write_text("someone else's")
    rc, text, err = restage_with_two_copies(capsys, asm, base, out)
    assert rc == 0, err
    assert f"note: leftover from an interrupted stage: {left.name}" in text and "earlier copy of asm.3mf" in text, text
    assert mine.name not in text and left.read_text() == "earlier copy" and mine.exists()


@pytest.mark.parametrize("exc", [OSError(28, "No space left on device"), KeyboardInterrupt()])
def test_a_failure_after_a_linked_target_was_overwritten_keeps_the_edited_copy(tmp_path, monkeypatch, capsys, base,
                                                                                exc):
    # The in-place path copies the new 3MF over the link's target before the placement and stamp; a failure after
    # that leaves the link resolving but its target no longer holds the edited bytes: the kept copy must stay.
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    real = tmp_path / "elsewhere"
    real.mkdir()
    shutil.move(str(out / "asm.3mf"), str(real / "asm.3mf"))
    (out / "asm.3mf").symlink_to(real / "asm.3mf")
    resave_as_prusaslicer(real / "asm.3mf")
    edited = (real / "asm.3mf").read_bytes()
    from maceff_agentcad.targets import prusaslicer as ps

    def overwrite_then_fail(self, job, out_dir):
        (real / "asm.3mf").write_bytes(b"a new project, part of a rewrite that then failed")
        raise exc
    monkeypatch.setattr(ps.PrusaSlicerTarget, "write_job", overwrite_then_fail)
    try:
        restage_with_two_copies(capsys, asm, base, out)
    except (OSError, KeyboardInterrupt):
        pass
    kept = list(out.glob("asm.edited-*.3mf"))
    assert len(kept) == 1 and kept[0].read_bytes() == edited, "the edited bytes survive somewhere"


# --- follow-ups, round 2 ----------------------------------------------------------------------------------

def test_two_installs_into_one_folder_do_not_interleave(tmp_path, monkeypatch):
    """A lock per project folder (flock on the folder): the second install waits until the first has placed or
    restored its files, so a restore cannot put an old file over the other run's new one."""
    import threading
    import time
    (tmp_path / "p.3mf").write_text("old")
    for n in "ab":
        (tmp_path / f"{n}.tmp").write_text(f"new {n}")
    events = []
    real = os.replace

    def replace(src, dst):
        events.append(threading.current_thread().name)
        time.sleep(0.15)
        return real(src, dst)
    monkeypatch.setattr(stampmod.os, "replace", replace)
    threads = [threading.Thread(target=stampmod.install, args=([(tmp_path / f"{n}.tmp", tmp_path / "p.3mf")],),
                                name=n) for n in "ab"]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    import itertools
    assert len([k for k, _ in itertools.groupby(events)]) == 2, events    # one run, then the other


def test_the_lock_dies_with_its_holder(tmp_path):
    """No lock file whose existence is the lock: a folder with nothing held can always be locked again."""
    with stampmod.locked(tmp_path):
        pass
    with stampmod.locked(tmp_path):
        pass
    assert list(tmp_path.iterdir()) == []


def test_a_leftover_beside_a_links_target_is_named_too(tmp_path, monkeypatch, capsys, base):
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    real = tmp_path / "elsewhere"
    real.mkdir()
    shutil.move(str(out / "asm.3mf"), str(real / "asm.3mf"))
    (out / "asm.3mf").symlink_to(real / "asm.3mf")
    left = real / ".asm.3mf.99999999.abcdef0123.prev"
    left.write_text("the old project")
    rc, text, err = restage_with_two_copies(capsys, asm, base, out)
    assert rc == 0, err
    assert f"leftover from an interrupted stage: {left}" in text and "earlier copy of asm.3mf" in text, text
    assert left.read_text() == "the old project", "named, never removed"


def test_a_leftover_whose_pid_now_belongs_to_a_newer_process_is_named(tmp_path, monkeypatch):
    left = tmp_path / f".p.3mf.{os.getpid()}.abcdef0123.tmp"
    left.write_text("x")
    assert stampmod.leftovers(tmp_path, ["p.3mf"]) == [], "a live pid with older start than the file: in use"
    monkeypatch.setattr(stampmod, "process_start", lambda pid: time.time() + 3600)   # the pid was reused later
    assert [p for p, *_ in stampmod.leftovers(tmp_path, ["p.3mf"])] == [left]
    monkeypatch.setattr(stampmod, "process_start", lambda pid: None)                 # cannot be told: left alone
    assert stampmod.leftovers(tmp_path, ["p.3mf"]) == []


def test_the_start_of_a_live_process_is_before_now_and_a_dead_one_has_none():
    assert stampmod.process_start(os.getpid()) is None or stampmod.process_start(os.getpid()) <= time.time()
    assert stampmod.process_start(99999999) is None


def test_gcode_check_of_a_project_a_kill_removed_is_one_error_line(tmp_path, capsys):
    rc, out, err = run_cli(capsys, "gcode", "check", tmp_path / "plate.3mf")
    assert rc not in (0, None) and "Traceback" not in err + out
    assert err.startswith("Error:") and "plate.3mf" in err and len(err.strip().splitlines()) == 1, err


def test_the_kept_copy_note_says_which_folder_the_copy_is_in(tmp_path, monkeypatch, capsys, base):
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    resave_as_prusaslicer(out / "asm.3mf")
    rc, text, err = restage_with_two_copies(capsys, asm, base, out)
    kept = list(out.glob("asm.edited-*.3mf"))
    assert rc == 0 and len(kept) == 1 and f"kept as {kept[0].name} in {out}" in text, text
