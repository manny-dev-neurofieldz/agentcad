"""A staged project's stamp: who wrote it, when, and the md5 of what was written, in ``<name>.stamp.json``
beside it. A later reader compares the file with the stamp, so a project another program saved over is
reported before it is analysed as this tool's own output. A project with no stamp (an older one, or one
from elsewhere) is never reported on."""

import contextlib
import errno
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Union
from xml.etree import ElementTree as ET

WRITER = "maceff-agentcad"
MODEL = "3D/3dmodel.model"


def stamp_path(project: Union[str, Path]) -> Path:
    project = Path(project)
    return project.with_name(project.stem + ".stamp.json")


def md5_of(path: Union[str, Path]) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def application_of(project: Union[str, Path]) -> Optional[str]:
    """The Application the project's model names, or None when it cannot be read."""
    try:
        with zipfile.ZipFile(project) as z:
            root = ET.fromstring(z.read(MODEL))
    except (zipfile.BadZipFile, KeyError, ET.ParseError, OSError):
        return None
    for m in root.iter():
        if m.tag.rsplit("}", 1)[-1] == "metadata" and m.get("name") == "Application":
            return (m.text or "").strip() or None
    return None


def _utc(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def clean(text: object, limit: int = 80) -> str:
    """Text read from a file, made safe to echo: printable ASCII on one line, at most ``limit`` characters."""
    out = "".join(c if " " <= c <= "~" else "?" for c in " ".join(str(text).split()))
    return out if len(out) <= limit else out[:limit - 3] + "..."


def write_stamp(project: Union[str, Path], version: str, placement: Optional[Union[str, Path]] = None,
                dest: Optional[Union[str, Path]] = None, name: Optional[str] = None) -> Path:
    """Record what stage just wrote: the writer, the UTC time, the md5 of the project and its application.
    ``dest`` and ``name`` write the stamp of a project that is about to be renamed (under a temporary name now,
    ``name`` once installed); by default the stamp sits beside the project."""
    project = Path(project)
    final = Path(name) if name else project
    data = {"writer": f"{WRITER} {version}", "written_utc": _utc(datetime.now(timezone.utc).timestamp()),
            "project": final.name, "md5": md5_of(project), "application": application_of(project)}
    if placement is not None:
        data["placement"] = Path(placement).name
    path = Path(dest) if dest else stamp_path(project)
    path.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    return path


_MINE = set()           # the hidden names this process made: a leftover can carry the same pid, reused


def unique_name(final: Union[str, Path], suffix: str = ".tmp") -> Path:
    """A name beside ``final`` that nothing there has: hidden, tied to the final name and to this run."""
    final = Path(final)
    made = final.with_name(f".{final.name}.{os.getpid()}.{uuid.uuid4().hex[:10]}{suffix}")
    _MINE.add(made.name)
    return made


def real_target(path: Union[str, Path]) -> Path:
    """Where a write to ``path`` lands: the path itself, or the file a link at that path points to."""
    path = Path(path)
    return Path(os.path.realpath(path)) if os.path.islink(path) else path      # islink: False where it cannot look


LOCK_WAIT = 30.0        # seconds a stage waits for the folder's lock before it refuses
READ_WAIT = 2.0         # seconds a reader (a check of project against stamp) waits for a shared lock
_POLL = 0.05


class Busy(OSError):
    """The folder's lock stayed taken for the whole wait."""


class Lock:
    """What :func:`locked` yields: ``held`` is False when the block runs without the lock, ``reason`` says why, and
    ``busy`` is True when that is because someone else kept it."""

    def __init__(self):
        self.held = False
        self.busy = False
        self.reason = ""


@contextlib.contextmanager
def locked(folder: Union[str, Path], shared: bool = False, wait: Optional[float] = None, say=None):
    """A ``flock`` on the folder itself, held for the ``with`` block (exclusive, or ``shared`` for a reader). The
    kernel drops it when its holder dies, however it dies, and nothing is created in the folder (so a read-only
    folder works). It is tried without waiting; when it is taken, ``say(line)`` is called once and the wait goes on
    for ``wait`` seconds (``LOCK_WAIT``, or ``READ_WAIT`` when shared), then an exclusive lock raises :class:`Busy`
    and a shared one runs without it. A folder that cannot be opened, or no ``flock``, also runs without the
    lock: ``Lock.held`` and ``Lock.reason`` say so."""
    lk = Lock()
    fd = None
    wait = (READ_WAIT if shared else LOCK_WAIT) if wait is None else wait
    try:
        import fcntl
        fd = os.open(folder, os.O_RDONLY)
        mode = (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB
        deadline = time.monotonic() + wait
        told = False
        while True:
            try:
                fcntl.flock(fd, mode)
                lk.held = True
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    if shared:
                        lk.busy = True
                        lk.reason = "it stayed taken"
                        break
                    os.close(fd)
                    fd = None
                    raise Busy(errno.EBUSY, f"{folder} is in use by another stage (waited {wait:g} s)")
                if not told and say is not None:
                    say(f"{folder} is in use by another stage; waiting for it (up to {wait:g} s)")
                    told = True
                time.sleep(_POLL)
    except ImportError:
        lk.reason = "this system has no flock"
    except Busy:
        raise
    except OSError as e:
        lk.reason = e.strerror or str(e)
    if not lk.held and fd is not None:
        os.close(fd)
        fd = None
    try:
        yield lk
    finally:
        if fd is not None:
            os.close(fd)                            # closing releases the lock


def discard(paths) -> None:
    """Remove temporary files, whatever state their folder is in."""
    for p in paths:
        try:
            Path(p).unlink(missing_ok=True)
        except OSError:
            pass


@contextlib.contextmanager
def locked_all(folders, shared: bool = False, wait: Optional[float] = None, say=None):
    """:func:`locked` for several folders at once (a stage writes through links, so its files can sit in more than
    one), each once and in one fixed order, so two stages cannot each hold what the other waits for. Yields one
    :class:`Lock`: held when all are, else the first reason, which names its folder."""
    seen = {}
    for f in sorted({os.path.realpath(f) for f in folders}):
        try:
            st = os.stat(f)
            seen.setdefault((st.st_dev, st.st_ino), f)
        except OSError:
            seen.setdefault(f, f)
    whole = Lock()
    whole.held = True
    with contextlib.ExitStack() as stack:
        for f in seen.values():
            lk = stack.enter_context(locked(f, shared=shared, wait=wait, say=say))
            if not lk.held and whole.held:
                whole.held, whole.reason, whole.busy = False, f"{f}: {lk.reason}", lk.busy
        yield whole


def _id(path) -> Optional[tuple]:
    try:
        st = os.stat(path)
        return st.st_dev, st.st_ino
    except OSError:
        return None


def _place(tmp: Path, final: Path) -> None:
    """Give ``tmp`` its final name, or raise FileExistsError when something is there: a rename would replace a file
    another program saved a moment ago without a word. Where links are not supported, look and then rename."""
    try:
        os.link(tmp, final)
    except FileExistsError:
        raise
    except OSError:
        if os.path.lexists(final):
            raise FileExistsError(errno.EEXIST, "File exists", str(final)) from None
        os.replace(tmp, final)
        return
    discard([tmp])


def _second_name(final: Path, hold: Path) -> None:
    """Hold what ``final`` has and leave it there, so the rename that follows replaces it with no moment without a
    file: a kill must not leave a project beside no stamp."""
    try:
        os.link(final, hold)
    except OSError:                                 # no links on this filesystem
        shutil.copy2(final, hold)


_TRIES = 5              # times a project that another program keeps saving is moved aside before stage gives up


def _install(pairs, project: Optional[Path] = None, before: Optional[str] = None) -> list:
    """Rename each (temporary, final) pair into place, in order, as one step: what was there is held aside under a
    hidden name and put back if anything fails, and the temporary files of a failed run are removed. A final name
    that is a directory refuses before anything moves. A held file that cannot be put back, or removed after a
    complete install, is named on stderr with where it sits.

    ``project`` is the one of the finals an operator edits. The file that was really moved is compared with
    ``before`` (its md5 when it was judged; None when there was none), and what another program saves there meanwhile
    is moved aside too and never replaced. Returns the project's held files as (path, changed since ``before``); they
    are the caller's to keep or remove."""
    for _, final in pairs:
        if Path(final).is_dir():
            raise OSError(errno.EISDIR, f"{Path(final).name} is a directory in {Path(final).parent}")
    held = []                                       # (final, hold), noted before the move: an interrupt can land between
    placed = []                                     # (final, identity of the file this run puts there), likewise
    projects = []
    try:
        for tmp, final in pairs:
            tmp, final = Path(tmp), Path(final)
            tries = 0
            while True:
                if final.exists():
                    hold = unique_name(final, ".prev")
                    held.append((final, hold))
                    if final == project:
                        os.replace(final, hold)
                        projects.append((hold, bool(projects) or _differs(hold, before)))
                    else:
                        _second_name(final, hold)
                placed.append((final, _id(tmp)))
                if final != project:
                    os.replace(tmp, final)
                    break
                try:
                    _place(tmp, final)
                    break
                except FileExistsError:
                    tries += 1
                    if tries >= _TRIES:
                        raise OSError(errno.EBUSY, f"another program keeps saving {final.name}") from None
    except BaseException:
        _put_back(held, placed)
        discard([tmp for tmp, _ in pairs])
        raise
    keep = {hold for hold, _ in projects}
    for _, hold in held:
        if hold not in keep:
            _drop(hold)
    return projects


def _differs(path: Path, md5: Optional[str]) -> bool:
    """Whether the file is not the one with this md5; one that cannot be read, or that was never judged, differs."""
    try:
        return md5 is None or md5_of(path) != md5
    except OSError:
        return True


def _put_back(held, placed) -> None:
    """Undo a failed install: this run's own files go, and each file that was there first returns to its name. A name
    that something else has taken since is left to it, and the held file is named on stderr."""
    for final, mine in placed:
        if mine is not None and _id(final) == mine:
            discard([final])
    for final, hold in held:
        if not hold.exists():
            continue                                # the interrupt came before the move
        if _id(final) == _id(hold):
            _drop(hold)                             # it never left its place
            continue
        try:
            _place(hold, final)
        except OSError as e:
            why = "another program saved a file there" if isinstance(e, FileExistsError) else e.strerror or e
            print(f"note: {final.name} could not be put back ({why}); the earlier copy is held as {hold}",
                  file=sys.stderr)


def _drop(hold: Path) -> None:
    try:
        hold.unlink(missing_ok=True)
    except OSError as e:
        print(f"note: the earlier copy {hold} could not be removed ({e.strerror or e}); the new file is in place",
              file=sys.stderr)


def _install_in_place(pairs, project: Optional[Path] = None, before: Optional[str] = None) -> None:
    """For a folder that cannot take new names: copy each (source, final) over the existing final file, in
    order (the stamp first), as stage always did. Not atomic: a failure part-way leaves the files written so far.
    ``project`` is written over only while it is still the file that was judged (md5 ``before``)."""
    done = []
    for i, (src, final) in enumerate(pairs):
        try:
            if final == project and before is not None and _differs(final, before):
                raise OSError(errno.EBUSY, f"{final.name} {SAVED}, and is left as it was saved")
            shutil.copyfile(src, final)
        except OSError as e:
            left = [Path(f).name for _, f in pairs[i:]]
            raise OSError(e.errno, f"{e.strerror or e}; the in-place rewrite stopped at {Path(final).name}: "
                                   f"already rewritten: {', '.join(done) or 'none'}; still old: {', '.join(left)}"
                          ) from None
        done.append(Path(final).name)


PROC = Path("/proc")


def _ps(pid: int, field: str) -> Optional[str]:
    """One field of a process from ``ps``, for a system without ``/proc`` such as macOS; None when it cannot be told."""
    if PROC.is_dir():
        return None
    try:
        out = subprocess.run(["ps", "-o", f"{field}=", "-p", str(pid)], capture_output=True, encoding="utf-8",
                             errors="replace", timeout=5, env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def _proc_stat(pid: int):
    """(state letter, start in clock ticks since boot) of a process from ``/proc``, or None."""
    try:
        fields = (PROC / str(pid) / "stat").read_text(encoding="utf-8").rsplit(")", 1)[1].split()
        return fields[0], int(fields[19])           # fields 3 and 22 of proc(5)
    except (OSError, ValueError, IndexError):
        return None


def _state(pid: int) -> Optional[str]:
    """The state letter of a process, or None where that cannot be told."""
    st = _proc_stat(pid)
    return st[0] if st else (_ps(pid, "stat") or "")[:1] or None


def process_start(pid: int) -> Optional[float]:
    """When process ``pid`` started (epoch seconds), from ``/proc`` or ``ps``; None where that cannot be told."""
    st = _proc_stat(pid)
    if st is None:
        try:
            return time.mktime(time.strptime(_ps(pid, "lstart") or "", "%a %b %d %H:%M:%S %Y"))
        except ValueError:
            return None
    try:
        boot = next(int(line.split()[1]) for line in (PROC / "stat").read_text(encoding="utf-8").splitlines()
                    if line.startswith("btime "))
        return boot + st[1] / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError, StopIteration):
        return None


def runs_stage(pid: int) -> Optional[bool]:
    """Whether process ``pid`` runs ``stage``: True when an argument is exactly ``stage``, None when that cannot be
    told (its command line cannot be read, or it is a Python that may have called stage itself), else False."""
    try:
        args = (PROC / str(pid) / "cmdline").read_bytes().split(b"\0")
    except OSError:
        args = (_ps(pid, "command") or "").encode().split()
    if not any(args):
        return None                                 # a kernel thread, or hidden
    if b"stage" in args:
        return True
    return None if os.path.basename(args[0]).startswith((b"python", b"pytest", b"ipython", b"jupyter")) else False


_LEFTOVER = re.compile(r"^\.(?P<final>.+)\.(?P<pid>\d+)\.[0-9a-f]{10}\.(?P<kind>tmp|prev|slice)$")


def leftovers(folder: Union[str, Path], finals) -> list:
    """Hidden files an earlier stage left in ``folder`` for these final names (it was killed between making them
    and cleaning up), as (path, final name, kind, uncertain). Files of a run that is still alive are not listed.
    A pid that has no process, or whose process is a zombie or does not run ``stage``, does not keep a file
    unlisted. Where it cannot be told whether a live process still uses the file (a Python that may have called stage
    itself, a stage that seems to have started after the file was last changed), the file is listed with ``uncertain``
    True. A file with this process's own pid that this process did not make is an earlier process's."""
    found = []
    for p in sorted(Path(folder).glob(".*")):
        m = _LEFTOVER.match(p.name)
        if not m or m.group("final") not in finals or p.name in _MINE:
            continue
        pid = int(m.group("pid"))
        uncertain = False
        if pid != os.getpid() and _alive(pid):
            try:
                changed = p.lstat().st_ctime
            except OSError:
                continue
            started = process_start(pid)
            later = started is not None and changed + 2 < started
            runs = runs_stage(pid)
            if runs and not later:
                continue                            # a stage that is running: its files are in use
            uncertain = bool(runs) or (runs is None and not later) or (runs is False and started is None)
        if not os.path.lexists(p):
            continue                                # another run cleaned it up while this one was looking
        found.append((p, m.group("final"), m.group("kind"), uncertain))
    return found


def holds_an_edit(hold: Union[str, Path]) -> bool:
    """Whether another program last wrote a held-aside project, so that it is an operator's edit. The stamp can't say:
    the stages since have written new ones, and stage's own older project is in none of them."""
    return application_of(hold) not in (None, WRITER)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, OverflowError, ValueError):
        return False
    except OSError:
        pass                                        # not ours to signal, so it exists
    return _state(pid) not in ("Z", "X")            # a zombie is not running


def load(project: Union[str, Path]) -> Optional[dict]:
    path = stamp_path(project)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and "md5" in data else None


def _notice(project: Path) -> Optional[str]:
    """The sentence of :func:`changed_notice` from one reading of the project and its stamp, no lock taken."""
    stamped = load(project)
    if stamped is None or not project.is_file():
        return None
    try:
        now = md5_of(project)
        if now == stamped["md5"]:
            return None
        mtime = _utc(project.stat().st_mtime)
    except OSError:
        return None
    if now == stamped.get("replaces"):
        return (f"{clean(project.name)} is the project before the one its stamp and placement describe (stage's own "
                f"earlier one, there after an interrupted stage or put back by hand); stage it again")
    app = clean(application_of(project) or "an unknown application")
    linked = (" (it is a link: a stage through another folder's link to the same file would show here too)"
              if os.path.islink(project) else "")
    return (f"{clean(project.name)} was written by {app} at {mtime}, not by "
            f"{clean(stamped.get('writer', WRITER))}'s stage at "
            f"{clean(stamped.get('written_utc', 'an unknown time'), 30)}; its settings and placement may no longer be "
            f"what stage wrote{linked}")


def changed_notice(project: Union[str, Path]) -> Optional[str]:
    """One sentence when the project is not what stage wrote (its md5 differs from the stamp's), else None: also None
    for a file with no stamp, or one that cannot be read. The reading is made under a shared lock on the folder and on
    a link's target's (waiting at most ``READ_WAIT`` s), so it does not land between a stage's renames. When a stage
    keeps the lock longer, a difference proves nothing, and the sentence says that the two could not be compared."""
    project = Path(project)
    with locked_all([project.parent, real_target(project).parent], shared=True) as lk:
        found = _notice(project)
        if found is not None:
            found = _notice(project)
    if found is not None and lk.busy:
        return (f"{clean(project.name)} could not be compared with its stamp: a stage is writing in its folder; "
                f"check it again when that has finished")
    return found


CHANGED = "had been changed since stage wrote it (see its stamp)"
SAVED = "was saved by another program while stage was writing"


ANOTHER = ("was written by another stage since this folder's stamp (its Application is maceff-agentcad: a link "
           "shared with another folder, or two stages at once, does this), and may hold changes")


def _judge(project: Path, finals):
    """(why, md5): why the project that is there must be kept, as the end of a sentence that starts with its name (None
    when it is stage's own, or an older one of stage's that never had a stamp), and the md5 that judgement was made on
    (None when the file cannot be read). Only that md5 is used afterwards. What cannot be told is kept."""
    try:
        md5 = md5_of(project)
    except OSError as e:
        return f"cannot be read ({e.strerror or e}), so whether it was changed cannot be told", None
    path = stamp_path(project)
    if not os.path.lexists(path):
        folders = {f.parent for f in finals}
        if any(leftovers(d, [f.name for f in finals if f.parent == d]) for d in folders):
            return "has no stamp, beside what an interrupted stage left, so whether it was changed cannot be told", md5
        app = application_of(project)
        if app == WRITER:
            return None, md5                        # an older project of stage's, from before stamps
        return (f"has no stamp and was last written by {clean(app or 'an unknown program')}, so it may hold an "
                f"operator's changes"), md5
    stamped = load(project)
    if stamped is None:
        return f"has a stamp that cannot be read ({path.name}), so whether it was changed cannot be told", md5
    if md5 in (stamped["md5"], stamped.get("replaces")):
        return None, md5
    return (ANOTHER if application_of(project) == WRITER else CHANGED), md5


class KeepFailed(OSError):
    """The edited project could not be copied aside."""


def _kept_name(project: Path, source: Path) -> Path:
    """A free name beside ``project`` for its edited bytes, which are in ``source``, dated by when they were saved."""
    tag = datetime.fromtimestamp(source.stat().st_mtime, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    kept = project.with_name(f"{project.stem}.edited-{tag}{project.suffix}")
    n = 1
    while os.path.lexists(kept):
        n += 1
        kept = project.with_name(f"{project.stem}.edited-{tag}-{n}{project.suffix}")
    return kept


def _copy(source: Path, kept: Path) -> None:
    """Copy whole or not at all, whatever stops it."""
    try:
        shutil.copyfile(source, kept)
    except BaseException:
        discard([kept])
        raise


def _keep(hold: Path, project: Path) -> Path:
    """Give a held edited project its lasting name beside ``project``; where that fails it stays under the hidden one."""
    try:
        kept = _kept_name(project, hold)
        try:
            _place(hold, kept)
        except OSError:                             # beside a link, on another filesystem
            _copy(hold, kept)
            _drop(hold)
        return kept
    except OSError as e:
        print(f"note: the edited {project.name} could not be renamed ({e.strerror or e}); it is held as {hold}",
              file=sys.stderr)
        return hold


def commit(pairs, folder: Union[str, Path], project: Union[str, Path], in_place: bool = False, say=None) -> dict:
    """The one locked stretch of a stage. Under exclusive locks on ``folder`` and on every folder the finals are in, it
    judges ``project`` by its stamp as they are now, renames the (temporary, final) ``pairs`` into place (or,
    ``in_place``, copies over the finals), and on any failure puts everything back. A project that was changed, or
    that cannot be told from a changed one, is kept as ``<name>.edited-<time>`` beside it and never deleted.

    The new stamp goes in first, naming the md5 of the project it replaces, and the project last: wherever a kill
    lands, stage's own earlier project is known for that, and not taken for an edited one. Returns
    ``{"kept": Path or None, "why": str or None, "notes": [...]}``."""
    project = Path(project)
    pairs = [(Path(t), Path(f)) for t, f in pairs]
    finals = [f for _, f in pairs]
    target = real_target(project)
    notes = []
    with locked_all([folder, *(f.parent for f in finals)], say=say) as lk:
        if not lk.held:
            notes.append(f"{folder} could not be locked ({lk.reason}); another stage writing it at the same time "
                         f"could mix its files")
        _no_loop(project)
        there = project.is_file()
        why, before = _judge(project, finals) if there else (None, None)
        stamped = real_target(stamp_path(project))
        pairs.sort(key=lambda pair: 0 if pair[1] == stamped else 2 if pair[1] == target else 1)
        try:
            if there and why is None and before is not None:
                _note_replaced(pairs, project, before)
            if in_place:
                return {"kept": _rewrite(pairs, project, why, target, before), "why": why, "notes": notes}
        except BaseException:
            discard([t for t, _ in pairs])
            raise
        kept = None
        for hold, changed in _install(pairs, target, before):
            if why is None and not changed:
                _drop(hold)
                continue
            now = _keep(hold, project)
            if kept is None:
                kept, why = now, why or SAVED
            else:
                notes.append(f"{project.name} {SAVED}; that one is kept too, as {now.name} in {now.parent}")
    return {"kept": kept, "why": why, "notes": notes}


def _no_loop(project: Path) -> None:
    """A link that leads back to itself has nowhere to write through: refuse it by name, not as 'another program'."""
    try:
        os.stat(project)
    except OSError as e:
        if e.errno == errno.ELOOP:
            raise OSError(errno.ELOOP, f"{project.name} is a link that leads back to itself") from None


def _note_replaced(pairs, project: Path, md5: str) -> None:
    """Write into the new stamp, still under its temporary name, which project of stage's own it replaces."""
    stamped = real_target(stamp_path(project))
    for tmp, final in pairs:
        if final == stamped:
            data = json.loads(tmp.read_text(encoding="utf-8"))
            tmp.write_text(json.dumps({**data, "replaces": md5}, indent=1) + "\n", encoding="utf-8")


def _rewrite(pairs, project: Path, why: Optional[str], target: Path, before: Optional[str]) -> Optional[Path]:
    """The in-place form: the edited project is copied first, since its file is about to be written over."""
    kept = None
    if why is not None:
        try:
            kept = _kept_name(project, project)
            _copy(project, kept)
        except OSError as e:
            raise KeepFailed(e.errno, f"{project.name} {why}, and could not be kept aside in {project.parent}: "
                                      f"{e.strerror or e}") from None
    try:
        _install_in_place(pairs, target, before)
    except BaseException:
        if kept is not None:
            try:
                if md5_of(project) == md5_of(kept):
                    kept.unlink()
                    kept = None
            except OSError:
                pass
            if kept is not None:
                print(f"  note: {project.name} was being rewritten when this stage failed; the edited project "
                      f"is kept as {kept.name} in {kept.parent}", file=sys.stderr)
        raise
    return kept
