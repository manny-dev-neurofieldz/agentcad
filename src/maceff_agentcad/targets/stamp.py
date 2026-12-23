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


@contextlib.contextmanager
def locked(folder: Union[str, Path]):
    """An exclusive ``flock`` on the folder itself, held for the ``with`` block: two stages writing one project take
    turns, so one run's restore cannot put an old file over the other run's new one. The kernel drops the lock
    when its holder dies, however it dies, and nothing is created in the folder (so a read-only folder works). Where
    the folder cannot be opened or there is no ``flock``, the block runs unlocked."""
    fd = None
    try:
        import fcntl
        fd = os.open(folder, os.O_RDONLY)
        fcntl.flock(fd, fcntl.LOCK_EX)
    except (ImportError, OSError):
        if fd is not None:
            os.close(fd)
            fd = None
    try:
        yield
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


def process_start(pid: int) -> Optional[float]:
    """When process ``pid`` started (epoch seconds), read from ``/proc``; None where that cannot be told."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        ticks = int(stat.rsplit(")", 1)[1].split()[19])          # field 22, after the command name
        boot = next(int(line.split()[1]) for line in Path("/proc/stat").read_text().splitlines()
                    if line.startswith("btime "))
        return boot + ticks / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError, StopIteration):
        return None


_LEFTOVER = re.compile(r"^\.(?P<final>.+)\.(?P<pid>\d+)\.[0-9a-f]{10}\.(?P<kind>tmp|prev)$")


def leftovers(folder: Union[str, Path], finals) -> list:
    """Hidden files an earlier stage left in ``folder`` for these final names (it was killed between making
    them and cleaning up), as (path, final name, kind); files of a run that is still alive are not listed. A pid
    that now belongs to a process started after the file was last changed does not keep it unlisted."""
    found = []
    for p in sorted(Path(folder).glob(".*")):
        m = _LEFTOVER.match(p.name)
        if not m or m.group("final") not in finals:
            continue
        pid = int(m.group("pid"))
        try:
            os.kill(pid, 0)
            alive = True
        except ProcessLookupError:
            alive = False
        except OSError:
            alive = True                            # not ours to signal, so it exists
        if alive:
            # a live pid may be a newer process that took the number: the file was last changed (made, or renamed
            # to .prev) before that process started, so it cannot be that process's own
            started = process_start(pid)
            try:
                if started is None or p.lstat().st_ctime + 2 >= started:
                    continue                        # in use, or not told: left alone
            except OSError:
                continue
        found.append((p, m.group("final"), m.group("kind")))
    return found


def load(project: Union[str, Path]) -> Optional[dict]:
    path = stamp_path(project)
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and "md5" in data else None


def changed_notice(project: Union[str, Path]) -> Optional[str]:
    """One sentence when the project is not what stage wrote (its md5 differs from the stamp's), else None:
    also None for a file with no stamp, or one that cannot be read."""
    project = Path(project)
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


def keep_edited(project: Union[str, Path]) -> Optional[Path]:
    """Before a restage: when the project was changed since stage wrote it, move it aside to
    ``<name>.edited-<mtime>.3mf`` (never deleted) and return that path; else leave it and return None."""
    project = Path(project)
    if changed_notice(project) is None:
        return None
    tag = datetime.fromtimestamp(project.stat().st_mtime, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    kept = project.with_name(f"{project.stem}.edited-{tag}{project.suffix}")
    n = 1
    while kept.exists():
        n += 1
        kept = project.with_name(f"{project.stem}.edited-{tag}-{n}{project.suffix}")
    if project.is_symlink():                        # a link stays a link: the edited bytes are copied, and the fresh
        shutil.copyfile(project, kept)              # project is written through the link to its target
    else:
        project.rename(kept)
    return kept
