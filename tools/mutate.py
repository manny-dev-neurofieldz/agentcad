#!/usr/bin/env python3
"""A mutation runner: break the code one edit at a time and see whether the test written for that edit notices.

A mutant is a record: the file to edit, the exact text to replace, the text to put there, and the pytest node
id of the test that should fail with the edit in place. The records are a JSON or a TOML file::

    {"mutants": [{"file": "src/pkg/calc.py", "old": "a + b", "new": "a - b",
                  "test": "tests/test_calc.py::test_add"}]}

(TOML: one ``[[mutants]]`` table per mutant, the same four keys.)

    python tools/mutate.py MUTANTS [--repo DIR] [--src DIR] [--python PYTHON]

Rules the runner holds itself to:

* it refuses to start while a target file has uncommitted changes, so the restore can never lose work;
* an edit is applied only when the old text is found exactly once;
* each mutant runs only its named test, with ``PYTHONPATH`` set to an ABSOLUTE source folder (a relative one
  lets a worker subprocess import another checkout of the package);
* the file is restored in a ``finally`` block and its sha256 must equal the one taken before the edit, or the
  runner stops loudly; SIGTERM and SIGHUP are turned into an exception while it runs, so the ``finally`` runs
  for them too, and each test runs in its own process group, which is killed when the runner stops;
* every run gets its own bytecode folder, so a cached .pyc of the unmutated file cannot hide an edit;
* a named test that fails without the edit is reported as a broken baseline, not as a caught mutant.

Per mutant it says CAUGHT (the named test failed with the edit in place), MISSED (it passed), or ERROR (the
test could not run: a collection error, no such test). Exit 0 when every mutant was caught, 1 otherwise,
3 when a signal stopped it (the file restored, its test stopped),
2 for a refusal to start.
"""

import argparse
import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

CAUGHT, MISSED, ERROR, BASELINE = "CAUGHT", "MISSED", "ERROR", "BASELINE-FAILS"


class Refused(Exception):
    """The runner will not start, or must stop: the message is the whole story."""


class Stopped(BaseException):
    """A signal asked the runner to stop: raised from the handler so every ``finally`` restores what it changed."""


def _stop(signum, frame):
    raise Stopped(signal.Signals(signum).name)


def load_mutants(path: Path):
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".toml":
        try:
            import tomllib
        except ImportError:
            import tomli as tomllib
        data = tomllib.loads(text)
    else:
        data = json.loads(text)
    mutants = data.get("mutants") if isinstance(data, dict) else data
    if not isinstance(mutants, list) or not mutants:
        raise Refused(f"{path}: no mutants (a list under the key 'mutants')")
    for i, m in enumerate(mutants, 1):
        missing = [k for k in ("file", "old", "new", "test") if not isinstance(m.get(k), str) or (k != "new" and not m[k])]
        if missing:
            raise Refused(f"{path}: mutant {i} lacks {', '.join(missing)} (each has file, old, new and test)")
    return mutants


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _dirty(repo: Path, rel: str) -> bool:
    done = subprocess.run(["git", "-C", str(repo), "status", "--porcelain", "--", rel],
                          capture_output=True, text=True)
    if done.returncode != 0:
        raise Refused(f"cannot ask git about {rel}: {done.stderr.strip()}")
    return bool(done.stdout.strip())


def _run_test(repo: Path, src: Path, python: str, node: str) -> int:
    # A fresh bytecode folder for every run: a .pyc is trusted when the source's mtime (to the second) and
    # size match, and a mutant often keeps both, so a cached copy of the unmutated file would hide the edit.
    with tempfile.TemporaryDirectory() as pycache:
        env = dict(os.environ, PYTHONPATH=str(src), PYTHONPYCACHEPREFIX=pycache)
        # its own process group, so stopping the runner stops the test and anything it started
        proc = subprocess.Popen([python, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", node],
                                cwd=repo, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                start_new_session=True)
        try:
            return proc.wait()
        except BaseException:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
            raise


def run(mutants, repo: Path, src: Path, python: str = sys.executable):
    """[(mutant, outcome)] for every mutant, in order."""
    repo, src = repo.resolve(), src.resolve()
    for m in mutants:
        target = repo / m["file"]
        if not target.is_file():
            raise Refused(f"{m['file']} is not a file under {repo}")
        if _dirty(repo, m["file"]):
            raise Refused(f"{m['file']} has uncommitted changes. If they are a mutant a stopped run left, restore "
                          f"the file with `git checkout -- {m['file']}`; if they are your work, commit or stash "
                          "it first, since the runner restores a file from what it read, not from git")
    results = []
    handlers = {s: signal.signal(s, _stop) for s in (signal.SIGTERM, signal.SIGHUP)}
    try:
        _each(mutants, repo, src, python, results)
    finally:
        for s, h in handlers.items():
            signal.signal(s, h)
    return results


def _each(mutants, repo, src, python, results):
    for m in mutants:
        target = repo / m["file"]
        original = target.read_bytes()
        before = hashlib.sha256(original).hexdigest()
        text = original.decode("utf-8")
        if text.count(m["old"]) != 1:
            raise Refused(f"{m['file']}: the old text {m['old']!r} is found {text.count(m['old'])} times, "
                          "not exactly once")
        if _run_test(repo, src, python, m["test"]) != 0:
            results.append((m, BASELINE))
            continue
        try:
            target.write_text(text.replace(m["old"], m["new"], 1), encoding="utf-8")
            code = _run_test(repo, src, python, m["test"])
        finally:
            target.write_bytes(original)
        if _sha(target) != before:
            raise Refused(f"{m['file']} was not restored: its sha256 differs from the one taken before the edit")
        results.append((m, MISSED if code == 0 else CAUGHT if code == 1 else ERROR))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Apply each mutant, run its own test, report CAUGHT or MISSED.")
    ap.add_argument("mutants", help="A JSON or TOML file of mutant records (file, old, new, test)")
    ap.add_argument("--repo", default=".", help="The repository the mutant files are relative to (default: .)")
    ap.add_argument("--src", help="The source folder to put on PYTHONPATH, absolute or relative to the "
                                  "working directory (default: REPO/src)")
    ap.add_argument("--python", default=sys.executable, help="The interpreter that runs pytest")
    args = ap.parse_args(argv)
    repo = Path(args.repo).resolve()
    src = Path(args.src).resolve() if args.src else repo / "src"
    try:
        results = run(load_mutants(Path(args.mutants)), repo, src, args.python)
    except (Refused, OSError, ValueError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    except Stopped as e:
        print(f"Stopped by {e}: the file being mutated was restored and its test stopped", file=sys.stderr)
        return 3
    for m, outcome in results:
        print(f"{outcome:<14} {m['file']}: {m['old']!r} -> {m['new']!r}  [{m['test']}]")
    bad = [o for _, o in results if o != CAUGHT]
    print(f"{len(results) - len(bad)} of {len(results)} mutant(s) caught by their own test")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
