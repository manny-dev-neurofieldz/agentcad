"""Start a program that ends when the command that started it is gone.

A command that is killed (a harness's time limit) can't stop its worker, OpenSCAD or the slicer, which would go on for
minutes at nobody's wish. A worker of ours asks for its end itself (``end_with_parent``). Another's program is started
through this file, run as a script: it asks for the same, then becomes that program. The process stays the one that was
started, so a time limit stops it, and its exit status and the signal it died of are its own.

Only the standard library is imported here: the script runs without the package.
"""

import os
import select
import shutil
import signal
import subprocess
import sys
from typing import Dict, List, Optional

#: How this file is run as a script: without site-packages or the user's Python settings, it starts in about 10 ms.
SCRIPT: List[str] = [sys.executable, "-I", "-S", os.path.abspath(__file__)]

#: What a started process is told: the end of a pipe that closes when the command is gone, and the command's process id.
LIFELINE_ENV = "MACEFF_AGENTCAD_LIFELINE"


def end_with_parent(every: float = 1.0) -> None:
    """End this process when the one that started it is gone. A command that is killed (a harness's time limit) can't
    stop what it started, which would go on computing for nobody. No thread of a worker can see to it: a kernel call holds the
    interpreter, for minutes at worst. Linux does it by itself (no process more, which a container without an init would keep
    as a zombie); elsewhere a small process watches the pipe, which the system closes when the command dies."""
    said = os.environ.pop(LIFELINE_ENV, None)
    if said is None or os.name != "posix":
        return
    lifeline, command = (int(n) for n in said.split(":"))
    if sys.platform.startswith("linux") and _killed_with_parent():
        os.close(lifeline)
        if os.getppid() != command:                     # it died before the line above
            os._exit(1)
        return
    worker = os.getpid()
    if os.fork():
        os.close(lifeline)
        return
    try:
        nothing = os.open(os.devnull, os.O_RDWR)
        for stream in (0, 1, 2):                        # the command reads the worker's output to its end; this is no part of it
            os.dup2(nothing, stream)
        while os.getppid() == worker:
            if select.select([lifeline], [], [], every)[0]:
                if os.getppid() == worker:
                    os.kill(worker, signal.SIGKILL)
                break
    finally:
        os._exit(0)


def _killed_with_parent() -> bool:
    """Ask Linux to kill this process when its parent dies; whether it will."""
    try:
        import ctypes
        return ctypes.CDLL(None).prctl(1, signal.SIGKILL, 0, 0, 0) == 0         # PR_SET_PDEATHSIG
    except (ImportError, OSError, AttributeError):
        return False


def run(argv: List[str], *, timeout: float, env: Optional[Dict[str, str]] = None, cwd: Optional[str] = None,
        watches_itself: bool = False) -> subprocess.CompletedProcess:
    """``subprocess.run`` of ``argv`` with its output captured as text, for a program that must not outlive this command.
    ``watches_itself``: it calls ``end_with_parent``, and is started as it is."""
    env, ends = dict(os.environ if env is None else env), ()
    if os.name == "posix":
        program = argv[0] if watches_itself else shutil.which(argv[0], path=env.get("PATH"))
        if program:                                         # else it is started as it is, and Python says what is wrong
            ends = os.pipe()
            env[LIFELINE_ENV] = f"{ends[0]}:{os.getpid()}"
            argv = [*([] if watches_itself else SCRIPT), program, *argv[1:]]
    try:
        return subprocess.run(argv, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=cwd,
                              env=env, pass_fds=ends[:1])
    finally:
        for end in ends:
            os.close(end)


def main() -> None:
    """Become the program named on the command line."""
    end_with_parent()
    for name in ("SIGPIPE", "SIGXFSZ"):                     # Python ignores them, and what it becomes would inherit that
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), signal.SIG_DFL)
    try:
        os.execv(sys.argv[1], sys.argv[1:])
    except OSError as e:
        sys.exit(f"{sys.argv[1]}: {e.strerror}")


if __name__ == "__main__":
    main()
