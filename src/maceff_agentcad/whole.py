"""Files that are there whole or not at all. A disk that fills up, or a program stopped half way, leaves the first part of
a file; under its own name the next program takes it for the part. So each file is written in a folder of its own beside its
place, and takes its name when it is complete; until then an earlier file of that name stays as it was."""

import errno
import os
import shutil
import signal
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator, Optional

from maceff_agentcad.engine import ExportResult


class _Ended(BaseException):
    """A signal that ends the command, as an exception: no ``except Exception`` on the way holds it up."""


@contextmanager
def _ended_cleanly() -> Iterator[None]:
    """A ``timeout`` or a harness ends a command by SIGTERM, a closed terminal by SIGHUP, and Python then runs no
    ``finally``. While a file is being written the signal is raised instead, and when what the block holds is cleaned up, the
    command dies of it as it would have. Nothing can be done after a SIGKILL. A handler somebody else set is left alone."""
    came = []

    def end(number, frame):
        for n in held:
            signal.signal(n, signal.SIG_IGN)                 # a second one must not cut the cleaning short
        came.append(number)
        raise _Ended
    held = []
    if threading.current_thread() is threading.main_thread():
        held = [n for n in (getattr(signal, name, None) for name in ("SIGTERM", "SIGHUP")) if n and signal.getsignal(n) is signal.SIG_DFL]
        for n in held:
            signal.signal(n, end)
    try:
        yield
    finally:
        for n in held:
            signal.signal(n, signal.SIG_DFL)
        if came:
            os.kill(os.getpid(), came[0])


@contextmanager
def writing(path) -> Iterator[Path]:
    """Where to write the file that is to be at ``path``: it is put there when the block ends, and dropped when the block
    fails or the command is ended by SIGTERM. An OSError names ``path``, whatever it was about. A file that may not be
    written to is refused, though its folder would let it be replaced. Another name of the same file (a hard link) keeps what
    was in it. A device, and a file in a folder that takes no new one, are
    written in place."""
    path = Path(path)
    real = Path(os.path.realpath(path))              # a link stays one, and its file is the one written
    there = real.exists()
    if there and not real.is_file() or not os.access(real.parent, os.W_OK | os.X_OK) and os.access(real, os.W_OK):
        yield path
        return
    if there and not os.access(real, os.W_OK):
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(path))
    with _ended_cleanly():
        yield from _beside(path, real, there)


def _beside(path: Path, real: Path, there: bool) -> Iterator[Path]:
    folder = None
    try:
        folder = Path(tempfile.mkdtemp(prefix=".maceff_agentcad_", dir=real.parent))
        part = folder / real.name
        yield part
        if part.exists():                            # a writer that made nothing has said so itself
            if there:
                os.chmod(part, real.stat().st_mode & 0o7777)
            os.replace(part, real)
    except OSError as e:
        if e.filename is None or folder is None or str(e.filename).startswith(str(folder)):
            e.filename, e.filename2 = str(path), None
        raise
    finally:
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)


def put_text(path, text: str) -> Path:
    with writing(path) as part:
        part.write_text(text, encoding="utf-8")
    return Path(path)


def put_bytes(path, content: bytes) -> Path:
    with writing(path) as part:
        part.write_bytes(content)
    return Path(path)


def copy(source, path) -> Path:
    with writing(path) as part:
        shutil.copy2(source, part)
    return Path(path)


def cut_short(path: Path, fmt: str) -> str:
    """What shows that an STL or STEP file is not all there, or "". The kernel's STL writer does not look whether its
    bytes arrived; a binary STL says in its head how many triangles it holds."""
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        head = f.read(84)
        f.seek(max(0, size - 200))
        tail = f.read()
    if fmt == "step":
        return "" if b"END-ISO-10303-21" in tail else f"it stops after {size} bytes, in the middle"
    if fmt != "stl" or head.startswith(b"solid") and b"endsolid" in tail:
        return ""
    if len(head) < 84:
        return f"it stops after {size} bytes"
    due = 84 + 50 * int.from_bytes(head[80:84], "little")
    if size == due:
        return ""
    if head.startswith(b"solid") and b"facet" in tail:
        return f"it stops after {size} bytes, in the middle"
    return f"{size} of {due} bytes"


def export(path: Path, fmt: str, write: Callable[[Path], ExportResult]) -> ExportResult:
    """``write(place)``, with the file it made at ``path`` when it is a good one; else no file is left, or the earlier
    one, and the errors say so."""
    path = Path(path)
    was = path.is_file()
    result: Optional[ExportResult] = None
    with writing(path) as part:
        result = write(part)
        result.errors = [e.replace(str(part), str(path)) for e in result.errors]
        result.warnings = [w.replace(str(part), str(path)) for w in result.warnings]
        cut = cut_short(part, fmt) if result.success and part.is_file() else ""
        if cut:
            result.success = False
            result.errors.append(f"{path}: the file was not written to its end ({cut}): is the disk full?")
        elif not result.success and not result.output_path and part.is_file() and part.stat().st_size:
            result.errors.append(f"{path}: not written, it stopped after {part.stat().st_size} bytes: is the disk full?")
        if not result.success and part != path:
            part.unlink(missing_ok=True)
    if result.success:
        result.output_path = path
    else:
        result.output_path = None
        if was and path.is_file() and part != path:
            result.errors.append(f"{path} is still the one from before")
    return result
