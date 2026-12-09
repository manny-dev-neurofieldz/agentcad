"""A staged project's stamp: who wrote it, when, and the md5 of what was written, in ``<name>.stamp.json``
beside it. A later reader compares the file with the stamp, so a project another program saved over is
reported before it is analysed as this tool's own output. A project with no stamp (an older one, or one
from elsewhere) is never reported on."""

import errno
import hashlib
import json
import os
import sys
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
    for _, final in pairs:
        if Path(final).is_dir():
            raise OSError(errno.EISDIR, f"{Path(final).name} is a directory in {Path(final).parent}")
    held = []                                       # (final, hold) for files that were there
    placed = []
    try:
        for tmp, final in pairs:
            if Path(final).exists():
                hold = Path(final).with_name(Path(final).name + ".prev")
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
    project.rename(kept)
    return kept
