"""One run of the slicer's program, and a second one when it crashed.

PrusaSlicer 2.9.6 on macOS now and then dies of itself a moment after its start, while several threads write the first
lines of G-code. The same project goes through the next time, so a crash is no word on the project. The second run has
one thread, and writes the same G-code.
"""

import signal
import subprocess
import sys
from typing import List

#: The signals a program dies of by its own fault, unlike one that somebody stopped.
CRASHES = {-getattr(signal, name) for name in ("SIGTRAP", "SIGSEGV", "SIGBUS", "SIGABRT", "SIGILL", "SIGFPE") if hasattr(signal, name)}
ONE_THREAD = ["--threads", "1"]
#: What the first run is given besides its options: nothing, so the slicer takes as many threads as it likes.
FIRST_RUN: List[str] = []


def run_slicer(program: str, options: List[str], timeout: float) -> subprocess.CompletedProcess:
    """``program`` with ``options``; once more, with one thread, when it crashed."""
    def once(more: List[str]) -> subprocess.CompletedProcess:
        return subprocess.run([program, *more, *options], capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)

    run = once(FIRST_RUN)
    if run.returncode in CRASHES:
        print(f"maceff_agentcad: PrusaSlicer crashed ({signal.Signals(-run.returncode).name}); running it once more, with one "
              f"thread", file=sys.stderr)
        run = once(ONE_THREAD)
    return run
