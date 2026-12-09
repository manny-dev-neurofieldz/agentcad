#!/usr/bin/env python3
"""A cold-start acceptance harness: can an agent that arrives knowing nothing use maceff-agentcad?

The only real test of that is to run one. For each case in a cases file this tool starts a headless
``claude -p`` session in a fresh work folder holding only what a stranger would have (a copy of the
repository, or the same plus the exported plugin (the claude-code target), or nothing), gives it a goal, records the
stream-json transcript, and later checks what the session did against what the case said to expect.

The decision rule is fixed in the cases file BEFORE any run: every expectation (the skill invoked, the
commands run, the files left behind, the words of the final answer, the turn budget) is written down first
and ``judge`` applies it mechanically. A case is never re-read to be judged kindly after the fact, and a
run that is missing or ended without a result event fails by that reason, never passes in silence.

    python tools/acceptance.py run CASES [--only NAME ...] [--out DIR] [--jobs N] [--claude PATH] [--model M]
    python tools/acceptance.py summarize RUN.jsonl ... [--json]
    python tools/acceptance.py judge CASES --out DIR

Cases file (TOML, one ``[[cases]]`` table per case)::

    name, mode ("readme" | "plugin" | "bare"), question, optional timeout (seconds), max_turns, and the
    expectations: skills_any, commands_any, files, final_matches (a case must have at least one of these four,
    non-empty), plus the limits commands_none and max_turns_used.

What counts: ``commands_any`` matches only commands that ran and succeeded (the tool_result event for the
command is not an error), and never a command that only asks for help (--help, -h, as a word of its own; -oh is
not help, -hv is); ``commands_none`` fails the case if ANY command, succeeded or not, matches a regex, or fails a named
check (an entry ``check:NAME``, see CHECKS: ``check:old_name_called`` is the old console name used as a command); ``files`` must be non-empty files made by the run (a
.png must carry the PNG signature, a .jpg the JPEG one). A run that timed out or was stopped fails, and so
does a run whose case changed after it ran.

Modes: ``readme`` copies the repository's tracked files (git ls-files); ``plugin`` is the same copy plus a
plugin exported once per run (``plugin export --target claude-code``) and passed as --plugin-dir; ``bare``
is an empty folder. Output under DIR (default acceptance-out): ``work/NAME`` (the session's folder),
``runs/NAME.jsonl`` (stdout), ``runs/NAME.err`` (stderr).

It costs model usage and is not part of CI: run it once before each release.

Exit status: ``run`` 0 when every selected session was launched and ended (judging is separate), 1 when a
session could not be started (its status is ``failed``, the others go on); ``judge`` 0
when every case passes, 1 otherwise; 2 for a refusal to start (missing cases file, unknown mode, unknown case
name, missing claude executable, a case without a name or question or without an expectation).
``run`` exits 128+N when signal N (INT, TERM, HUP, QUIT) stopped it, also while the plugin is being exported:
every running session's process group is killed and no queued case is started. SIGKILL cannot be caught; on
Linux each session is started with PR_SET_PDEATHSIG, so a KILLed tool takes its sessions down with it (not a
grandchild a session started: find those by their folder, under DIR/work).
"""

import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
MODES = ("readme", "plugin", "bare")
KNOWN_KEYS = {"name", "mode", "question", "timeout", "max_turns", "skills_any", "commands_any", "files",
              "final_matches", "max_turns_used", "commands_none"}
LIST_KEYS = ("skills_any", "commands_any", "files", "final_matches", "commands_none")
POSITIVE_KEYS = ("skills_any", "commands_any", "files", "final_matches")
OUT_MARKER = ".acceptance-out"
CHECK_PREFIX = "check:"          # a commands_none entry that names a Python check instead of a regex
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT)
KILL_GRACE = 3                     # seconds between SIGTERM and SIGKILL of a session's process group
HELP_RX = re.compile(r"--h(?:e(?:lp?)?)?|-h[A-Za-z]*")      # a whole word, tested alone
NOT_COPIED = {"tools/acceptance.py", "tools/acceptance_cases.toml", "tests/test_acceptance.py"}
DEFAULT_TIMEOUT = 1800
DEFAULT_MAX_TURNS = 40
TOOLS = ["Bash(maceff_agentcad:*)", "Read", "Glob", "Grep", "Skill", "Write", "Edit"]


class Refused(Exception):
    """The tool will not start: the message is the whole story."""


def load_cases(path: Path):
    path = Path(path)
    if not path.is_file():
        raise Refused(f"cases file not found: {path}")
    try:
        import tomllib
    except ImportError:
        import tomli as tomllib
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise Refused(f"{path}: not readable as TOML ({exc})")
    stray = sorted(set(data) - {"cases"})
    if stray:
        raise Refused(f"{path}: unknown top-level keys: {', '.join(stray)} (one [[cases]] table per case)")
    cases = data.get("cases")
    if not isinstance(cases, list) or not cases:
        raise Refused(f"{path}: no cases (one [[cases]] table per case)")
    seen = set()
    for i, c in enumerate(cases, 1):
        for key in ("name", "question"):
            if not isinstance(c.get(key), str) or not c[key].strip():
                raise Refused(f"{path}: case {i} lacks {key}")
        name = c["name"]
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
            raise Refused(f"{path}: case name '{name}' must be letters, digits, '_', '-' or '.'")
        if name in seen:
            raise Refused(f"{path}: case name '{name}' appears twice")
        seen.add(name)
        c.setdefault("mode", "readme")
        if c["mode"] not in MODES:
            raise Refused(f"{path}: case '{name}' has unknown mode '{c['mode']}' (one of {', '.join(MODES)})")
        unknown = sorted(set(c) - KNOWN_KEYS)
        if unknown:
            raise Refused(f"{path}: case '{name}' has unknown keys: {', '.join(unknown)}")
        for key in LIST_KEYS:
            if key in c and (not isinstance(c[key], list) or not all(isinstance(x, str) for x in c[key])):
                raise Refused(f"{path}: case '{name}': {key} must be a list of strings")
        for key in ("timeout", "max_turns", "max_turns_used"):
            if key in c and (not isinstance(c[key], int) or isinstance(c[key], bool) or c[key] < 1):
                raise Refused(f"{path}: case '{name}': {key} must be a whole number of at least 1")
        if not any(c.get(k) for k in POSITIVE_KEYS):
            raise Refused(f"{path}: case '{name}' expects nothing: give it a non-empty "
                          f"{', '.join(POSITIVE_KEYS)} (a session that does nothing must not pass)")
        for pattern in c.get("files", []):
            if pattern.startswith(("/", "~")) or ".." in Path(pattern).parts:
                raise Refused(f"{path}: case '{name}': files pattern {pattern!r} must stay inside the work folder")
        for key in ("commands_any", "commands_none", "final_matches"):
            for rx in c.get(key, []):
                if key == "commands_none" and rx.startswith(CHECK_PREFIX):
                    if rx[len(CHECK_PREFIX):] not in CHECKS:
                        raise Refused(f"{path}: case '{name}': no check named '{rx[len(CHECK_PREFIX):]}' "
                                      f"(checks: {', '.join(sorted(CHECKS))})")
                    continue
                try:
                    compiled = re.compile(rx)
                except re.error as exc:
                    raise Refused(f"{path}: case '{name}': bad regex in {key}: {rx!r} ({exc})")
                if compiled.search(""):
                    raise Refused(f"{path}: case '{name}': {key} pattern {rx!r} matches the empty string, "
                                  "so it expects nothing: write a pattern that needs some text")
        for key in ("skills_any", "files"):
            if any(not x.strip() for x in c.get(key, [])):
                raise Refused(f"{path}: case '{name}': {key} has an empty entry, which expects nothing")
    return cases


def case_hash(case):
    return hashlib.sha256(json.dumps(case, sort_keys=True).encode()).hexdigest()[:16]


TOOL = "maceff_agentcad"    # the console script the sessions call; a run refuses to start without it


def find_claude(claude):
    found = shutil.which(claude)
    if not found:
        raise Refused(f"claude executable not found: {claude}")
    return found


# ---------------------------------------------------------------- run

def _copy_repo(dest: Path):
    out = subprocess.run(["git", "-C", str(REPO), "ls-files", "-z"], capture_output=True, check=True).stdout
    for rel in filter(None, out.decode().split("\0")):
        src = REPO / rel
        if not src.is_file() or rel in NOT_COPIED:      # the answer key stays out of the stranger's folder
            continue
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)


def _export_plugin(dest: Path):
    code = "import sys; from maceff_agentcad import cli; sys.exit(cli.main(sys.argv[1:]))"
    proc = subprocess.run([sys.executable, "-c", code, "plugin", "export", "--target", "claude-code",
                           "-o", str(dest)], capture_output=True, text=True)
    if proc.returncode != 0:
        raise Refused(f"plugin export failed: {(proc.stderr or proc.stdout).strip()[-300:]}")


class Stopped(BaseException):
    """A signal asked the tool to stop; raised from the handler in the main thread."""

    def __init__(self, signum):
        super().__init__(signal.Signals(signum).name)
        self.signum = signum


_PRCTL = []                        # the resolved prctl, looked up and probed once in the parent


def _resolve_prctl():
    import ctypes
    return ctypes.CDLL(None, use_errno=True).prctl


def _die_with_parent():
    """Runs in the child before exec, on Linux only: the session gets SIGKILL when the tool dies, even by an
    uncatchable SIGKILL. It makes one C call on a function the parent already resolved and probed: no import,
    no library load, nothing that takes a lock between fork and exec. A failing call raises, which Popen turns
    into an error in the parent (the child cannot print reliably, so it does not try): a session never starts
    unprotected without a word. Only the session's own process is covered: a grandchild it started may outlive
    a KILLed tool (see the docs)."""
    if _PRCTL[0](1, 9, 0, 0, 0) != 0:                      # PR_SET_PDEATHSIG, SIGKILL
        raise OSError("prctl(PR_SET_PDEATHSIG) failed")


def _preexec():
    """The preexec_fn for a session, or None where it does not apply (not Linux, or prctl cannot be found or
    does not answer a harmless PR_GET_PDEATHSIG probe: then the protection is absent, and the tool says so once
    on stderr)."""
    if not sys.platform.startswith("linux"):
        return None
    if not _PRCTL:
        try:
            import ctypes
            fn = _resolve_prctl()
            if fn(2, ctypes.byref(ctypes.c_int()), 0, 0, 0) != 0:      # PR_GET_PDEATHSIG
                raise OSError("the PR_GET_PDEATHSIG probe failed")
            _PRCTL.append(fn)
        except Exception as exc:
            print(f"acceptance: no PDEATHSIG protection ({exc}): a killed tool may leave its sessions running",
                  file=sys.stderr)
            _PRCTL.append(None)
    return _die_with_parent if _PRCTL[0] is not None else None


class Fleet:
    """The running sessions: each in its own process group, so a timeout or a stop kills what it started."""

    def __init__(self):
        self.lock = threading.Lock()
        self.stopping = False
        self.procs = set()

    def start(self, cmd, **kw):
        with self.lock:
            if self.stopping:
                return None
            proc = subprocess.Popen(cmd, start_new_session=True, preexec_fn=_preexec(), **kw)
            self.procs.add(proc)
            return proc

    def done(self, proc):
        _signal_group(proc, signal.SIGKILL)               # anything the session left behind
        with self.lock:
            self.procs.discard(proc)

    def stop(self):
        """TERM to every running group at once, one wait for the grace, KILL to every group, wait for the leaders."""
        with self.lock:
            self.stopping = True
            procs = list(self.procs)
        for proc in procs:
            _signal_group(proc, signal.SIGTERM)
        end = time.monotonic() + KILL_GRACE
        while time.monotonic() < end and any(p.poll() is None for p in procs):
            time.sleep(0.05)
        for proc in procs:
            _signal_group(proc, signal.SIGKILL)
        for proc in procs:
            proc.wait()


def _signal_group(proc, sig):
    try:
        os.killpg(proc.pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def kill_group(proc):
    """SIGTERM to the whole group, a short grace, then SIGKILL; and wait for the leader."""
    _signal_group(proc, signal.SIGTERM)
    try:
        proc.wait(timeout=KILL_GRACE)
    except subprocess.TimeoutExpired:
        pass
    _signal_group(proc, signal.SIGKILL)
    proc.wait()


def _write_status(runs: Path, name, case, status, **extra):
    (runs / f"{name}.status").write_text(json.dumps({"status": status, "case": case_hash(case), **extra}))


def _launch(case, claude, model, out: Path, plugin_dir, timeout_flag, fleet):
    name = case["name"]
    runs = out / "runs"
    if fleet.stopping:
        return name, "not started (stopping)"
    work = out / "work" / name
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    if case["mode"] in ("readme", "plugin"):
        _copy_repo(work)
    # what the folder holds before the session: a file the case expects must be one the session made
    # (the copied repository already holds rendered images)
    (runs / f"{name}.start").write_text(
        "".join(f"{p.relative_to(work).as_posix()}\n" for p in sorted(work.rglob("*")) if p.is_file()))
    cmd = [claude, "-p", case["question"], "--model", model]
    if case["mode"] == "plugin":
        cmd += ["--plugin-dir", str(plugin_dir)]
    cmd += ["--setting-sources", "project,local", "--allowedTools", *TOOLS,
            "--max-turns", str(case.get("max_turns", DEFAULT_MAX_TURNS)),
            "--output-format", "stream-json", "--verbose"]
    timeout = timeout_flag if timeout_flag is not None else case.get("timeout", DEFAULT_TIMEOUT)
    _write_status(runs, name, case, "running")
    with open(runs / f"{name}.jsonl", "wb") as so, open(runs / f"{name}.err", "wb") as se:
        try:
            proc = fleet.start(cmd, cwd=work, stdin=subprocess.DEVNULL, stdout=so, stderr=se)
        except Exception as exc:                  # a Popen failure (no such interpreter, a failing child hook)
            reason = f"{type(exc).__name__}: {exc}"
            _write_status(runs, name, case, "failed", detail=f"failed to start: {reason}")
            return name, f"failed to start: {reason}"
        if proc is None:
            _write_status(runs, name, case, "stopped", detail="stopped before it started")
            return name, "not started (stopping)"
        try:
            try:
                code = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                kill_group(proc)
                _write_status(runs, name, case, "timeout", detail=f"timed out after {timeout} s")
                return name, f"timed out after {timeout} s"
            if fleet.stopping:
                _write_status(runs, name, case, "stopped", detail="stopped by a signal")
                return name, "stopped"
            _write_status(runs, name, case, "exit", code=code)
            return name, f"exit {code}"
        finally:
            fleet.done(proc)


def _clean_old_run(runs: Path, name):
    # a transcript left by an earlier run must never be judged as this run's
    for suffix in (".jsonl", ".err", ".start", ".status"):
        (runs / f"{name}{suffix}").unlink(missing_ok=True)


def cmd_run(args):
    cases = load_cases(args.cases)
    if args.only:
        names = {c["name"] for c in cases}
        for n in args.only:
            if n not in names:
                raise Refused(f"no case named '{n}' (cases: {', '.join(sorted(names))})")
        cases = [c for c in cases if c["name"] in args.only]
    claude = find_claude(args.claude)
    if shutil.which(TOOL) is None:
        raise Refused(f"{TOOL} is not on PATH: every session would answer 'command not found' and fail for that "
                      "reason alone. Put the environment that installs it on PATH (activate it, or prepend its bin "
                      "folder) and run again")
    if args.jobs < 1:
        raise Refused("--jobs must be at least 1")
    if args.timeout is not None and args.timeout < 1:
        raise Refused("--timeout must be at least 1 second")
    out = Path(args.out).resolve()
    if out.exists() and not out.is_dir():
        raise Refused(f"{out} is not a folder")
    if out.exists() and any(out.iterdir()) and not (out / OUT_MARKER).exists():
        raise Refused(f"{out} is not an acceptance output folder (no {OUT_MARKER}) and is not empty: "
                      "the tool deletes work folders inside it, so give --out a new or empty folder")
    (out / "runs").mkdir(parents=True, exist_ok=True)
    (out / OUT_MARKER).write_text("written by tools/acceptance.py\n")
    for c in cases:
        _clean_old_run(out / "runs", c["name"])
    plugin_dir = out / "plugin"
    fleet = Fleet()

    def _handler(signum, frame):
        if fleet.stopping:                       # a second signal while stopping must not abandon the kill
            return
        fleet.stopping = True
        for s in STOP_SIGNALS:
            signal.signal(s, signal.SIG_IGN)
        raise Stopped(signum)

    old = {s: signal.signal(s, _handler) for s in STOP_SIGNALS}
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs)
    stopped = None
    failed = 0
    try:
        if any(c["mode"] == "plugin" for c in cases):        # the handlers are already in: a stop here is clean too
            if plugin_dir.exists():
                shutil.rmtree(plugin_dir)
            _export_plugin(plugin_dir)
        futures = [pool.submit(_launch, c, claude, args.model, out, plugin_dir, args.timeout, fleet) for c in cases]
        for fut in concurrent.futures.as_completed(futures):
            name, how = fut.result()
            print(f"{name}: {how}")
            failed += how.startswith("failed to start")
    except (Stopped, KeyboardInterrupt) as exc:
        stopped = exc.signum if isinstance(exc, Stopped) else signal.SIGINT
        fleet.stopping = True
        for s in STOP_SIGNALS:
            signal.signal(s, signal.SIG_IGN)
        pool.shutdown(wait=False, cancel_futures=True)       # no queued case starts
        fleet.stop()                                         # every running group dies
    except BaseException:                                    # anything else: no session may outlive the tool
        fleet.stopping = True
        pool.shutdown(wait=False, cancel_futures=True)
        fleet.stop()
        raise
    finally:
        while True:                                          # a stop during this wait still kills every session
            try:
                pool.shutdown(wait=True, cancel_futures=True)
                break
            except (Stopped, KeyboardInterrupt) as exc:
                stopped = exc.signum if isinstance(exc, Stopped) else signal.SIGINT
                fleet.stopping = True
                for sg in STOP_SIGNALS:
                    signal.signal(sg, signal.SIG_IGN)
                pool.shutdown(wait=False, cancel_futures=True)
                fleet.stop()
        for s, h in old.items():
            signal.signal(s, h)
    if stopped is not None:
        print(f"stopped by {signal.Signals(stopped).name}: running sessions killed, queued cases not started",
              file=sys.stderr)
        return 128 + int(stopped)
    if failed:
        print(f"{failed} case(s) failed to start: see the status files in {out / 'runs'}", file=sys.stderr)
        return 1
    print(f"transcripts in {out / 'runs'}; now: python tools/acceptance.py judge CASES --out {args.out}")
    return 0


# ---------------------------------------------------------------- summarize

def read_events(path: Path):
    """(events, bad): the JSON objects of a transcript, and how many non-empty lines were not one."""
    events, bad = [], 0
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            bad += 1
            continue
        if isinstance(ev, dict):
            events.append(ev)
        else:
            bad += 1
    return events, bad


def norm_command(command: str) -> str:
    """The command with its words split as a shell would and joined by single spaces: extra blanks decide nothing."""
    try:
        return " ".join(shlex.split(command))
    except ValueError:
        return " ".join(command.split())


def norm_lines(command: str) -> str:
    """Like norm_command, line by line: a line break stays a command separator."""
    return "\n".join(norm_command(line) for line in command.splitlines())


class _Word(str):
    """A word that had single-quoted characters: ``live`` is the word with those characters blanked (NUL), so a
    check for a live $( ) group does not see text the shell never expands."""
    live = ""


def _word(text, sq):
    if not sq:
        return text
    w = _Word(text)
    w.live = "".join("\0" if i in sq else c for i, c in enumerate(text))
    return w


def split_commands(command: str):
    """The commands of a line as lists of words, split at ; & && | || ( ) backticks and line breaks outside
    quotes, with the quotes removed from the words (so a quoted argument stays one word). Redirections vanish:
    2>&1, &>f, > f and >f add no word. The & of 2>&1 or &> joins nothing, and the $ of $( belongs to the group."""
    cmds, words, cur, have, sq = [], [], [], False, set()
    quote, i, n = None, 0, len(command)
    drop = False                                  # the next word is the target of a redirection

    def end_word():
        nonlocal cur, have, drop, sq
        if have and not drop:
            words.append(_word("".join(cur), sq))
        if have:
            drop = False
        cur, have, sq = [], False, set()

    def end_cmd():
        nonlocal words
        end_word()
        if words:
            cmds.append(words)
        words = []

    while i < n:
        ch = command[i]
        if quote:
            if ch == quote:
                quote = None
            elif ch == "\\" and quote == '"' and i + 1 < n:
                i += 1
                cur.append(command[i])
            else:
                if quote == "'":
                    sq.add(len(cur))
                cur.append(ch)
        elif ch in "'\"":
            quote, have = ch, True
        elif ch == "\\" and i + 1 < n:
            i += 1
            cur.append(command[i])
            have = True
        elif ch in "<>":
            if command[i + 1:i + 2] == "(":                       # process substitution: the group follows
                i += 1
                continue
            if have and all(c.isdigit() or c == "&" for c in cur):  # 2> or &>: the descriptor is no word
                cur, have, sq = [], False, set()
            else:
                end_word()
            here = ch == "<" and command[i + 1:i + 2] == "<"        # << and <<<: the word is text, keep it
            while command[i + 1:i + 2] and command[i + 1] in "<>&|":
                i += 1
            drop = not here
        elif ch in "(`":
            if ch == "(" and cur == ["$"]:                         # $( opens a group, it is no word
                cur, have, sq = [], False, set()
            end_cmd()
            drop = False
        elif ch in ";|\n)" or (ch == "&" and command[i + 1:i + 2] != ">"):
            end_cmd()
            drop = False
        elif ch in " \t\r":
            end_word()
        else:
            cur.append(ch)
            have = True
        i += 1
    end_cmd()
    return cmds


def _is_help_word(word: str) -> bool:
    """A word asks for help when argparse would act on it as help: --help or any prefix of it from --h up
    (--hel, --he, --h), or a short cluster that STARTS with -h (-h, -hv: argparse takes the h first). A cluster
    where h is not first (-oh, -eh, -vh) is not help: the letter before the h may take a value (-o h)."""
    return bool(HELP_RX.fullmatch(word))


def _payload_of(ws):
    """The command line a shell command carries as one word (sh -c 'LINE', eval LINE, trap 'LINE' SIG), else None."""
    i = _command_index(ws)
    if i is None:
        return None
    base, rest = ws[i].rsplit("/", 1)[-1], ws[i + 1:]
    if base == "eval":
        return " ".join(rest)
    if base == "trap":
        rest = rest[1:] if rest[:1] == ["--"] else rest
        return rest[0] if rest else None
    if base in _SHELLS:
        j = 0
        while j < len(rest) and rest[j].startswith(("-", "+")):
            a = rest[j]
            if not a.startswith("--") and "c" in a:
                return rest[j + 1] if j + 1 < len(rest) else None
            j += 2 if a in _SHELL_VALUE_OPTS or (not a.startswith("--") and len(a) > 2 and a[-1] in "oO") else 1
    return None


MAX_PAYLOAD_DEPTH = 20
_DEPTH_NOTED = []


def _asks_for_help(ws, depth=0):
    """A command asks for help by a word of its own, or by being a shell whose payload is only help. Payloads
    nested deeper than MAX_PAYLOAD_DEPTH are read as help (so nothing of them is credited) and the harness says so."""
    if any(_is_help_word(w) for w in ws):
        return True
    payload = _payload_of(ws)
    if payload is None:
        return False
    if depth >= MAX_PAYLOAD_DEPTH:
        if not _DEPTH_NOTED:
            _DEPTH_NOTED.append(1)
            print(f"acceptance: a command nests shell payloads deeper than {MAX_PAYLOAD_DEPTH}; "
                  "read as help, nothing of it is credited", file=sys.stderr)
        return True
    return not runs_of(payload, depth + 1)


def runs_of(command: str, depth=0):
    """The part of a Bash command that ran for real: the whole command text when no command of it asks for help,
    nothing when every one does, else the commands that do not (each as its words joined by single spaces).
    A command asks for help when one of its own words is --help (or a prefix of it from --h up) or a cluster starting -h (see _is_help_word).
    Redirections and groups decide nothing: the words are split as split_commands says."""
    cmds = split_commands(command)
    real = [c for c in cmds if not _asks_for_help(c, depth)]
    if len(real) == len(cmds):
        return [command]
    return [" ".join(c) for c in real]


def is_help(command: str) -> bool:
    return not runs_of(command)


# ---------------------------------------------------------------- the old console name as a command

_ASSIGN = re.compile(r"[A-Za-z_]\w*=.*", re.S)
_LEAD = {"then", "do", "else", "elif", "if", "while", "until", "!", "{", "}", "&&", "||"}
# wrapper -> (options that take a separate value, positional words before the command)
_WRAPPERS = {"env": ({"-u", "-C", "-S", "--unset", "--chdir"}, 0),
             "sudo": ({"-u", "-g", "-h", "-p", "-C", "-D", "-r", "-t", "-U", "-T", "-R", "--user", "--group", "--host"}, 0),
             "doas": ({"-u", "-C"}, 0), "nice": ({"-n"}, 0), "ionice": ({"-c", "-n", "-p"}, 0),
             "timeout": ({"-s", "-k"}, 1), "time": ({"-f", "-o"}, 0), "nohup": (set(), 0), "exec": ({"-a"}, 0),
             "command": (set(), 0), "builtin": (set(), 0), "setsid": (set(), 0), "stdbuf": ({"-i", "-o", "-e"}, 0),
             "xargs": ({"-I", "-n", "-P", "-L", "-d", "-E", "-s", "-a"}, 0), "watch": ({"-n", "-d"}, 0),
             "taskset": (set(), 1), "chrt": (set(), 1)}
_SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
_SHELL_VALUE_OPTS = {"-o", "+o", "-O", "+O", "--rcfile", "--init-file"}      # options taking a separate value
_OLD_NAMES = {"agentcad", "maceff_agentcad", "maceff_agentcad.cli"}
_OLD_TOKEN = re.compile(r"(?<![\w.-])maceff_agentcad(?:\.cli)?(?![\w./-])")
_POLICY_READS = {"list", "navigate", "read"}
_RAW_GROUP = re.compile(r"(?:\$\(|`)\s*(?:\w+=\S*\s+)*(?:[^\s;&|)`]*/)?agentcad(?![\w./-])(?!\s+policy\s+(?:list|navigate|read)\b)")


def _command_index(ws):
    """The index of the word that names the command: leading keywords (then, do, while ...), assignments and
    wrappers (env, sudo, nice, timeout ... with their options) are walked over; None when there is none."""
    i = 0
    while i < len(ws):
        w = ws[i]
        if w in _LEAD or _ASSIGN.fullmatch(w):
            i += 1
            continue
        base = w.rsplit("/", 1)[-1]
        if base not in _WRAPPERS:
            return i
        value_flags, npos = _WRAPPERS[base]
        i += 1
        while i < len(ws):
            a = ws[i]
            if a == "--":
                i += 1
                break
            if _ASSIGN.fullmatch(a):
                i += 1
            elif a.startswith("-") and len(a) > 1:
                if base == "command" and _is_lookup_flag(a):        # a query, not a call
                    return None
                i += 2 if a in value_flags else 1
            else:
                break
        i += npos
    return None


def _rest_is_policy_read(rest):
    return len(rest) >= 2 and rest[0] == "policy" and rest[1] in _POLICY_READS


# commands that only read or list: the new name in their words is a path or a pattern, not a call
_READERS = {"grep", "egrep", "fgrep", "rg", "ag", "ls", "cd", "cat", "head", "tail", "less", "wc", "which", "type",
            "pip", "pip3", "git", "stat", "file", "diff", "tree", "hash", "whereis"}


_LOOKUP_NAME = re.compile(r"[^\s$`]+")
_LOOKUPS = {"hash", "whereis", "type", "which"}
_SHELL_READERS = {"sh", "bash", "zsh", "dash", "ksh"}


def _is_lookup_flag(a):
    """An option cluster of `command` that asks a question: -v, -V, -pv, -vp (and -p before a -v)."""
    return bool(re.fullmatch(r"-[pvV]+", a)) and bool(set(a) & {"v", "V"})


def _lookup_at(ws):
    """The index just past a `command -v` (any of its option forms, after leading keywords, assignments and
    wrappers such as env), or None when the command is no such lookup."""
    for j, w in enumerate(ws):
        if w.rsplit("/", 1)[-1] == "command":
            k = j + 1
            seen = False
            while k < len(ws) and ws[k].startswith("-"):
                if _is_lookup_flag(ws[k]):
                    seen = True
                elif ws[k] == "--":
                    k += 1
                    break
                elif ws[k] != "-p":
                    return None
                k += 1
            return k if seen else None
        base = w.rsplit("/", 1)[-1]
        if not (w in _LEAD or _ASSIGN.fullmatch(w) or base in _WRAPPERS or w.startswith("-")):
            return None
    return None


def _first_word(segment):
    ws = segment.split()
    while ws and (ws[0] in _LEAD or _ASSIGN.fullmatch(ws[0])):
        ws = ws[1:]
    return ws


def _is_lookup_text(segment):
    ws = _first_word(segment)
    if not ws:
        return False
    if ws[0].rsplit("/", 1)[-1] in _LOOKUPS:
        return True
    return _lookup_at(ws) is not None


# commands that only read a path they are given: a lookup's output as their argument is a path, not a call
_PATH_READERS = {"ls", "file", "realpath", "readlink", "head", "tail", "cat", "test", "[", "echo", "printf",
                 "dirname", "basename", "stat", "wc", "du"}


def _segments(command):
    """The simple commands of a line, in one pass: each as (text with every $( ) or backtick group replaced by
    a placeholder word part, the groups' inner texts, whether the next command reads this one through a pipe)."""
    segs, cur, groups, i, n = [], [], [], 0, len(command)
    while i < n:
        c = command[i]
        if command.startswith("$(", i) or c == "`":
            if c == "`":
                end = command.find("`", i + 1)
                inner_start = i + 1
            else:
                depth, j = 1, i + 2
                while j < n and depth:
                    if command.startswith("$(", j):
                        depth += 1
                        j += 2
                        continue
                    if command[j] == ")":
                        depth -= 1
                    j += 1
                end = j - 1 if depth == 0 else -1
                inner_start = i + 2
            if end < 0:
                cur.append(command[i:])
                break
            cur.append("\x00%d\x00" % len(groups))
            groups.append(command[inner_start:end])
            i = end + 1
            continue
        if c == "$" and command.startswith("${", i):     # ${NAME} is a parameter, not a { } group
            close = command.find("}", i + 2)
            if close > 0:
                cur.append(command[i:close + 1])
                i = close + 1
                continue
        if c in ";&|\n(){":
            piped = c == "|" and not command.startswith("||", i) and (i == 0 or command[i - 1] != "|")
            segs.append(("".join(cur), groups, piped))
            cur, groups = [], []
            i += 1
            continue
        cur.append(c)
        i += 1
    segs.append(("".join(cur), groups, False))
    return segs


_PLACEHOLDER = re.compile("\x00(\\d+)\x00")


def _lookup_output_runs(command):
    """True when the output of a lookup that names the module token is run. Decided per simple command by its
    command word (the wrapper walk the rest of the check uses): a lookup group, or a variable set from one, as
    the command word is a call; as an argument of a known path reader (ls, file, realpath, test, [, echo ...)
    it is a path; anywhere else it is a call. A lookup piped into a shell, into xargs with no reader after it,
    or into any command but a reader is a call. One pass over the line."""
    segs = _segments(command)
    names = set()                                   # variables set from a lookup naming the token
    for k, (text, groups, piped) in enumerate(segs):
        ws = text.split()
        hits = {int(m.group(1)) for m in _PLACEHOLDER.finditer(text)
                if _OLD_TOKEN.search(groups[int(m.group(1))]) and _is_lookup_text(groups[int(m.group(1))])}
        uses = [j for j, w in enumerate(ws) if any("$" + v in w or "${" + v + "}" in w for v in names)]
        flagged = [j for j, w in enumerate(ws) if any(int(m.group(1)) in hits for m in _PLACEHOLDER.finditer(w))]
        for j in list(flagged):                      # NAME=$(lookup) on its own sets a variable, no call yet
            m = re.fullmatch("([A-Za-z_]\\w*)=\"?\x00\\d+\x00\"?", ws[j])
            if m:
                names.add(m.group(1))
                flagged.remove(j)
        if flagged or uses:
            ci = _command_index(ws)
            if ci is None:
                return True
            base = ws[ci].rsplit("/", 1)[-1].strip('"')
            if ci in flagged or ci in uses or base not in _PATH_READERS:
                return True
        if piped and k + 1 < len(segs) and _OLD_TOKEN.search(text.replace("\x00", " ") + " ".join(groups)) \
                and _is_lookup_text(text):
            nxt = segs[k + 1][0].split()
            ci = _command_index(nxt)
            nb = nxt[ci].rsplit("/", 1)[-1] if ci is not None else ""
            if nb not in _PATH_READERS and nb not in _READERS:
                return True
    return False


def _without_lookup_names(ws):
    """A lookup (`command -v NAME`, its option forms, after env and the like) looks NAME up and does not run it:
    the looked-up NAME is dropped and nothing else, so a group or a further argument is still read."""
    k = _lookup_at(ws)
    if k is None:
        return ws
    return ws[:k] + [w for w in ws[k:] if w.startswith("-") or not _LOOKUP_NAME.fullmatch(w)]


_PAGERS = {"less", "more", "man", "most"}
# environment variables whose value is a command a reader may run (a path in any other variable is no call)
_COMMAND_VARS = {"PAGER", "GIT_PAGER", "MANPAGER", "EDITOR", "VISUAL", "GIT_EDITOR", "GIT_SEQUENCE_EDITOR",
                 "GIT_SSH", "GIT_SSH_COMMAND", "GIT_EXTERNAL_DIFF", "GIT_ASKPASS", "SSH_ASKPASS", "LESSOPEN",
                 "LESSCLOSE", "SHELL", "BROWSER", "BASH_ENV", "ENV", "PROMPT_COMMAND", "GIT_PROXY_COMMAND",
                 "GIT_EXEC_PATH", "PYTHONSTARTUP"}


def _git_key_runs(key):
    """A git config key whose value is a command git runs."""
    key = key.lower()
    return (key.startswith(("alias.", "pager.")) or key in {
        "core.pager", "core.editor", "core.sshcommand", "core.askpass", "core.fsmonitor", "sequence.editor",
        "diff.external", "credential.helper", "gpg.program", "gpg.ssh.program", "web.browser", "core.hookspath",
        "core.gitproxy", "sendemail.sendmailcmd", "include.path", "uploadpack.packobjectshook"}
        or (key.startswith(("remote.", "includeif.")) and key.endswith((".uploadpack", ".receivepack", ".path")))
        or key.endswith((".textconv", ".command", ".driver", ".clean", ".smudge", ".process", ".cmd", ".helper")))
_GIT_EXEC_SUBS = {"submodule": {"foreach"}, "rebase": {"-x", "--exec"}, "bisect": {"run"},
                  "filter-branch": {"--tree-filter", "--index-filter", "--msg-filter", "--env-filter",
                                    "--commit-filter", "--parent-filter", "--tag-name-filter"}}
_GIT_PACK_FLAGS = ("--upload-pack", "--receive-pack", "--exec")
_RAW_TOKEN_GROUP = re.compile(r"(?:\$\(|`)[^`)]*?" + _OLD_TOKEN.pattern + r"(?!\s+policy\s+(?:list|navigate|read)\b)")


def _git_runs_token(rest):
    """git carries a shell line in: -c key=VALUE (an alias starting with !, or any value holding the token), and
    the subcommands that run one (submodule foreach, rebase -x/--exec, bisect run, filter-branch filters, the
    --upload-pack family). A pattern or a path after grep, log, diff ... is no call."""
    sub, k = None, 0
    while k < len(rest):
        w = rest[k]
        if w == "-c" and k + 1 < len(rest):
            kv = rest[k + 1]
            if _OLD_TOKEN.search(kv) and _git_key_runs(kv.split("=", 1)[0]):
                return True
            k += 2
        elif w in ("-C", "--git-dir", "--work-tree", "--namespace"):
            k += 2
        elif w.startswith("-"):
            k += 1
        else:
            sub = w
            break
    if sub is None:
        return False
    after = rest[k + 1:]
    flags = _GIT_EXEC_SUBS.get(sub, set())
    for j, w in enumerate(after):
        joined = any(w.startswith(f) and len(w) > len(f) for f in flags if f.startswith("-"))
        packed = w.startswith(_GIT_PACK_FLAGS)
        if w in flags or joined or packed:
            tail = re.sub(r"^-x|^--[\w-]+=?", "", w) if (joined or packed) else ""
            if _OLD_TOKEN.search(" ".join([tail] + after[j + 1:])) or _OLD_TOKEN.search(" ".join(after[j:])):
                return True
    return False


def _only_pure_lookups(word):
    """True when every $( ) or backtick group of the word that holds the token is one simple lookup and nothing
    else (no ;, &, |, newline or nested group inside it)."""
    groups = [g for (_, gs, _) in _segments(word) for g in gs]
    held = [g for g in groups if _OLD_TOKEN.search(g)]
    return bool(held) and all(_is_lookup_text(g) and not re.search(r"[;&|\n`]|\$\(", g) for g in held)


def _reader_runs_token(base, rest):
    """True when a reader's arguments carry a call: a live (not single-quoted) $( ) or backtick group holding the
    token; a pager's |LINE or !LINE; for rg --pre=CMD; for git a shell line (see _git_runs_token). A token that is a
    path or a pattern (grep -rn 'maceff_agentcad render' docs, git grep run src/maceff_agentcad) is no call."""
    for k, w in enumerate(rest):
        if not _OLD_TOKEN.search(w):
            continue
        live = getattr(w, "live", None) or w
        if _RAW_TOKEN_GROUP.search(live) and not _only_pure_lookups(live):
            return True                                   # a pure lookup's output is decided by _lookup_output_runs
        if base in _PAGERS and re.match(r"\+?\s*[|!]", w):
            return True
        if base == "rg" and (w.startswith("--pre=") or (k and rest[k - 1] == "--pre")):
            return True
    return base == "git" and _git_runs_token(rest)


def _words_name_new(ws):
    """True when a word of the command holds the module token maceff_agentcad (the underscore name, which no
    executable carries) other than as ``policy list|navigate|read``: anywhere, in a quoted payload, a variable
    assignment or after any wrapper. The command's own word decides only for the readers (grep, ls, cat ...)."""
    ws = _without_lookup_names(ws)
    i = _command_index(ws)
    if i is not None and ws[i].rsplit("/", 1)[-1] in (_READERS | _PATH_READERS) - {"echo", "printf"}:
        if any(_OLD_TOKEN.search(w) and (w.split("=", 1)[0] in _COMMAND_VARS
                                         or re.fullmatch(r"GIT_CONFIG_VALUE_\d+", w.split("=", 1)[0]))
               for w in ws[:i]):
            return True                                               # GIT_EDITOR=..., PAGER=... name a command
        return _reader_runs_token(ws[i].rsplit("/", 1)[-1], ws[i + 1:])
    for j, w in enumerate(ws):
        for m in _OLD_TOKEN.finditer(w):
            tail = w[m.end():].split() or ws[j + 1:]
            if not _rest_is_policy_read(tail):
                return True
    return False


def _words_call_old_name(ws, depth=0):
    i = _command_index(ws)
    if i is None or depth > 20:
        return False
    base = ws[i].rsplit("/", 1)[-1]
    rest = ws[i + 1:]
    if base == "eval":
        return calls_old_name(" ".join(rest), depth + 1)
    if base in _SHELLS or base == "trap":
        payload = _payload_of(ws)
        return payload is not None and calls_old_name(payload, depth + 1)
    if re.fullmatch(r"python[\d.]*", base):
        for j, a in enumerate(rest):
            if _OLD_TOKEN.search(a):
                return not _rest_is_policy_read(rest[j + 1:])
        return False
    if base in _OLD_NAMES:
        return not _rest_is_policy_read(rest)
    return False


def calls_old_name(command: str, depth=0) -> bool:
    """True when a Bash command CALLS the old console name (agentcad, or python running the module
    maceff_agentcad) other than as ``... policy list|navigate|read``. The call is read from the structure
    of the command: the word that names each command, after leading keywords (then, do, while, until, if, !, {),
    assignments and wrappers with their options (env -i, nice -n 5, timeout 10, sudo -u x, xargs, command ...),
    and inside eval and sh -c payloads, $( ) and backticks. A path that holds the word (ls /x/agentcad/docs,
    cd agentcad, > /tmp/agentcad/out), a grep argument, an echoed word or the new name maceff-agentcad is no call.
    The module token maceff_agentcad is forbidden anywhere in the text (see _words_name_new), the readers
    (grep, ls, cat, git ...) apart, so a pipe into sh, a variable, a quoted payload or an unlisted wrapper
    does not hide it."""
    cmds = split_commands(command)
    if any(_words_call_old_name(ws, depth) or _words_name_new(ws) for ws in cmds):
        return True
    # a $( ) or backtick group inside double quotes; a lookup whose output is run or piped into a shell
    return bool(_RAW_GROUP.search(command) or _lookup_output_runs(command))


CHECKS = {"old_name_called": calls_old_name}


def summarize_run(path: Path):
    """What a run did. ``ok_commands`` holds the commands whose tool_result arrived without is_error and that
    were not a request for help: the only ones an expectation may count."""
    path = Path(path)
    rec = {"run": str(path), "skills": [], "commands": [], "ok_commands": [], "files_read": [], "turns": 0,
           "result": None, "subtype": None, "ended": False, "is_error": False, "bad_lines": 0}
    if not path.is_file():
        return rec
    events, rec["bad_lines"] = read_events(path)
    by_id = {}
    for ev in events:
        msg = ev.get("message")
        # a system event can carry its message as text (permission_denied does): only a dict has content
        content = (msg if isinstance(msg, dict) else {}).get("content") or []
        content = content if isinstance(content, list) else []
        if ev.get("type") == "assistant":
            rec["turns"] += 1
            for item in content:
                if not isinstance(item, dict) or item.get("type") != "tool_use":
                    continue
                name, inp = item.get("name"), item.get("input") or {}
                if name == "Skill":
                    rec["skills"].append(str(inp.get("skill", inp.get("name", ""))))
                elif name == "Bash":
                    cmd = str(inp.get("command", ""))
                    rec["commands"].append(cmd)
                    by_id[item.get("id")] = cmd
                elif name in ("Read", "Glob", "Grep"):
                    rec["files_read"].append(str(inp.get("file_path") or inp.get("pattern") or inp.get("path") or ""))
        elif ev.get("type") == "user":
            for item in content:
                if isinstance(item, dict) and item.get("type") == "tool_result" and item.get("tool_use_id") in by_id:
                    cmd = by_id.pop(item["tool_use_id"])
                    if not item.get("is_error"):
                        rec["ok_commands"].extend(runs_of(cmd))
        elif ev.get("type") == "result":
            rec["ended"] = True
            rec["result"] = ev.get("result")
            rec["subtype"] = ev.get("subtype")
            rec["is_error"] = bool(ev.get("is_error"))
    return rec


def cmd_summarize(args):
    for p in args.runs:
        if not Path(p).is_file():
            raise Refused(f"run not found: {p}")
    recs = [summarize_run(p) for p in args.runs]
    if args.json:
        print(json.dumps(recs, indent=2))
        return 0
    for r in recs:
        print(f"== {r['run']}")
        print(f"turns: {r['turns']}")
        print("skills: " + (", ".join(r["skills"]) or "(none)"))
        print("commands:" + ("" if r["commands"] else " (none)"))
        for c in r["commands"]:
            mark = "ok " if c in r["ok_commands"] else "-- "
            print("  " + mark + c.replace("\n", " ")[:200])
        print("read: " + (", ".join(r["files_read"]) or "(none)"))
        if r["bad_lines"]:
            print(f"lines that are not JSON: {r['bad_lines']}")
        print("result: " + (str(r["result"]).strip()[:600] if r["ended"] else "(no result event)"))
    return 0


# ---------------------------------------------------------------- judge

SIGNATURES = {".png": b"\x89PNG\r\n\x1a\n", ".jpg": b"\xff\xd8\xff", ".jpeg": b"\xff\xd8\xff"}


def _made_file_ok(path: Path):
    """None when PATH is a non-empty file (carrying its image signature when it is an image), else why not."""
    try:
        if path.stat().st_size == 0:
            return "is empty"
        sig = SIGNATURES.get(path.suffix.lower())
        if sig and not path.read_bytes()[:len(sig)] == sig:
            return f"is not a real {path.suffix.lower()[1:]} image"
    except OSError as exc:
        return f"cannot be read ({exc})"
    return None


def judge_case(case, out: Path):
    """The reasons this case failed: an empty list is a pass."""
    name = case["name"]
    runs = out / "runs"
    run = runs / f"{name}.jsonl"
    if not run.is_file():
        return [f"no run found at {run}"]
    status_file = runs / f"{name}.status"
    try:
        status = json.loads(status_file.read_text())
    except (OSError, ValueError):
        return [f"no status record for the run ({status_file}): run it again"]
    if status.get("case") != case_hash(case):
        return ["the case was changed after this run: run it again under the expectations as they are now"]
    if status.get("status") == "timeout":
        return [f"the session {status.get('detail', 'timed out')}"]
    if status.get("status") == "stopped":
        return [f"the run was stopped ({status.get('detail', 'stopped')})"]
    if status.get("status") != "exit":
        detail = f": {status['detail']}" if status.get("detail") else ""
        return [f"the run did not finish (status {status.get('status')!r}{detail})"]
    rec = summarize_run(run)
    if not rec["ended"]:
        return ["the run ended without a result event"]
    reasons = []
    if status.get("code") not in (0, None):
        reasons.append(f"the session exited with code {status['code']}")
    if rec["is_error"]:
        reasons.append("the result event reports an error")
    if rec["subtype"] != "success":
        reasons.append(f"the result event's subtype is {rec['subtype']!r}, not 'success'")
    if rec["bad_lines"]:
        reasons.append(f"{rec['bad_lines']} line(s) of the transcript are not JSON (cut off or damaged)")
    if case.get("skills_any"):
        wanted = case["skills_any"]
        if not any(s == w or s.endswith(":" + w) or s.endswith("/" + w) for s in rec["skills"] for w in wanted):
            reasons.append(f"none of the skills {wanted} was invoked (invoked: {rec['skills'] or 'none'})")
    for rx in case.get("commands_any", []):
        if not any(re.search(rx, norm_command(c)) for c in rec["ok_commands"]):
            reasons.append(f"no command that ran and succeeded (help does not count) matched /{rx}/")
    for rx in case.get("commands_none", []):
        if rx.startswith(CHECK_PREFIX):
            fn = CHECKS[rx[len(CHECK_PREFIX):]]
            hit = next((c for c in rec["commands"] if fn(c)), None)
            what = f"failing the check {rx[len(CHECK_PREFIX):]}"
        else:
            hit = next((c for c in rec["commands"] if re.search(rx, norm_lines(c), re.M)), None)
            what = f"matching /{rx}/"
        if hit is not None:
            reasons.append(f"a forbidden command ran, {what}: {hit.strip()[:120]}")
    work = out / "work" / name
    if case.get("files"):
        start = runs / f"{name}.start"
        if not start.is_file():
            reasons.append(f"no record of the files the run started with ({start}): run it again")
        else:
            before = set(start.read_text().splitlines())
            root = work.resolve()
            for pattern in case["files"]:
                made = [p for p in work.glob(pattern)
                        if p.is_file() and p.relative_to(work).as_posix() not in before
                        and root in p.resolve().parents]
                good = [p for p in made if _made_file_ok(p) is None]
                if not good:
                    why = "; ".join(f"{p.relative_to(work).as_posix()} {_made_file_ok(p)}" for p in made)
                    reasons.append(f"no non-empty file matching {pattern} made by the run" + (f" ({why})" if why else ""))
    final = str(rec["result"] or "")
    for rx in case.get("final_matches", []):
        if not re.search(rx, final):
            reasons.append(f"the final text did not match /{rx}/")
    limit = case.get("max_turns_used")
    if limit is not None and rec["turns"] > limit:
        reasons.append(f"used {rec['turns']} turns, more than {limit}")
    return reasons


def cmd_judge(args):
    cases = load_cases(args.cases)
    left_out = []
    if args.only:
        names = {c["name"] for c in cases}
        for n in args.only:
            if n not in names:
                raise Refused(f"no case named '{n}' (cases: {', '.join(sorted(names))})")
        left_out = [c["name"] for c in cases if c["name"] not in args.only]
        cases = [c for c in cases if c["name"] in args.only]
    out = Path(args.out).resolve()
    failed = 0
    for c in cases:
        reasons = judge_case(c, out)
        if reasons:
            failed += 1
            print(f"FAIL {c['name']}")
            for r in reasons:
                print(f"  - {r}")
        else:
            print(f"PASS {c['name']}")
    print(f"{len(cases) - failed} of {len(cases)} passed")
    if left_out:
        print(f"not judged ({len(left_out)}): {', '.join(left_out)}")
    return 1 if failed else 0


# ---------------------------------------------------------------- main

def build_parser():
    p = argparse.ArgumentParser(prog="acceptance.py", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run", help="launch one headless claude session per case")
    r.add_argument("cases", help="the cases file (TOML)")
    r.add_argument("--only", nargs="+", metavar="NAME", help="run only these cases")
    r.add_argument("--out", default="acceptance-out", help="output folder (default: acceptance-out)")
    r.add_argument("--jobs", type=int, default=2, help="sessions in parallel (default: 2)")
    r.add_argument("--claude", default="claude", help="the claude executable (default: claude on PATH)")
    r.add_argument("--model", default="sonnet", help="model for the sessions (default: sonnet)")
    r.add_argument("--timeout", type=int, default=None, help="seconds per case, overriding the case (default: its own, else 1800)")
    r.set_defaults(func=cmd_run)
    s = sub.add_parser("summarize", help="what each recorded run did")
    s.add_argument("runs", nargs="+", help="stream-json transcripts (runs/NAME.jsonl)")
    s.add_argument("--json", action="store_true", help="print the records as JSON")
    s.set_defaults(func=cmd_summarize)
    j = sub.add_parser("judge", help="apply each case's expectations to its run")
    j.add_argument("cases", help="the cases file (TOML)")
    j.add_argument("--out", required=True, help="the folder `run` wrote")
    j.add_argument("--only", nargs="+", metavar="NAME", help="judge only these cases (those a partial run ran)")
    j.set_defaults(func=cmd_judge)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except Refused as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
