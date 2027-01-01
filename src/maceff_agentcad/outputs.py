"""Where a command is told to write: refused before the work when nothing can be written there, and said in a line when
the writing fails after it. A part that took minutes to compare ended in a traceback for want of a folder."""

import errno
import os
from pathlib import Path
from typing import Iterator, Optional, Tuple

from maceff_agentcad.params import BadValue

FILE, FOLDER, EITHER = "file", "folder", "file or folder"
#: Commands whose ``-o`` is a folder, and those that take a name for either; every other ``-o`` is a file.
_FOLDERS = {"gallery", "plugin", "stage", "gcode thumbnails"}
_EITHER = {"export", "printer get", "gcode view"}
#: What the machine refuses, whatever the command was doing: never a fault of the program.
_REFUSED = {errno.EACCES, errno.EPERM, errno.EROFS, errno.ENOSPC, errno.EDQUOT, errno.EFBIG}


def named(args) -> Iterator[Tuple[str, str, str]]:
    """(option, value, FILE, FOLDER or EITHER) for each place to write that the command line names."""
    group = args.command
    sub = getattr(args, f"{group}_cmd", None) or getattr(args, f"{group}_command", None)
    command = f"{group} {sub}" if sub else group
    kind = FOLDER if {group, command} & _FOLDERS else EITHER if command in _EITHER else FILE
    for option, name, what in (("-o", "output", kind), ("-o", "output_dir", FOLDER), ("--artifact", "artifact", FOLDER),
                               ("-b", "base_dir", FOLDER), ("--png", "png", FOLDER if group == "probe" else EITHER)):
        value = getattr(args, name, None)
        if isinstance(value, str):
            yield option, value, what


def refuse(args) -> None:
    """BadValue when a place the command line names cannot be written to. Nothing is created here."""
    for option, value, kind in named(args):
        path = Path(value)
        if not value:
            raise BadValue(f"{option} '': name a {kind}")
        try:
            if kind == FILE and path.is_dir():
                raise BadValue(f"{option} {value}: this is a folder; name a file")
            if kind == FOLDER and path.exists() and not path.is_dir():
                raise BadValue(f"{option} {value}: this is a file; name a folder")
            if path.exists() and not path.is_dir():     # written over in place, whatever its folder allows: /dev/null
                if not os.access(path, os.W_OK):
                    raise BadValue(f"{option} {value}: this file can't be written to")
                continue
            at = path if path.is_dir() else path.parent
            while not at.exists():
                at = at.parent
        except OSError as e:                        # a name longer than the file system takes
            raise BadValue(f"{option} {value}: {e.strerror or e}") from None
        if not at.is_dir():
            raise BadValue(f"{option} {value}: {at} is a file, not a folder")
        # a folder that takes no new file may hold those of an earlier run, which are written over in place
        again = at == path and os.access(at, os.X_OK) and any(os.access(file, os.W_OK) for file in at.glob("*") if file.is_file())
        if not again and not os.access(at, os.W_OK | os.X_OK):
            raise BadValue(f"{option} {value}: {at} can't be written to")


def failed(e: OSError, args) -> Optional[str]:
    """What to say of an error that ended a command, when it is the machine's or lies at a place the command line
    names; None for any other, which is ours."""
    where = str(e.filename) if e.filename else ""
    ours = e.errno not in _REFUSED and not any(
        where and Path(os.path.abspath(value)) in (Path(os.path.abspath(where)), *Path(os.path.abspath(where)).parents)
        for _, value, _ in named(args))
    return None if ours else ": ".join(s for s in (where, e.strerror or str(e)) if s)
