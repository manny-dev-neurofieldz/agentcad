"""The locked stretch of stage (maceff_agentcad.targets.stamp.commit), what readers do around it, and the checks of
leftovers, the slicer-defaults cache and gcode check that came with it. The lock is a real flock, so the tests that
matter hold it from a separate process."""

import itertools
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from maceff_agentcad.targets import prusaslicer_presets as presets
from maceff_agentcad.targets import stamp as stampmod
from tests import targetfixtures as tf
from tests.gcode_fixtures import run_cli
from tests.test_prusaslicer_target import base  # noqa: F401
from tests.test_stage_stamp import resave_as_prusaslicer, restage_with_two_copies, staged_and_edited
from tests.test_stage_warnings import stage, tilted_plate  # noqa: F401

HOLDER = ("import fcntl, os, sys\n"
          "fd = os.open(sys.argv[1], os.O_RDONLY)\n"
          "fcntl.flock(fd, fcntl.LOCK_SH if sys.argv[2] == 'sh' else fcntl.LOCK_EX)\n"
          "print('ready', flush=True)\n"
          "sys.stdin.read()\n")


@pytest.fixture
def hold():
    """hold(folder, mode='ex') -> a separate process holding a flock on the folder until it is closed or killed."""
    procs = []

    def start(folder, mode="ex"):
        p = subprocess.Popen([sys.executable, "-c", HOLDER, str(folder), mode], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, text=True)
        assert p.stdout.readline().strip() == "ready"
        procs.append(p)
        return p
    yield start
    for p in procs:
        p.kill()
        p.wait()


def pair(tmp_path, name="p.3mf", new="new", old="old"):
    (tmp_path / name).write_text(old)
    (tmp_path / f"{name}.tmp").write_text(new)
    return [(tmp_path / f"{name}.tmp", tmp_path / name)]


def hidden(folder):
    return sorted(p.name for p in Path(folder).iterdir() if p.name.startswith("."))


# --- the lock ---------------------------------------------------------------------------------------------------

def test_a_stage_waits_for_a_holder_in_another_process_says_so_once_and_then_goes_on(tmp_path, hold, monkeypatch):
    holder = hold(tmp_path)
    said = []
    pairs = pair(tmp_path)
    import threading
    threading.Timer(0.6, holder.stdin.close).start()
    t0 = time.monotonic()
    stampmod.commit(pairs, tmp_path, tmp_path / "p.3mf", say=said.append)
    assert time.monotonic() - t0 >= 0.5, "it waited for the other process"
    assert (tmp_path / "p.3mf").read_text() == "new" and len(said) == 1 and str(tmp_path) in said[0], said


def test_a_lock_that_stays_taken_is_a_plain_refusal_and_leaves_no_temporary_file(tmp_path, monkeypatch, capsys, base,
                                                                                hold):
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    before = {p.name: p.read_bytes() for p in out.iterdir()}
    monkeypatch.setattr(stampmod, "LOCK_WAIT", 0.3)
    hold(out)
    rc, text, err = restage_with_two_copies(capsys, asm, base, out)
    assert rc == 2 and "Traceback" not in err and str(out) in err and "in use by another stage" in err, (rc, err)
    assert {p.name: p.read_bytes() for p in out.iterdir()} == before, "nothing written, no temporary file left"


def test_the_lock_is_gone_when_its_holder_is_killed(tmp_path, hold):
    holder = hold(tmp_path)
    holder.kill()
    holder.wait()
    t0 = time.monotonic()
    with stampmod.locked(tmp_path, wait=2) as lk:
        assert lk.held
    assert time.monotonic() - t0 < 1 and list(tmp_path.iterdir()) == [], "no lock file whose existence is the lock"


def test_the_in_place_install_is_under_the_lock_too(tmp_path, hold, monkeypatch):
    (tmp_path / "p.3mf").write_text("old")
    (tmp_path / "src").write_text("new")
    hold(tmp_path)
    monkeypatch.setattr(stampmod, "LOCK_WAIT", 0.3)
    with pytest.raises(stampmod.Busy):
        stampmod.commit([(tmp_path / "src", tmp_path / "p.3mf")], tmp_path, tmp_path / "p.3mf", in_place=True)
    assert (tmp_path / "p.3mf").read_text() == "old"


def test_a_folder_that_cannot_be_opened_is_staged_unlocked_and_says_so(tmp_path, monkeypatch):
    pairs = pair(tmp_path)
    real = os.open

    def deny(path, flags, *a, **k):
        if Path(path) == tmp_path:
            raise PermissionError(13, "Permission denied")
        return real(path, flags, *a, **k)
    monkeypatch.setattr(stampmod.os, "open", deny)
    result = stampmod.commit(pairs, tmp_path, tmp_path / "p.3mf")
    assert (tmp_path / "p.3mf").read_text() == "new"
    assert len(result["notes"]) == 1 and "could not be locked" in result["notes"][0] and "Permission denied" in result["notes"][0]


def test_a_reader_that_never_gets_the_lock_says_it_could_not_compare(tmp_path, monkeypatch, capsys, base, hold):
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    resave_as_prusaslicer(out / "asm.3mf")
    monkeypatch.setattr(stampmod, "READ_WAIT", 0.3)
    hold(out)
    t0 = time.monotonic()
    notice = stampmod.changed_notice(out / "asm.3mf")
    assert 0.25 <= time.monotonic() - t0 < 2
    assert "could not be compared" in notice and "written by" not in notice, "half a stage's work is no proof of an edit"


def test_two_readers_share_the_lock(tmp_path, hold):
    hold(tmp_path, "sh")
    t0 = time.monotonic()
    with stampmod.locked(tmp_path, shared=True, wait=2) as lk:
        assert lk.held
    assert time.monotonic() - t0 < 1


def test_a_reader_never_sees_the_project_between_the_stage_s_renames(tmp_path, monkeypatch, capsys, base):
    """gcode check, or the next stage, takes the shared lock: while one stage has placed the stamp and not yet the
    project, it waits instead of calling the project edited."""
    import threading
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    new = out / ".new.3mf"
    shutil.copyfile(out / "asm.3mf", new)
    (out / "asm.3mf").write_bytes(b"x")                        # a project that does not match its stamp
    stampmod.write_stamp(new, "t", dest=out / ".new.stamp", name="asm.3mf")
    pairs = [(new, out / "asm.3mf"), (out / ".new.stamp", out / "asm.stamp.json")]
    placed, go = threading.Event(), threading.Event()
    real = os.replace

    def slow(a, b):
        real(a, b)
        if Path(b).name == "asm.stamp.json":
            placed.set()
            go.wait(3)
    monkeypatch.setattr(stampmod.os, "replace", slow)
    t = threading.Thread(target=stampmod.commit, args=(pairs, out, out / "asm.3mf"))
    t.start()
    assert placed.wait(5)
    seen = []
    r = threading.Thread(target=lambda: seen.append(stampmod.changed_notice(out / "asm.3mf")))
    r.start()
    time.sleep(0.5)
    assert not seen, "the reader is still waiting for the stage's renames"
    go.set()
    t.join()
    r.join()
    assert seen == [None], seen


# --- the one locked stretch: what an edited project goes through ---------------------------------------------------

def test_a_project_resaved_while_stage_builds_is_kept_not_lost(tmp_path, monkeypatch, capsys, base):
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    real = stampmod.write_stamp

    def resave_during_build(*a, **k):
        resave_as_prusaslicer(out / "asm.3mf")                 # the operator saves while stage is building
        return real(*a, **k)
    monkeypatch.setattr(stampmod, "write_stamp", resave_during_build)
    edited = None

    def remember(*a, **k):
        nonlocal edited
        edited = (out / "asm.3mf").read_bytes()
        return real(*a, **k)
    resave_as_prusaslicer(out / "asm.3mf")
    rc, text, err = restage_with_two_copies(capsys, asm, base, out)
    kept = list(out.glob("asm.edited-*.3mf"))
    assert rc == 0 and len(kept) == 1 and b"PrusaSlicer" in kept[0].read_bytes(), (rc, err, text)
    assert f"kept as {kept[0].name} in {out}" in text, text


def too_low(base):
    """The base configuration for a printer 5 mm high: the target itself refuses the job, when the bed is checked."""
    return tf.write_ini(base.with_name("low.ini"), tf.synthetic_config(max_print_height="5"))


def test_a_run_that_is_refused_touches_nothing_even_over_an_edited_project(tmp_path, monkeypatch, capsys, base):
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    resave_as_prusaslicer(out / "asm.3mf")
    before = {p.name: p.read_bytes() for p in out.iterdir()}
    moves = []
    for owner, name in ((Path, "rename"), (os, "replace"), (shutil, "copyfile"), (os, "rename")):
        real = getattr(owner, name)
        monkeypatch.setattr(owner, name, lambda *a, _r=real, _n=name, **k: moves.append((_n, a[:2])) or _r(*a, **k))
    rc, text, err = run_cli(capsys, "stage", asm, "--target", "prusaslicer", "--base-config", too_low(base), "-o", out)
    assert rc == 2 and "over the 5 mm the printer prints" in err, (rc, err)
    assert not [m for m in moves if str(out) in str(m[1])], moves
    assert {p.name: p.read_bytes() for p in out.iterdir()} == before


def test_a_failure_inside_the_locked_stretch_puts_the_edited_project_back_and_removes_its_copy(
        tmp_path, monkeypatch, capsys, base):
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    resave_as_prusaslicer(out / "asm.3mf")
    before = {p.name: p.read_bytes() for p in out.iterdir()}
    real = os.replace

    def fail_at_the_stamp(a, b):
        if Path(b).name == "asm.stamp.json" and Path(a).name.endswith(".tmp"):
            raise OSError(5, "Input/output error")
        return real(a, b)
    monkeypatch.setattr(stampmod.os, "replace", fail_at_the_stamp)
    rc, text, err = restage_with_two_copies(capsys, asm, base, out)
    assert rc == 2, err
    assert {p.name: p.read_bytes() for p in out.iterdir()} == before, "old trio whole, no copy, nothing hidden"


def test_a_linked_placement_and_stamp_stay_links_and_their_targets_are_updated(tmp_path, monkeypatch, capsys, base):
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    real = tmp_path / "elsewhere"
    real.mkdir()
    for n in ("asm.placement.json", "asm.stamp.json"):
        shutil.move(str(out / n), str(real / n))
        (out / n).symlink_to(real / n)
    old = (real / "asm.placement.json").read_text()
    rc, text, err = restage_with_two_copies(capsys, asm, base, out)
    assert rc == 0, err
    assert (out / "asm.placement.json").is_symlink() and (out / "asm.stamp.json").is_symlink()
    assert (real / "asm.placement.json").read_text() != old
    assert stampmod.changed_notice(out / "asm.3mf") is None


def test_a_folder_that_can_be_written_but_not_listed_is_staged_with_two_notes(tmp_path, monkeypatch, capsys, base):
    if os.geteuid() == 0:
        pytest.skip("root lists anything")
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    out.chmod(0o311)
    try:
        rc, text, err = restage_with_two_copies(capsys, asm, base, out)
    finally:
        out.chmod(0o755)
    assert rc == 0, err
    assert "could not be locked" in text + err and "cannot be listed here" in text, (text, err)


def test_a_failed_restage_still_names_the_leftovers(tmp_path, monkeypatch, capsys, base):
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    left = out / ".asm.3mf.99999999.abcdef0123.prev"
    left.write_text("earlier copy")
    rc, text, err = run_cli(capsys, "stage", asm, "--target", "prusaslicer", "--base-config", too_low(base), "-o", out)
    assert rc == 2 and f"leftover from an interrupted stage: {left.name}" in err, (rc, err)


def three(folder, stamp=True, project="stage's own", name="p"):
    """A project of stage's with its placement and stamp, and the (temporary, final) pairs of the next stage."""
    (folder / f"{name}.3mf").write_text("stage's own")
    (folder / f"{name}.placement.json").write_text("old placement")
    if stamp:
        stampmod.write_stamp(folder / f"{name}.3mf", "t")
    (folder / f"{name}.3mf").write_text(project)
    return fresh(folder, name)


def fresh(folder, name="p", new="new"):
    finals = [folder / f"{name}.3mf", folder / f"{name}.placement.json", folder / f"{name}.stamp.json"]
    tmps = [stampmod.unique_name(stampmod.real_target(f)) for f in finals]
    tmps[0].write_text(new)
    tmps[1].write_text(f"{new} placement")
    stampmod.write_stamp(tmps[0], "t", dest=tmps[2], name=finals[0].name)
    return list(zip(tmps, [stampmod.real_target(f) for f in finals]))


def edits(folder):
    return sorted(p.read_text() for p in Path(folder).glob("*.edited-*"))


KILLED = ("import os, signal, sys\n"
          "from pathlib import Path\n"
          "from tests.test_stage_lock import fresh\n"
          "from maceff_agentcad.targets import stamp\n"
          "folder, at, n = Path(sys.argv[1]), int(sys.argv[2]), 0\n"
          "pairs = fresh(folder)\n"
          "def step(real):\n"
          "    def run(*a, **k):\n"
          "        global n\n"
          "        n += 1\n"
          "        if n == at: os.kill(os.getpid(), signal.SIGKILL)\n"
          "        return real(*a, **k)\n"
          "    return run\n"
          "for name in ('replace', 'link'): setattr(os, name, step(getattr(os, name)))\n"
          "Path.unlink = step(Path.unlink)\n"
          "stamp.commit(pairs, folder, folder / 'p.3mf')\n")


@pytest.mark.parametrize("project", ["stage's own", "the operator's edit"])
def test_a_kill_at_any_step_loses_no_edit_and_invents_none(tmp_path, project):
    """The stage is killed before its first, second, ... file operation; then a second stage runs to its end."""
    root = Path(stampmod.__file__).parents[2]
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(root), str(Path(__file__).parents[1])])}
    for at in range(1, 40):
        folder = tmp_path / str(at)
        folder.mkdir()
        stampmod.discard([t for t, _ in three(folder, project=project)])
        done = subprocess.run([sys.executable, "-c", KILLED, str(folder), str(at)], env=env, capture_output=True, text=True)
        survived = [p.read_text() for p in folder.iterdir() if p.is_file()]
        assert project == "stage's own" or project in survived, f"step {at}: the edit is gone"
        stampmod.commit(fresh(folder, new="newer"), folder, folder / "p.3mf")
        assert (folder / "p.3mf").read_text() == "newer" and stampmod.changed_notice(folder / "p.3mf") is None
        if project == "stage's own":
            assert edits(folder) == [], f"step {at}: stage's own project was taken for an edit"
        else:
            assert project in [p.read_text() for p in folder.iterdir()], f"step {at}: the edit is gone after the next stage"
        if done.returncode == 0:
            break
        assert done.returncode == -9, done.stderr
    assert at > 8, "the loop reached the end of a whole stage, step by step"


def test_a_project_saved_between_the_judgement_and_the_move_is_kept(tmp_path, monkeypatch):
    pairs = three(tmp_path)
    real = os.replace

    def save_first(a, b):
        if Path(a) == tmp_path / "p.3mf":
            (tmp_path / "p.3mf").write_text("saved just now")
        return real(a, b)
    monkeypatch.setattr(stampmod.os, "replace", save_first)
    result = stampmod.commit(pairs, tmp_path, tmp_path / "p.3mf")
    assert edits(tmp_path) == ["saved just now"] and result["kept"].parent == tmp_path and result["why"] == stampmod.SAVED
    assert (tmp_path / "p.3mf").read_text() == "new" and hidden(tmp_path) == []


@pytest.mark.parametrize("links", [True, False])
def test_a_project_saved_into_the_gap_is_never_replaced(tmp_path, monkeypatch, links):
    """Between moving the old project aside and placing the new one, another program saves its own there."""
    pairs = three(tmp_path, project="edit one")
    real, saved = os.link, []

    def link(a, b):
        if Path(b) == tmp_path / "p.3mf" and not saved:
            saved.append(1)
            (tmp_path / "p.3mf").write_text("edit two")
        if not links:
            raise OSError(1, "Operation not permitted")
        return real(a, b)
    monkeypatch.setattr(stampmod.os, "link", link)
    result = stampmod.commit(pairs, tmp_path, tmp_path / "p.3mf")
    assert edits(tmp_path) == ["edit one", "edit two"] and (tmp_path / "p.3mf").read_text() == "new"
    assert result["why"] == stampmod.CHANGED and any("kept too" in n for n in result["notes"]), result


def test_a_project_that_is_saved_without_end_is_an_error_that_loses_nothing(tmp_path, monkeypatch):
    pairs = three(tmp_path)
    real, n = os.link, []

    def link(a, b):
        if Path(b) == tmp_path / "p.3mf" and len(n) < stampmod._TRIES:
            n.append(1)
            (tmp_path / "p.3mf").write_text(f"save {len(n)}")
        return real(a, b)
    monkeypatch.setattr(stampmod.os, "link", link)
    with pytest.raises(OSError, match="keeps saving"):
        stampmod.commit(pairs, tmp_path, tmp_path / "p.3mf")
    texts = [p.read_text() for p in tmp_path.iterdir()]
    assert all(f"save {i}" in texts for i in range(1, stampmod._TRIES + 1)) and "stage's own" in texts
    assert (tmp_path / "p.placement.json").read_text() == "old placement"


def test_an_interrupt_right_after_a_move_puts_the_project_back(tmp_path, monkeypatch):
    pairs = three(tmp_path, project="edit")
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir() if not p.name.startswith(".")}
    real = os.replace

    def moved_then_interrupted(a, b):
        real(a, b)
        if Path(a) == tmp_path / "p.3mf":
            raise KeyboardInterrupt
    monkeypatch.setattr(stampmod.os, "replace", moved_then_interrupted)
    with pytest.raises(KeyboardInterrupt):
        stampmod.commit(pairs, tmp_path, tmp_path / "p.3mf")
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before


@pytest.mark.parametrize("damage", ["", "{", "[1]", "{}"])
def test_a_project_whose_stamp_cannot_be_read_is_kept_and_the_reason_said(tmp_path, damage):
    pairs = three(tmp_path)
    (tmp_path / "p.stamp.json").write_text(damage)
    result = stampmod.commit(pairs, tmp_path, tmp_path / "p.3mf")
    assert edits(tmp_path) == ["stage's own"] and "cannot be read" in result["why"] and "cannot be told" in result["why"]


def test_a_project_without_a_stamp_is_kept_only_beside_what_an_interrupted_stage_left(tmp_path, monkeypatch):
    monkeypatch.setattr(stampmod, "application_of", lambda p: stampmod.WRITER)     # stage's own, from before stamps
    a, b = tmp_path / "a", tmp_path / "b"
    for d in (a, b):
        d.mkdir()
        three_pairs = three(d, stamp=False)
        if d == b:
            (b / ".p.stamp.json.99999999.abcdef0123.prev").write_text("{}")
        why = stampmod.commit(three_pairs, d, d / "p.3mf")["why"]
        assert (edits(d), bool(why)) == (([], False) if d == a else (["stage's own"], True)), (d, why)


def test_a_project_an_interrupted_stage_left_behind_is_named_as_that(tmp_path):
    pairs = three(tmp_path)
    stampmod._note_replaced(pairs, tmp_path / "p.3mf", stampmod.md5_of(tmp_path / "p.3mf"))
    os.replace(*pairs[2])                                       # the new stamp is in, and then the stage was killed
    notice = stampmod.changed_notice(tmp_path / "p.3mf")
    assert "interrupted" in notice and "stage it again" in notice and "written by" not in notice


def test_two_folders_whose_projects_link_to_one_file_take_turns_there_too(tmp_path, hold, monkeypatch):
    shared, a = tmp_path / "shared", tmp_path / "a"
    shared.mkdir()
    a.mkdir()
    (a / "p.3mf").symlink_to(shared / "p.3mf")
    pairs = three(a)
    holder = hold(shared)                                       # as a stage through b/p.3mf holds it
    monkeypatch.setattr(stampmod, "LOCK_WAIT", 0.3)
    with pytest.raises(stampmod.Busy, match="shared"):
        stampmod.commit(pairs, a, a / "p.3mf")
    holder.kill()
    holder.wait()
    (shared / "p.3mf").write_text("the other folder's stage")
    assert "another folder's link" in stampmod.changed_notice(a / "p.3mf")


def test_several_locks_are_taken_once_each_and_in_one_order(tmp_path, monkeypatch):
    for d in "ab":
        (tmp_path / d).mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "a")
    taken, real = [], stampmod.locked
    monkeypatch.setattr(stampmod, "locked", lambda f, **k: taken.append(Path(f).name) or real(f, **k))
    for order in (["b", "a", "link", "a"], ["link", "b"]):
        with stampmod.locked_all([tmp_path / d for d in order], wait=1) as lk:
            assert lk.held
    assert taken == ["a", "b", "a", "b"]


@pytest.mark.parametrize("mode", [0o000, 0o444])
def test_a_folder_that_cannot_be_entered_is_one_error_line(tmp_path, monkeypatch, capsys, base, mode):
    if os.geteuid() == 0:
        pytest.skip("root enters anything")
    asm, out = staged_and_edited(tmp_path, monkeypatch, capsys, base)
    out.chmod(mode)
    try:
        rc, text, err = restage_with_two_copies(capsys, asm, base, out)
    finally:
        out.chmod(0o755)
    errors = [line for line in err.splitlines() if line.startswith("Error:")]
    assert rc == 2 and "Traceback" not in err and len(errors) == 1 and str(out) in errors[0], (rc, err)


# --- stage --slice: only a project this run wrote ----------------------------------------------------------------

def _slice_case(tmp_path, monkeypatch, capsys, replace_when):
    from maceff_agentcad.commands import stage as stagecmd
    from maceff_agentcad.targets import Written
    project = tmp_path / "plate.3mf"
    project.write_bytes(b"mine")
    written = Written([project])
    written.md5 = stampmod.md5_of(project)

    class T:
        def slice(self, p, out):
            calls.append(p)
            if replace_when == "during":
                project.write_bytes(b"theirs")
            return tmp_path / "plate.gcode"
    calls = []
    if replace_when == "before":
        project.write_bytes(b"theirs")
    cfg = type("C", (), {"project_dir": tmp_path})()
    rc = stagecmd._slice_and_read(T(), written, tmp_path, cfg)
    return rc, calls, capsys.readouterr()


def test_a_project_another_stage_replaced_is_not_sliced(tmp_path, monkeypatch, capsys):
    rc, calls, cap = _slice_case(tmp_path, monkeypatch, capsys, "before")
    assert rc == 1 and calls == [] and "it was replaced since" in cap.err and "not sliced" in cap.err


def test_a_project_replaced_while_it_was_sliced_leaves_the_other_run_s_gcode_alone(tmp_path, monkeypatch, capsys):
    (tmp_path / "plate.gcode").write_bytes(b"the other run's")
    rc, calls, cap = _slice_case(tmp_path, monkeypatch, capsys, "during")
    assert rc == 1 and len(calls) == 1 and "it was replaced since" in cap.err and "is not kept" in cap.err
    assert (tmp_path / "plate.gcode").read_bytes() == b"the other run's" and hidden(tmp_path) == []


def test_a_run_slices_and_reads_its_own_files_whatever_happens_beside_them(tmp_path, monkeypatch, capsys):
    """Two runs share one folder: the slicer gets this run's copy, and the G-code that is checked is the one it made."""
    from maceff_agentcad import cli
    from maceff_agentcad.commands import stage as stagecmd
    from maceff_agentcad.targets import Written
    (tmp_path / "plate.3mf").write_bytes(b"mine")
    (tmp_path / "plate.placement.json").write_text("{}")
    (tmp_path / "plate.bgcode").write_bytes(b"an earlier slice")
    written = Written([tmp_path / "plate.3mf", tmp_path / "plate.placement.json"])
    written.md5 = stampmod.md5_of(tmp_path / "plate.3mf")
    read = []

    class T:
        def slice(self, project, out):
            assert project.read_bytes() == b"mine" and project.parent == out != tmp_path
            (out / "plate.gcode").write_bytes(b"my gcode")
            return out / "plate.gcode"

    def check(a):
        (tmp_path / "plate.gcode").write_bytes(b"another run's, placed a moment later")
        read.append(Path(a.file).read_bytes())
        return 0
    monkeypatch.setattr(cli, "cmd_gcode_check", check)
    monkeypatch.setattr(cli, "_supports_read", lambda a: read.append((Path(a.file).read_bytes(), a.stl_root)))
    monkeypatch.setattr(cli, "_supports_report", lambda a, r: None)
    rc = stagecmd._slice_and_read(T(), written, tmp_path, type("C", (), {"project_dir": tmp_path})())
    assert rc == 0 and read == [b"my gcode", (b"my gcode", str(tmp_path))]
    assert f"sliced: {tmp_path / 'plate.gcode'}" in capsys.readouterr().out
    assert not (tmp_path / "plate.bgcode").exists() and hidden(tmp_path) == [], "no older slice, no working folder"


@pytest.mark.parametrize("mode, when", [("ex", "before the copy"), ("sh", "before the G-code")])
def test_a_slice_that_waits_for_the_folder_says_so(tmp_path, monkeypatch, capsys, hold, mode, when):
    """A shared lock lets the copy through, and holds up only the G-code."""
    holder = hold(tmp_path, mode)
    real = time.sleep

    def let_go(s):                                  # it was told by now: the first look found the lock taken
        holder.kill()
        real(s)
    monkeypatch.setattr(stampmod.time, "sleep", let_go)
    rc, calls, cap = _slice_case(tmp_path, monkeypatch, capsys, "during")
    assert rc == 1 and len(calls) == 1 and cap.err.count("waiting for it") == 1, when


def test_a_failed_slice_leaves_no_working_folder(tmp_path, capsys):
    from maceff_agentcad.commands import stage as stagecmd
    from maceff_agentcad.targets import TargetError, Written

    class T:
        def slice(self, project, out):
            raise TargetError("PrusaSlicer could not slice plate.3mf (exit 1)")
    (tmp_path / "plate.3mf").write_bytes(b"mine")
    assert stagecmd._slice_and_read(T(), Written([tmp_path / "plate.3mf"]), tmp_path, None) == 2
    assert "could not slice" in capsys.readouterr().err and hidden(tmp_path) == []


# --- leftovers ----------------------------------------------------------------------------------------------------

@pytest.fixture(params=["proc", "ps"])
def looks(request, monkeypatch):
    """Processes are looked up in /proc, and with ps where there is none, as on macOS."""
    if request.param == "ps":
        monkeypatch.setattr(stampmod, "PROC", Path("/no/such/proc"))
        if shutil.which("ps") is None:
            pytest.skip("no ps")
    elif not stampmod.PROC.is_dir():
        pytest.skip("no /proc")


@pytest.fixture
def stage_like(looks):
    """A live process whose command line runs `stage`."""
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)", "stage"])
    for _ in range(200):                            # until the child has exec'd: before that it shows our own command line
        if stampmod.runs_stage(p.pid):
            break
        time.sleep(0.02)
    yield p
    p.kill()
    p.wait()


def left_for(folder, pid):
    f = Path(folder) / f".p.3mf.{pid}.abcdef0123.tmp"
    f.write_text("x")
    return f


def test_a_running_stage_keeps_its_files_unnamed(tmp_path, stage_like):
    left_for(tmp_path, stage_like.pid)
    assert stampmod.leftovers(tmp_path, ["p.3mf"]) == []


def test_a_file_that_another_run_cleans_up_meanwhile_is_not_named(tmp_path, monkeypatch):
    """Found by Bez."""
    gone, stays = left_for(tmp_path, 11), left_for(tmp_path, 12)

    def dead(pid):
        gone.unlink(missing_ok=True)
        return False
    monkeypatch.setattr(stampmod, "_alive", dead)
    assert [x[0] for x in stampmod.leftovers(tmp_path, ["p.3mf"])] == [stays]


def test_a_pid_that_started_after_the_file_does_not_keep_it_and_two_seconds_of_slack_hold(tmp_path, stage_like,
                                                                                         monkeypatch):
    f = left_for(tmp_path, stage_like.pid)
    ctime = f.lstat().st_ctime
    monkeypatch.setattr(stampmod, "process_start", lambda pid: ctime + 1.5)
    assert stampmod.leftovers(tmp_path, ["p.3mf"]) == [], "within the slack of the clock: in use"
    monkeypatch.setattr(stampmod, "process_start", lambda pid: ctime + 2.5)
    assert [x[0] for x in stampmod.leftovers(tmp_path, ["p.3mf"])] == [f]


def test_a_python_that_may_have_called_stage_itself_may_still_be_using_its_files(tmp_path, looks):
    p = subprocess.Popen([sys.executable, "-c", "print(flush=True); import time; time.sleep(60)"], stdout=subprocess.PIPE)
    try:
        p.stdout.readline()
        time.sleep(0.1)
        left_for(tmp_path, p.pid)
        ((_, _, _, uncertain),) = stampmod.leftovers(tmp_path, ["p.3mf"])
        assert uncertain is True
    finally:
        p.kill()
        p.wait()


def test_a_leftover_with_this_process_s_own_reused_pid_is_named_and_its_own_files_are_not(tmp_path):
    old = left_for(tmp_path, os.getpid())                       # a killed stage had the pid this one has now
    stampmod.unique_name(tmp_path / "p.3mf").write_text("mine")
    assert [(x[0], x[3]) for x in stampmod.leftovers(tmp_path, ["p.3mf"])] == [(old, False)]


def test_the_working_folder_of_a_killed_slice_is_named(tmp_path, capsys):
    from maceff_agentcad.commands import stage as stagecmd
    (tmp_path / ".p.3mf.99999999.abcdef0123.slice").mkdir()
    stagecmd._report_leftovers(stampmod, tmp_path, ["p.3mf"], sys.stdout)
    assert "working folder of an unfinished slice of p.3mf" in capsys.readouterr().out


def test_the_time_that_counts_is_the_last_change_not_the_modification(tmp_path, stage_like, monkeypatch):
    f = left_for(tmp_path, stage_like.pid)
    os.utime(f, (1, 1))                                         # an old mtime: a .prev keeps its project's
    ctime = f.lstat().st_ctime
    monkeypatch.setattr(stampmod, "process_start", lambda pid: ctime - 5)
    assert stampmod.leftovers(tmp_path, ["p.3mf"]) == [], "ctime is recent: the file is not older than the process"


def test_a_zombie_is_not_running(tmp_path, looks):
    p = subprocess.Popen(["true"])
    for _ in range(100):
        if stampmod._state(p.pid) == "Z":
            break
        time.sleep(0.05)
    try:
        assert stampmod._state(p.pid) == "Z"
        f = left_for(tmp_path, p.pid)
        assert [x[0] for x in stampmod.leftovers(tmp_path, ["p.3mf"])] == [f]
    finally:
        p.wait()


def test_an_older_process_that_does_not_run_stage_does_not_keep_the_file(tmp_path, looks):
    p = subprocess.Popen(["sleep", "60"])
    try:
        for _ in range(200):
            if stampmod.runs_stage(p.pid) is False:     # not our own command line any more
                break
            time.sleep(0.02)
        time.sleep(1.2)
        f = left_for(tmp_path, p.pid)
        os.utime(f)
        (found,) = stampmod.leftovers(tmp_path, ["p.3mf"])
        assert found[0] == f and found[3] is False
    finally:
        p.kill()
        p.wait()


def test_where_the_command_line_cannot_be_read_the_file_is_named_as_possibly_in_use(tmp_path, stage_like, monkeypatch):
    left_for(tmp_path, stage_like.pid)
    monkeypatch.setattr(stampmod, "runs_stage", lambda pid: None)
    ((_, _, _, uncertain),) = stampmod.leftovers(tmp_path, ["p.3mf"])
    assert uncertain is True


def test_a_pid_of_another_user_is_a_live_process_not_a_dead_one(tmp_path, stage_like, monkeypatch):
    left_for(tmp_path, stage_like.pid)

    def denied(pid, sig):
        raise PermissionError(1, "Operation not permitted")
    with monkeypatch.context() as m:                # undone before the process is stopped
        m.setattr(stampmod.os, "kill", denied)
        assert stampmod.leftovers(tmp_path, ["p.3mf"]) == []


def test_a_pid_too_big_to_exist_is_a_dead_one_not_an_overflow(tmp_path):
    f = left_for(tmp_path, "9" * 20)
    assert [x[0] for x in stampmod.leftovers(tmp_path, ["p.3mf"])] == [f]


def test_the_start_of_a_process_is_boot_time_plus_ticks_over_the_clock_rate(tmp_path, monkeypatch):
    proc = tmp_path / "proc"
    (proc / "123").mkdir(parents=True)
    fields = ["S"] + ["0"] * 40
    fields[19] = "12345"                                        # field 22 of proc(5): start, in clock ticks
    (proc / "123" / "stat").write_text("123 (a (b) c) " + " ".join(fields))
    (proc / "stat").write_text("cpu 1 2 3\nbtime 1000000\n")
    monkeypatch.setattr(stampmod, "PROC", proc)
    monkeypatch.setattr(stampmod.os, "sysconf", lambda name: 100)
    assert stampmod.process_start(123) == 1000000 + 123.45
    assert stampmod.process_start(124) is None
    assert stampmod._proc_stat(123)[0] == "S"


# --- the slicer defaults cache and the version -----------------------------------------------------------------------

@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(presets, "slicer_defaults", lambda program: {"k": "v"})
    return tmp_path / "xdg" / "maceff_agentcad"


@pytest.mark.parametrize("version,reduced", [
    ("2.9.6-alpha1", "2.9.6-alpha1"), ("2.9.6alpha1", "2.9.6alpha1"), ("2.9.6_alpha1", "2.9.6_alpha1"),
    ("2.9.6.alpha1", "2.9.6.alpha1"), ("2.9.6rc1+x", "2.9.6rc1"), ("2.9.6-rc.1+linux", "2.9.6-rc.1"),
    ("2.9.6+UNKNOWN", "2.9.6"), (" 2.10.0 ", "2.10.0")])
def test_the_version_loses_only_what_follows_the_plus(version, reduced):
    assert presets.version_number(version) == reduced


def test_the_cache_file_is_shared_by_builds_of_one_version_and_apart_for_a_prerelease(cache):
    presets.cached_slicer_defaults("/x", "2.9.6+linux")
    presets.cached_slicer_defaults("/x", "2.9.6+UNKNOWN")
    presets.cached_slicer_defaults("/x", "2.9.6-rc.1")
    assert sorted(p.name for p in cache.iterdir()) == ["prusaslicer_defaults_2.9.6-rc.1.json",
                                                      "prusaslicer_defaults_2.9.6.json"]


def test_the_temporary_file_of_a_failed_cache_write_is_removed(cache, monkeypatch):
    def boom(a, b):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(presets.os, "replace", boom)
    assert presets.cached_slicer_defaults("/x", "9.9.9") == {"k": "v"}
    assert list(cache.iterdir()) == []


def test_the_cache_file_has_the_mode_the_umask_gives_not_0600(cache):
    old = os.umask(0o022)
    try:
        presets.cached_slicer_defaults("/x", "9.9.9")
    finally:
        os.umask(old)
    assert ((cache / "prusaslicer_defaults_9.9.9.json").stat().st_mode & 0o777) == 0o644


def test_a_cache_of_very_deep_brackets_is_no_cache(cache):
    cache.mkdir(parents=True)
    (cache / "prusaslicer_defaults_9.9.9.json").write_text("[" * 200000)
    assert presets.cached_slicer_defaults("/x", "9.9.9") == {"k": "v"}


# --- gcode check on a file that cannot be read -----------------------------------------------------------------------

def _one_error_line(capsys, path):
    rc, out, err = run_cli(capsys, "gcode", "check", path)
    assert rc == 1, (rc, out, err)
    assert "Traceback" not in err + out and err.startswith("Error:") and len(err.strip().splitlines()) == 1, err
    return err


def test_gcode_check_of_a_directory_is_one_error_line(tmp_path, capsys):
    _one_error_line(capsys, tmp_path)


def test_gcode_check_of_a_path_under_a_file_is_one_error_line(tmp_path, capsys):
    (tmp_path / "f").write_text("x")
    _one_error_line(capsys, tmp_path / "f" / "plate.3mf")


def test_gcode_check_of_a_link_loop_is_one_error_line(tmp_path, capsys):
    (tmp_path / "loop").symlink_to(tmp_path / "loop")
    _one_error_line(capsys, tmp_path / "loop")


def test_gcode_check_of_an_unreadable_file_is_one_error_line(tmp_path, capsys):
    if os.geteuid() == 0:
        pytest.skip("root reads anything")
    f = tmp_path / "a.gcode"
    f.write_text("x")
    f.chmod(0)
    _one_error_line(capsys, f)


def test_the_interrupted_stage_hint_is_for_a_missing_project_only(tmp_path, capsys):
    assert "interrupted stage" in _one_error_line(capsys, tmp_path / "plate.3mf")
    assert "interrupted stage" not in _one_error_line(capsys, tmp_path / "plate.gcode")
