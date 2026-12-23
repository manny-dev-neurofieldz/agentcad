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
    path.write_text(json.dumps(data, indent=1) + "\n")
    return path


def unique_name(final: Union[str, Path], suffix: str = ".tmp") -> Path:
    """A name beside ``final`` that nothing there has: hidden, tied to the final name and to this run."""
    final = Path(final)
    return final.with_name(f".{final.name}.{os.getpid()}.{uuid.uuid4().hex[:10]}{suffix}")


def real_target(path: Union[str, Path]) -> Path:
    """Where a write to ``path`` lands: the path itself, or the file a link at that path points to."""
    path = Path(path)
    return Path(os.path.realpath(path)) if path.is_symlink() else path


LOCK_WAIT = 30.0        # seconds a stage waits for the folder's lock before it refuses
READ_WAIT = 2.0         # seconds a reader (a check of project against stamp) waits for a shared lock
_POLL = 0.05


class Busy(OSError):
    """The folder's lock stayed taken for the whole wait."""


class Lock:
    """What :func:`locked` yields: ``held`` is False when the block runs without the lock, ``reason`` says why."""

    def __init__(self):
        self.held = False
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
                        lk.reason = "it stayed taken"
                        break
                    os.close(fd)
                    fd = None
                    raise Busy(errno.EBUSY, f"{folder} is in use by another stage (waited {wait:g} s)")
                if not told and say is not None and not shared:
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


def install(pairs) -> None:
    """Rename each (temporary, final) pair into place, in order, as one step: what was there before is held
    aside and put back if any rename fails, and the temporary files of a failed run are removed. A final name
    that is a directory refuses before anything moves. A held file that cannot be put back, or cannot be removed
    after a complete install, is named on stderr with where it sits."""
    with locked(Path(pairs[0][1]).parent):
        _install(pairs)


def _install(pairs) -> None:
    for _, final in pairs:
        if Path(final).is_dir():
            raise OSError(errno.EISDIR, f"{Path(final).name} is a directory in {Path(final).parent}")
    held = []                                       # (final, hold) for files that were there
    placed = []
    try:
        for tmp, final in pairs:
            if Path(final).exists():
                hold = unique_name(final, ".prev")
                os.replace(final, hold)
                held.append((Path(final), hold))
            os.replace(tmp, final)
            placed.append(Path(final))
    except BaseException:
        for final in placed:
            if final not in [f for f, _ in held]:
                final.unlink(missing_ok=True)
        for final, hold in held:
            try:
                os.replace(hold, final)
            except OSError as e:
                print(f"note: {final.name} could not be put back ({e.strerror or e}); the earlier copy is "
                      f"held as {hold}", file=sys.stderr)
        discard([tmp for tmp, _ in pairs])
        raise
    for _, hold in held:
        try:
            hold.unlink(missing_ok=True)
        except OSError as e:
            print(f"note: the earlier copy {hold} could not be removed ({e.strerror or e}); the new file is "
                  f"in place", file=sys.stderr)


def install_in_place(pairs) -> None:
    """For a folder that cannot take new names: copy each (source, final) over the existing final file, in
    order (the stamp last), as stage always did. Not atomic: a failure part-way leaves the files written so far."""
    with locked(Path(pairs[0][1]).parent):
        _install_in_place(pairs)


def _install_in_place(pairs) -> None:
    done = []
    for i, (src, final) in enumerate(pairs):
        try:
            shutil.copyfile(src, final)
        except OSError as e:
            left = [Path(f).name for _, f in pairs[i:]]
            raise OSError(e.errno, f"{e.strerror or e}; the in-place rewrite stopped at {Path(final).name}: "
                                   f"already rewritten: {', '.join(done) or 'none'}; still old: {', '.join(left)}"
                          ) from None
        done.append(Path(final).name)


PROC = Path("/proc")


def _proc_stat(pid: int):
    """(state letter, start in clock ticks since boot) of a process from ``/proc``, or None."""
    try:
        fields = (PROC / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()
        return fields[0], int(fields[19])           # fields 3 and 22 of proc(5)
    except (OSError, ValueError, IndexError):
        return None


def process_start(pid: int) -> Optional[float]:
    """When process ``pid`` started (epoch seconds), read from ``/proc``; None where that cannot be told."""
    st = _proc_stat(pid)
    if st is None:
        return None
    try:
        boot = next(int(line.split()[1]) for line in (PROC / "stat").read_text().splitlines()
                    if line.startswith("btime "))
        return boot + st[1] / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError, StopIteration):
        return None


def runs_stage(pid: int) -> Optional[bool]:
    """Whether the command line of process ``pid`` runs ``stage`` (an argument that is exactly ``stage``); None when
    it cannot be read."""
    try:
        args = (PROC / str(pid) / "cmdline").read_bytes().split(b"\0")
    except OSError:
        return None
    if not any(args):
        return None                                 # a kernel thread, or hidden
    return b"stage" in args


_LEFTOVER = re.compile(r"^\.(?P<final>.+)\.(?P<pid>\d+)\.[0-9a-f]{10}\.(?P<kind>tmp|prev)$")


def leftovers(folder: Union[str, Path], finals) -> list:
    """Hidden files an earlier stage left in ``folder`` for these final names (it was killed between making them
    and cleaning up), as (path, final name, kind, uncertain). Files of a run that is still alive are not listed.
    A pid that has no process, whose process is a zombie, that started after the file was last changed, or whose
    command line does not run ``stage``, does not keep a file unlisted; where that cannot be told for a live pid,
    the file is listed with ``uncertain`` True (it may still be in use)."""
    found = []
    for p in sorted(Path(folder).glob(".*")):
        m = _LEFTOVER.match(p.name)
        if not m or m.group("final") not in finals:
            continue
        pid = int(m.group("pid"))
        uncertain = False
        try:
            os.kill(pid, 0)
            alive = True
        except (ProcessLookupError, OverflowError, ValueError):
            alive = False
        except OSError:
            alive = True                            # not ours to signal, so it exists
        if alive and pid == os.getpid():
            continue
        if alive:
            st = _proc_stat(pid)
            if st is not None and st[0] in ("Z", "X"):
                alive = False                       # a zombie is not running
        if alive:
            started = process_start(pid)
            try:
                changed = p.lstat().st_ctime
            except OSError:
                continue
            if started is not None and changed + 2 < started:
                alive = False                       # that process started after the file was last changed
            elif runs_stage(pid) is True:
                continue                            # a stage that is running: its files are in use
            elif runs_stage(pid) is False and started is not None:
                alive = False                       # an older process that does not run stage
            else:
                uncertain = True                    # not told: possibly in use
        found.append((p, m.group("final"), m.group("kind"), uncertain))
    return found


def load(project: Union[str, Path]) -> Optional[dict]:
    path = stamp_path(project)
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and "md5" in data else None


def _notice(project: Path) -> Optional[str]:
    """The sentence of :func:`changed_notice` from one reading of the project and its stamp, no lock taken."""
    stamped = load(project)
    if stamped is None or not project.is_file():
        return None
    try:
        if md5_of(project) == stamped["md5"]:
            return None
        mtime = _utc(project.stat().st_mtime)
    except OSError:
        return None
    app = clean(application_of(project) or "an unknown application")
    return (f"{clean(project.name)} was written by {app} at {mtime}, not by "
            f"{clean(stamped.get('writer', WRITER))}'s stage at "
            f"{clean(stamped.get('written_utc', 'an unknown time'), 30)}; its settings and placement may no longer be "
            f"what stage wrote")


def changed_notice(project: Union[str, Path]) -> Optional[str]:
    """One sentence when the project is not what stage wrote (its md5 differs from the stamp's), else None:
    also None for a file with no stamp, or one that cannot be read. The reading is made under a shared lock on
    the folder (waiting at most ``READ_WAIT`` s, and reading anyway when it cannot have it), so it does not land
    between a stage's renames; a project found changed is compared once more before it is called changed."""
    project = Path(project)
    with locked(project.parent, shared=True):
        found = _notice(project)
        if found is not None:
            found = _notice(project)
    return found


class KeepFailed(OSError):
    """The edited project could not be copied aside."""


def _kept_name(project: Path) -> Path:
    tag = datetime.fromtimestamp(project.stat().st_mtime, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    kept = project.with_name(f"{project.stem}.edited-{tag}{project.suffix}")
    n = 1
    while kept.exists() or kept.is_symlink():
        n += 1
        kept = project.with_name(f"{project.stem}.edited-{tag}-{n}{project.suffix}")
    return kept


def commit(pairs, folder: Union[str, Path], project: Union[str, Path], in_place: bool = False, say=None) -> dict:
    """The one locked stretch of a stage: under an exclusive lock on ``folder`` it reads ``project`` and its stamp
    as they are now; when the project was changed since stage wrote it, copies its bytes to ``<name>.edited-<time>``
    beside it (never deleted; a link is copied, not moved); then renames the (temporary, final) ``pairs`` into place
    (or, ``in_place``, copies over the finals) and on any failure puts everything back. Returns ``{"kept": Path or
    None, "notes": [...]}``. A copy made for a run that then failed is removed only when the project is back to the
    bytes it was copied from; otherwise it stays, and stderr says so."""
    project = Path(project)
    notes = []
    with locked(folder, say=say) as lk:
        if not lk.held:
            notes.append(f"{folder} could not be locked ({lk.reason}); another stage writing it at the same time "
                         f"could mix its files")
        kept = None
        if project.is_file() and _notice(project) is not None and _notice(project) is not None:
            kept = _kept_name(project)
            try:
                shutil.copyfile(project, kept)
            except OSError as e:
                kept.unlink(missing_ok=True)
                raise KeepFailed(e.errno, f"{project.name} was changed since stage wrote it and could not be kept "
                                          f"aside in {kept.parent}: {e.strerror or e}") from None
        try:
            (_install_in_place if in_place else _install)(pairs)
        except BaseException:
            if kept is not None:
                try:
                    if project.is_file() and md5_of(project) == md5_of(kept):
                        kept.unlink()
                        kept = None
                except OSError:
                    pass
                if kept is not None:
                    print(f"  note: {project.name} was being rewritten when this stage failed; the edited project "
                          f"is kept as {kept.name} in {kept.parent}", file=sys.stderr)
            raise
    return {"kept": kept, "notes": notes}
