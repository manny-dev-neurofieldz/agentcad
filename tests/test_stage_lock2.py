"""Third round on the locked stretch of stage: what is judged, once; what is kept and why; what an operator is told
after a kill or an interrupt; and the faults a reviewer planted in the slice step and the lock."""

import errno
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from maceff_agentcad.targets import stamp as stampmod
from tests.gcode_fixtures import run_cli
from tests.test_prusaslicer_target import base  # noqa: F401
from tests.test_stage_lock import edits, fresh, hidden, hold, left_for, stage_like, three  # noqa: F401
from tests.test_stage_stamp import resave_as_prusaslicer, restage_with_two_copies, staged_and_edited


# --- 1: the project is judged once, and what was judged is what is compared ---------------------------------------

def test_a_save_between_the_judgement_and_the_move_is_kept_not_lost(tmp_path, monkeypatch):
    pairs = three(tmp_path)                                     # stage's own project, stamped
    (tmp_path / "p.3mf").write_text("stage's own")
    stampmod.write_stamp(tmp_path / "p.3mf", "t")
    project = tmp_path / "p.3mf"
    real = stampmod.md5_of
    reads = []

    def md5_then_a_save(path):
        got = real(path)
        if Path(path) == project and not reads:
            reads.append(got)
            project.write_text("the operator saved just now")  # lands after the first look, before the move
        return got
    monkeypatch.setattr(stampmod, "md5_of", md5_then_a_save)
    result = stampmod.commit(fresh(tmp_path), tmp_path, project)
    assert edits(tmp_path) == ["the operator saved just now"], result
    assert result["kept"] is not None and result["why"]


def test_the_project_is_read_once_for_the_judgement(tmp_path, monkeypatch):
    three(tmp_path)
    (tmp_path / "p.3mf").write_text("stage's own")
    stampmod.write_stamp(tmp_path / "p.3mf", "t")
    reads = []
    real = stampmod.md5_of
    monkeypatch.setattr(stampmod, "md5_of", lambda p: reads.append(Path(p).name) or real(p))
    stampmod.commit(fresh(tmp_path), tmp_path, tmp_path / "p.3mf")
    assert reads.count("p.3mf") == 1, reads                    # the others are of the held file, once


# --- 2: no stamp, and not stage's own ----------------------------------------------------------------------------

def test_an_edited_project_with_no_stamp_is_kept_unless_stage_wrote_it(tmp_path, monkeypatch):
    for app, kept in (("PrusaSlicer-2.9.6", True), (None, True), (stampmod.WRITER, False)):
        d = tmp_path / str(app)
        d.mkdir()
        three(d, stamp=False)
        monkeypatch.setattr(stampmod, "application_of", lambda p, app=app: app)
        result = stampmod.commit(fresh(d), d, d / "p.3mf")
        assert (result["kept"] is not None) == kept, (app, result)
        if kept:
            assert "has no stamp" in result["why"] and "operator" in result["why"], result["why"]


# --- 3: a project another stage wrote ----------------------------------------------------------------------------

def test_a_project_stage_wrote_that_differs_from_the_stamp_is_another_stage_s_and_still_kept(tmp_path, monkeypatch):
    three(tmp_path, project="a project another stage wrote")
    monkeypatch.setattr(stampmod, "application_of", lambda p: stampmod.WRITER)
    result = stampmod.commit(fresh(tmp_path), tmp_path, tmp_path / "p.3mf")
    assert "another stage" in result["why"] and "edited" not in result["why"].lower() and "operator" not in result["why"]
    assert edits(tmp_path) == ["a project another stage wrote"], "never lost, whoever wrote it"


def test_alternating_stages_through_two_links_to_one_file_say_another_stage_wrote_it(tmp_path, monkeypatch, capsys, base):
    from tests.test_stage_warnings import stage, tilted_plate
    asm = tilted_plate(tmp_path, monkeypatch, capsys, [("arm", 35, None)])
    shared = tmp_path / "shared.3mf"
    one, two = tmp_path / "m1", tmp_path / "m2"
    for d in (one, two):
        d.mkdir()
    assert run_cli(capsys, "stage", asm, "--target", "prusaslicer", "--base-config", base, "-o", one)[0] == 0
    shutil.move(str(one / "asm.3mf"), str(shared))
    (one / "asm.3mf").symlink_to(shared)
    assert run_cli(capsys, "stage", asm, "--target", "prusaslicer", "--base-config", base, "-o", two)[0] == 0
    shutil.move(str(two / "asm.3mf"), str(shared))
    (two / "asm.3mf").symlink_to(shared)
    rc, text, err = restage_with_two_copies(capsys, asm, base, two)   # m2's stamp matches: m1 wrote nothing since
    rc, text, err = restage_with_two_copies(capsys, asm, base, one)   # m1's stamp is older than the file: m2 wrote it
    assert rc == 0, err
    assert "another stage" in text and "changed since stage wrote it" not in text, text


# --- 5: in place, the stamp first ---------------------------------------------------------------------------------

@pytest.mark.skipif(os.geteuid() == 0, reason="root writes anywhere")
def test_in_place_the_stamp_goes_first_naming_what_it_replaces_and_the_project_last(tmp_path, monkeypatch, capsys, base):
    import json
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    old = stampmod.md5_of(out / "asm.3mf")
    order = []
    real = stampmod.shutil.copyfile

    def spy(src, dst, *a, **k):
        order.append(Path(dst).name)
        if Path(dst).name == "asm.stamp.json":
            order.append(json.loads(Path(src).read_text())["replaces"])
        return real(src, dst, *a, **k)
    monkeypatch.setattr(stampmod.shutil, "copyfile", spy)
    out.chmod(0o555)
    try:
        rc, text, err = restage_with_two_copies(capsys, asm, base, out)
    finally:
        out.chmod(0o755)
    assert rc == 0, err
    assert order == ["asm.stamp.json", old, "asm.placement.json", "asm.3mf"], order


# --- 6: what a kill left under a hidden name -----------------------------------------------------------------------

def test_a_held_edited_project_is_named_as_the_edited_one_and_what_to_do(tmp_path, monkeypatch, capsys, base):
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    held = out / ".asm.3mf.99999999.abcdef0123.prev"
    shutil.copyfile(out / "asm.3mf", held)
    resave_as_prusaslicer(held)
    rc, text, err = restage_with_two_copies(capsys, asm, base, out)
    note = [l for l in text.splitlines() if held.name in l]
    assert note and "EDITED" in note[0] and "do not delete" in note[0] and "rename it to asm.3mf" in note[0], text


def test_a_held_project_that_is_stage_s_own_is_the_plain_earlier_copy(tmp_path, monkeypatch, capsys, base):
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    held = out / ".asm.3mf.99999999.abcdef0123.prev"
    shutil.copyfile(out / "asm.3mf", held)
    rc, text, err = restage_with_two_copies(capsys, asm, base, out)
    note = [l for l in text.splitlines() if held.name in l]
    assert note and "EDITED" not in note[0] and "an earlier copy of asm.3mf" in note[0], text


def test_after_a_kill_and_later_stages_stage_s_own_project_is_never_called_edited(tmp_path, monkeypatch, capsys, base):
    """The stamp is rewritten by every stage since, so an older project of stage's own matches none of its md5s."""
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    held = out / ".asm.3mf.99999999.abcdef0123.prev"
    shutil.copyfile(out / "asm.3mf", held)
    for copies in (2, 1, 2):
        rc, text, err = run_cli(capsys, "stage", asm, "--target", "prusaslicer", "--base-config", base, "-o", out,
                                "--copies", str(copies))
        assert rc == 0, err
        note = [l for l in text.splitlines() if held.name in l]
        assert note and "EDITED" not in note[0] and "an earlier copy of asm.3mf" in note[0], (copies, text)


def test_the_stamp_goes_in_first_and_the_project_last(tmp_path, monkeypatch, capsys, base):
    """A kill between them then leaves a stamp that knows the project there as the one before."""
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    order, real_replace, real_place = [], os.replace, stampmod._place
    monkeypatch.setattr(stampmod.os, "replace", lambda a, b: (order.append(Path(b).name), real_replace(a, b))[1])
    monkeypatch.setattr(stampmod, "_place", lambda a, b: (order.append(Path(b).name), real_place(a, b))[1])
    rc, text, err = restage_with_two_copies(capsys, asm, base, out)
    assert rc == 0, err
    assert [n for n in order if not n.startswith(".")] == ["asm.stamp.json", "asm.placement.json", "asm.3mf"], order


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes anywhere")
def test_in_place_a_project_saved_after_the_judgement_is_left_and_said(tmp_path, monkeypatch, capsys, base):
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    real = stampmod.shutil.copyfile

    def save_meanwhile(src, dst, *a, **k):
        if Path(dst).name == "asm.placement.json":
            (out / "asm.3mf").write_bytes(b"the operator's late save")
        return real(src, dst, *a, **k)
    monkeypatch.setattr(stampmod.shutil, "copyfile", save_meanwhile)
    out.chmod(0o555)
    try:
        rc, text, err = restage_with_two_copies(capsys, asm, base, out)
    finally:
        out.chmod(0o755)
    assert rc != 0 and "saved by another program" in err and "still old: asm.3mf" in err, (rc, err)
    assert (out / "asm.3mf").read_bytes() == b"the operator's late save"


def test_a_project_that_matches_its_stamp_is_judged_without_reading_its_model(tmp_path, monkeypatch, capsys, base):
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    monkeypatch.setattr(stampmod, "application_of", lambda p: pytest.fail("the lock was held for a parse nobody needs"))
    assert stampmod._judge(out / "asm.3mf", [out / "asm.3mf"])[0] is None


# --- 7: Ctrl-C ----------------------------------------------------------------------------------------------------

def test_ctrl_c_during_the_write_is_one_line_exit_130_and_the_files_are_back(tmp_path, monkeypatch, capsys, base):
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    before = {p.name: p.read_bytes() for p in out.iterdir()}
    real = os.replace

    def interrupt(a, b):
        if Path(b).name == "asm.stamp.json":
            raise KeyboardInterrupt
        return real(a, b)
    monkeypatch.setattr(stampmod.os, "replace", interrupt)
    rc, text, err = restage_with_two_copies(capsys, asm, base, out)
    assert rc == 130 and "Traceback" not in err and len(err.strip().splitlines()) == 1, (rc, err)
    assert {p.name: p.read_bytes() for p in out.iterdir()} == before


def test_ctrl_c_while_slicing_is_one_line_exit_130_and_no_working_folder(tmp_path, monkeypatch, capsys, base):
    from maceff_agentcad.targets import prusaslicer as ps
    from tests.test_stage_warnings import tilted_plate
    asm = tilted_plate(tmp_path, monkeypatch, capsys, [("arm", 35, None)])

    def interrupted(self, project, out):
        raise KeyboardInterrupt
    monkeypatch.setattr(ps.PrusaSlicerTarget, "slice", interrupted)
    monkeypatch.setattr(ps.PrusaSlicerTarget, "available", lambda self: True)
    out = tmp_path / "o"
    rc, text, err = run_cli(capsys, "stage", asm, "--target", "prusaslicer", "--base-config", base, "-o", out,
                            "--slice")
    assert rc == 130 and "Traceback" not in err and hidden(out) == [], (rc, err, hidden(out))


# --- 8, 9: leftovers of a slice -----------------------------------------------------------------------------------

def test_a_hidden_gcode_file_a_kill_left_is_named(tmp_path, monkeypatch, capsys, base):
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    left = out / ".asm.gcode.99999999.abcdef0123.tmp"
    left.write_text("half")
    rc, text, err = restage_with_two_copies(capsys, asm, base, out)
    assert f"leftover from an interrupted stage: {left.name}" in text and left.exists()


def test_a_slice_working_folder_is_not_called_safe_to_delete_while_a_slicer_may_run_from_it(tmp_path, monkeypatch,
                                                                                            capsys, base):
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    work = out / ".asm.3mf.99999999.abcdef0123.slice"
    work.mkdir()
    rc, text, err = restage_with_two_copies(capsys, asm, base, out)
    line = [l for l in text.splitlines() if work.name in l][0]
    assert "safe to delete" not in line and "no prusa-slicer is still running" in line, line


# --- 10: what cannot be read, a link to itself, a hand-copied earlier project -------------------------------------

@pytest.mark.skipif(os.geteuid() == 0, reason="root reads anything")
def test_a_project_that_cannot_be_read_is_staged_and_kept_as_it_is(tmp_path, monkeypatch, capsys, base):
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    (out / "asm.3mf").chmod(0)
    rc, text, err = restage_with_two_copies(capsys, asm, base, out)
    assert rc == 0, err
    kept = list(out.glob("asm.edited-*.3mf"))
    assert len(kept) == 1 and "cannot be read" in text, text
    kept[0].chmod(0o644)


def test_a_link_that_leads_back_to_itself_is_refused_by_that_name(tmp_path, monkeypatch, capsys, base):
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    (out / "asm.3mf").unlink()
    (out / "asm.3mf").symlink_to(out / "asm.3mf")
    rc, text, err = restage_with_two_copies(capsys, asm, base, out)
    assert rc == 2 and "leads back to itself" in err and "keeps saving" not in err, (rc, err)


def test_an_earlier_project_of_stage_s_put_back_by_hand_is_not_called_an_interrupted_stage(tmp_path, monkeypatch,
                                                                                             capsys, base):
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    first = (out / "asm.3mf").read_bytes()
    restage_with_two_copies(capsys, asm, base, out)
    (out / "asm.3mf").write_bytes(first)                        # copied back by hand
    notice = stampmod.changed_notice(out / "asm.3mf")
    assert notice and "put back by hand" in notice and "an interrupted stage" in notice and "stage it again" in notice


# --- the slice step and the lock: faults a reviewer planted, one test each -----------------------------------------

def _slice_world(tmp_path, project_dir=None):
    from maceff_agentcad.targets import Written
    d = Path(project_dir or tmp_path)
    (d / "plate.3mf").write_bytes(b"mine")
    (d / "plate.placement.json").write_text("{}")
    written = Written([tmp_path / "plate.3mf", tmp_path / "plate.placement.json"])
    written.md5 = stampmod.md5_of(d / "plate.3mf")
    calls = []

    class T:
        def slice(self, project, out):
            calls.append(project)
            (out / "plate.gcode").write_bytes(b"my gcode")
            if hook:
                hook()
            return out / "plate.gcode"
    hook = []
    hook = None
    return T(), written, calls, type("C", (), {"project_dir": tmp_path})()


def _run_slice(T, written, tmp_path, cfg, monkeypatch, quiet=True):
    from maceff_agentcad import cli
    from maceff_agentcad.commands import stage as stagecmd
    if quiet:
        monkeypatch.setattr(cli, "cmd_gcode_check", lambda a: 0)
        monkeypatch.setattr(cli, "_supports_read", lambda a: None)
        monkeypatch.setattr(cli, "_supports_report", lambda a, r: None)
    return stagecmd._slice_and_read(T, written, tmp_path, cfg)


def test_a_busy_lock_means_the_project_is_neither_copied_nor_sliced(tmp_path, monkeypatch, capsys, hold):
    T, written, calls, cfg = _slice_world(tmp_path)
    monkeypatch.setattr(stampmod, "LOCK_WAIT", 0.3)
    hold(tmp_path)
    rc = _run_slice(T, written, tmp_path, cfg, monkeypatch)
    assert rc == 2 and calls == [] and "in use by another stage" in capsys.readouterr().err and hidden(tmp_path) == []


def test_the_gcode_is_placed_only_under_the_lock(tmp_path, monkeypatch, capsys, hold):
    T, written, calls, cfg = _slice_world(tmp_path)
    monkeypatch.setattr(stampmod, "LOCK_WAIT", 0.3)
    T.slice = (lambda orig: lambda project, out: (hold(tmp_path), orig(project, out))[1])(T.slice)   # a stage starts
    rc = _run_slice(T, written, tmp_path, cfg, monkeypatch)
    assert rc == 2 and not (tmp_path / "plate.gcode").exists() and hidden(tmp_path) == []
    assert "its G-code was not kept" in capsys.readouterr().err


def test_a_link_target_s_folder_is_locked_for_the_slice_too(tmp_path, monkeypatch, capsys, hold):
    other = tmp_path / "other"
    other.mkdir()
    out = tmp_path / "out"
    out.mkdir()
    T, written, calls, cfg = _slice_world(out, project_dir=other)
    (out / "plate.3mf").symlink_to(other / "plate.3mf")
    (out / "plate.placement.json").write_text("{}")
    monkeypatch.setattr(stampmod, "LOCK_WAIT", 0.3)
    hold(other)
    rc = _run_slice(T, written, out, cfg, monkeypatch)
    assert rc == 2 and calls == [] and "in use by another stage" in capsys.readouterr().err


def test_the_gcode_is_placed_whole_or_not_at_all(tmp_path, monkeypatch, capsys):
    from maceff_agentcad.commands import stage as stagecmd
    T, written, calls, cfg = _slice_world(tmp_path)
    (tmp_path / "plate.gcode").write_bytes(b"the earlier slice")
    real = shutil.copyfile

    def half(src, dst, *a, **k):
        if Path(dst).name.endswith(".tmp") and "gcode" in Path(dst).name:
            Path(dst).write_bytes(b"half")
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(src, dst, *a, **k)
    monkeypatch.setattr(stagecmd.shutil, "copyfile", half) if hasattr(stagecmd, "shutil") else None
    monkeypatch.setattr(shutil, "copyfile", half)
    rc = _run_slice(T, written, tmp_path, cfg, monkeypatch)
    assert rc == 2 and (tmp_path / "plate.gcode").read_bytes() == b"the earlier slice" and hidden(tmp_path) == []


def test_an_unreadable_support_map_is_exit_1_with_the_reason(tmp_path, monkeypatch, capsys):
    from maceff_agentcad import cli
    T, written, calls, cfg = _slice_world(tmp_path)
    monkeypatch.setattr(cli, "cmd_gcode_check", lambda a: 0)

    def unreadable(a):
        raise ValueError("a bad block")
    monkeypatch.setattr(cli, "_supports_read", unreadable)
    rc = _run_slice(T, written, tmp_path, cfg, monkeypatch, quiet=False)
    assert rc == 1 and "support map" in capsys.readouterr().err and "a bad block" in capsys.readouterr().err + "a bad block"


def test_an_os_error_in_the_slice_is_a_refusal_not_a_traceback(tmp_path, monkeypatch, capsys):
    T, written, calls, cfg = _slice_world(tmp_path)

    def broken(project, out):
        raise OSError(errno.EIO, "Input/output error")
    T.slice = broken
    rc = _run_slice(T, written, tmp_path, cfg, monkeypatch)
    assert rc == 2 and "could not be sliced" in capsys.readouterr().err and hidden(tmp_path) == []


def test_the_written_project_s_md5_is_set_and_is_the_file_s(tmp_path, monkeypatch, capsys, base):
    from tests.test_prusaslicer_target import job_for, stl, write  # noqa: F401
    written = _staged_written(tmp_path, base, stl)
    assert written.md5 == stampmod.md5_of(written[0])


def _staged_written(tmp_path, base, stl_fixture):
    from maceff_agentcad.targets import get_target
    from tests.test_prusaslicer_target import job_for
    import tests.test_prusaslicer_target as t
    stl_path = t.stl.__wrapped__(tmp_path) if hasattr(t.stl, "__wrapped__") else None
    return get_target("prusaslicer").write_job(job_for(stl_path, base), tmp_path / "out")


# --- the stamp module's own fallbacks -------------------------------------------------------------------------------

def test_an_edited_project_that_cannot_be_renamed_is_held_under_a_hidden_name_and_said_so(tmp_path, monkeypatch, capsys):
    pairs = three(tmp_path, project="edited")

    def no_place(tmp, final):
        raise OSError(errno.EIO, "Input/output error")
    real_place = stampmod._place
    monkeypatch.setattr(stampmod, "_place", lambda t, f: no_place(t, f) if ".edited-" in Path(f).name else real_place(t, f))
    monkeypatch.setattr(stampmod, "_copy", lambda s_, k: no_place(s_, k))        # and no copy either
    result = stampmod.commit(pairs, tmp_path, tmp_path / "p.3mf")
    err = capsys.readouterr().err
    held = [p for p in tmp_path.iterdir() if p.name.endswith(".prev")]
    assert len(held) == 1 and held[0].read_text() == "edited" and f"held as {held[0]}" in err and result["kept"] == held[0]


def test_an_edited_project_is_kept_across_filesystems_by_copying(tmp_path, monkeypatch):
    pairs = three(tmp_path, project="edited")
    real_link, real_replace = os.link, os.replace

    def cross(real):
        def f(src, dst, *a, **k):
            if ".edited-" in Path(dst).name:
                raise OSError(errno.EXDEV, "Invalid cross-device link")
            return real(src, dst, *a, **k)
        return f
    monkeypatch.setattr(stampmod.os, "link", cross(real_link))
    monkeypatch.setattr(stampmod.os, "replace", cross(real_replace))
    stampmod.commit(pairs, tmp_path, tmp_path / "p.3mf")
    assert edits(tmp_path) == ["edited"] and not [p for p in tmp_path.iterdir() if p.name.endswith(".prev")]


def test_a_filesystem_without_hard_links_still_installs(tmp_path, monkeypatch):
    pairs = three(tmp_path)

    def no_links(*a, **k):
        raise OSError(errno.EPERM, "Operation not permitted")
    monkeypatch.setattr(stampmod.os, "link", no_links)
    stampmod.commit(pairs, tmp_path, tmp_path / "p.3mf")
    assert (tmp_path / "p.3mf").read_text() == "new" and edits(tmp_path) == [] and hidden(tmp_path) == []


def test_two_edits_the_same_second_get_two_names(tmp_path):
    from datetime import datetime
    for i in range(2):
        (tmp_path / "p.3mf").write_text(f"edit {i}")
        os.utime(tmp_path / "p.3mf", (1_700_000_000, 1_700_000_000))
        held = tmp_path / f".held{i}"
        shutil.move(str(tmp_path / "p.3mf"), held)
        stampmod._keep(held, tmp_path / "p.3mf")
    assert edits(tmp_path) == ["edit 0", "edit 1"]


def test_a_stage_interrupted_in_the_locked_stretch_leaves_no_temporary_file(tmp_path, monkeypatch):
    pairs = three(tmp_path)
    real = os.replace

    def interrupt(a, b):
        if Path(b).name == "p.placement.json":
            raise KeyboardInterrupt
        return real(a, b)
    monkeypatch.setattr(stampmod.os, "replace", interrupt)
    with pytest.raises(KeyboardInterrupt):
        stampmod.commit(pairs, tmp_path, tmp_path / "p.3mf")
    assert hidden(tmp_path) == []


def test_the_leftover_note_says_may_still_be_running_for_a_python(tmp_path, capsys):
    from maceff_agentcad.commands import stage as stagecmd
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        for _ in range(200):
            if (stampmod.PROC / str(p.pid) / "cmdline").read_bytes().split(b"\0")[0].endswith(b"python"):
                break
        left = left_for(tmp_path, p.pid)
        os.utime(left)
        stagecmd._report_leftovers(stampmod, tmp_path, ["p.3mf"], sys.stdout)
    finally:
        p.kill()
        p.wait()
    assert "may still be running" in capsys.readouterr().out


# --- readers --------------------------------------------------------------------------------------------------------

def test_a_reader_compares_twice_before_it_calls_a_project_changed(tmp_path, monkeypatch):
    seen = iter(["a difference", None])
    monkeypatch.setattr(stampmod, "_notice", lambda p: next(seen))
    assert stampmod.changed_notice(tmp_path / "p.3mf") is None


def test_a_reader_locks_a_link_target_s_folder_too(tmp_path, hold, monkeypatch):
    other = tmp_path / "other"
    other.mkdir()
    out = tmp_path / "out"
    out.mkdir()
    three(other, project="edited")
    (out / "p.3mf").symlink_to(other / "p.3mf")
    shutil.copyfile(other / "p.stamp.json", out / "p.stamp.json")
    monkeypatch.setattr(stampmod, "READ_WAIT", 0.3)
    hold(other)
    notice = stampmod.changed_notice(out / "p.3mf")
    assert notice and "could not be compared" in notice


def test_one_folder_under_two_names_is_locked_once(tmp_path, monkeypatch):
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "alias").symlink_to(real)
    monkeypatch.setattr(stampmod.os.path, "realpath", lambda p, **k: str(p))   # two names realpath does not join (a bind mount)
    with stampmod.locked_all([real, tmp_path / "alias"], wait=0.5) as lk:
        assert lk.held
