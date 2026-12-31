"""Run an engine's worker module in a subprocess with a timeout.

Engines whose kernels can hang or exhaust memory (build123d's OCCT, VoxelCAD's
voxel grids) execute the user's source in a worker process rather than in the
CLI. The protocol is one job file in, one result file out:

* the engine writes ``job`` (a JSON-serialisable dict) to a temp file and
  adds ``result_path`` to it;
* the worker module is run as ``python -m <module> JOB_JSON`` and writes the
  result JSON to ``result_path``, turning every failure into an ``errors``
  entry rather than an exit status;
* a timeout, a crash before the result is written, or an unreadable result
  each come back as a result dict with ``errors`` filled, so the caller never
  sees an exception.

Shared by every subprocess-hosted engine so the timeout and failure
semantics are the same across them.
"""

import json
import os
import select
import signal
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path
from typing import Any, Dict, Optional


def failed(message: str) -> Dict[str, Any]:
    """An empty result record carrying one error."""
    return {"errors": [message], "warnings": [], "images": {}, "output_path": None,
            "facet_count": 0, "metadata": {}}


def users_file(path: str, folder: str) -> Optional[str]:
    """``path`` as the user of a program in ``folder`` knows it, relative to that folder, when it is a file of theirs:
    beside the program or below it, and in no installed package or checkout of the CAD packages. Else None."""
    path = os.path.abspath(path)
    if not path.startswith(os.path.join(folder, "")) or not os.path.isfile(path):
        return None
    below = os.path.relpath(path, folder)
    known = [os.path.dirname(os.path.abspath(sys.modules[name].__file__)) for name in ("maceff_agentcad", "build123d", "voxelcad")
             if getattr(sys.modules.get(name), "__file__", None)]
    if "site-packages" in below.split(os.sep) or any(path.startswith(k + os.sep) for k in known):
        return None
    return below


def place_in_source(exc: BaseException, source: Optional[str]) -> str:
    """Where in the user's program an exception came from, as " (part.py line 7: p = fillet(p.edges(), 3))"; "" when
    it was not raised from there. A kernel's own words ("Standard_ConstructionError") name no operation, and a
    program has many. The last line reached counts, in the program or in a module kept beside or below it; a syntax
    error is at the line it names itself, which was never reached."""
    if not source:
        return ""
    folder = os.path.dirname(os.path.abspath(source))
    places = [(f.filename, f.lineno, f.line) for f in traceback.extract_tb(exc.__traceback__)]
    if isinstance(exc, SyntaxError) and exc.filename and exc.lineno:
        places.append((exc.filename, exc.lineno, exc.text))
    for name, number, text in reversed(places):
        below = users_file(name, folder)
        if below:
            line = " ".join((text or "").split())
            line = "" if line.startswith("raise ") else line            # the message is already in the error
            line = line if len(line) <= 100 else line[:97] + "..."
            return f" ({below} line {number}" + (f": {line})" if line else ")")
    return ""


def _ending(code: int) -> str:
    """How a process ended: its exit status, or the signal that killed it (a crash, or the system out of memory)."""
    try:
        return f"exit status {code}" if code >= 0 else f"killed by {signal.Signals(-code).name}"
    except ValueError:
        return f"killed by signal {-code}"


#: What run_worker tells its worker: the end of a pipe that closes when the command is gone, and the command's process id.
LIFELINE_ENV = "MACEFF_AGENTCAD_LIFELINE"


def end_with_parent(every: float = 1.0) -> None:
    """End this process when the one that started it is gone. A command that is killed (a harness's time limit) can't
    stop its worker, which would go on computing for nobody. No thread of the worker can see to it: a kernel call holds the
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


def run_worker(module: str, job: Dict[str, Any], timeout: float, *,
               label: str, cwd: Optional[Path] = None) -> Dict[str, Any]:
    """Run ``module`` on ``job``; always returns a result dict (errors filled on failure).

    ``label`` names the engine in messages ("build123d worker timed out after 120s").
    """
    with tempfile.TemporaryDirectory(prefix=f"maceff_agentcad_{label}_") as tmp:
        job_path = Path(tmp) / "job.json"
        result_path = Path(tmp) / "result.json"
        job["result_path"] = str(result_path)
        job_path.write_text(json.dumps(job), encoding="utf-8")
        cmd = [sys.executable, "-m", module, str(job_path)]
        env, ends = {**os.environ, "PYTHONIOENCODING": "utf-8"}, ()
        if os.name == "posix":
            ends = os.pipe()
            env[LIFELINE_ENV] = f"{ends[0]}:{os.getpid()}"
        try:
            proc = subprocess.run(
                cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout,
                cwd=str(cwd) if cwd else None, env=env, pass_fds=ends[:1],
            )
        except subprocess.TimeoutExpired:
            return failed(f"{label} worker timed out after {timeout:g}s")
        finally:
            for end in ends:
                os.close(end)
        if result_path.exists():
            try:
                return json.loads(result_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as e:
                return failed(f"worker result unreadable: {e}")
        tail = (proc.stderr or "").strip().splitlines()
        return failed(f"{label} worker produced no result ({_ending(proc.returncode)})" + (f": {tail[-1]}" if tail else ""))
