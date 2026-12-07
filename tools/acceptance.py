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

    name, mode ("readme" | "plugin" | "bare"), question, optional timeout (seconds), max_turns,
    and the optional expectations: skills_any, commands_any, files, final_matches, max_turns_used

Modes: ``readme`` copies the repository's tracked files (git ls-files); ``plugin`` is the same copy plus a
plugin exported once per run (``plugin export --target claude-code``) and passed as --plugin-dir; ``bare``
is an empty folder. Output under DIR (default acceptance-out): ``work/NAME`` (the session's folder),
``runs/NAME.jsonl`` (stdout), ``runs/NAME.err`` (stderr).

It costs model usage and is not part of CI: run it once before each release.

Exit status: ``run`` 0 when every selected session was launched and ended (judging is separate); ``judge`` 0
when every case passes, 1 otherwise; 2 for a refusal to start (missing cases file, unknown mode, unknown case
name, missing claude executable, a case without a name or question).
"""

import argparse
import concurrent.futures
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
MODES = ("readme", "plugin", "bare")
KNOWN_KEYS = {"name", "mode", "question", "timeout", "max_turns", "skills_any", "commands_any", "files",
              "final_matches", "max_turns_used"}
LIST_KEYS = ("skills_any", "commands_any", "files", "final_matches")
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
        for key in ("commands_any", "final_matches"):
            for rx in c.get(key, []):
                try:
                    re.compile(rx)
                except re.error as exc:
                    raise Refused(f"{path}: case '{name}': bad regex in {key}: {rx!r} ({exc})")
    return cases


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
        if not src.is_file():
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


def _launch(case, claude, model, out: Path, plugin_dir, timeout_flag):
    name = case["name"]
    work = out / "work" / name
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    if case["mode"] in ("readme", "plugin"):
        _copy_repo(work)
    # what the folder holds before the session: a file the case expects must be one the session made
    # (the copied repository already holds rendered images)
    (out / "runs" / f"{name}.start").write_text(
        "".join(f"{p.relative_to(work).as_posix()}\n" for p in sorted(work.rglob("*")) if p.is_file()))
    cmd = [claude, "-p", case["question"], "--model", model]
    if case["mode"] == "plugin":
        cmd += ["--plugin-dir", str(plugin_dir)]
    cmd += ["--setting-sources", "project,local", "--allowedTools", *TOOLS,
            "--max-turns", str(case.get("max_turns", DEFAULT_MAX_TURNS)),
            "--output-format", "stream-json", "--verbose"]
    timeout = timeout_flag or case.get("timeout", DEFAULT_TIMEOUT)
    runs = out / "runs"
    with open(runs / f"{name}.jsonl", "wb") as so, open(runs / f"{name}.err", "wb") as se:
        try:
            proc = subprocess.run(cmd, cwd=work, stdin=subprocess.DEVNULL, stdout=so, stderr=se, timeout=timeout)
            return name, f"exit {proc.returncode}"
        except subprocess.TimeoutExpired:
            return name, f"timed out after {timeout} s"


def cmd_run(args):
    cases = load_cases(args.cases)
    if args.only:
        names = {c["name"] for c in cases}
        for n in args.only:
            if n not in names:
                raise Refused(f"no case named '{n}' (cases: {', '.join(sorted(names))})")
        cases = [c for c in cases if c["name"] in args.only]
    claude = find_claude(args.claude)
    if args.jobs < 1:
        raise Refused("--jobs must be at least 1")
    out = Path(args.out).resolve()
    (out / "runs").mkdir(parents=True, exist_ok=True)
    plugin_dir = out / "plugin"
    if any(c["mode"] == "plugin" for c in cases):
        if plugin_dir.exists():
            shutil.rmtree(plugin_dir)
        _export_plugin(plugin_dir)
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures = [pool.submit(_launch, c, claude, args.model, out, plugin_dir, args.timeout) for c in cases]
        for fut in concurrent.futures.as_completed(futures):
            name, how = fut.result()
            print(f"{name}: {how}")
    print(f"transcripts in {out / 'runs'}; now: python tools/acceptance.py judge CASES --out {args.out}")
    return 0


# ---------------------------------------------------------------- summarize

def read_events(path: Path):
    events = []
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    return events


def summarize_run(path: Path):
    path = Path(path)
    rec = {"run": str(path), "skills": [], "commands": [], "files_read": [], "turns": 0, "result": None,
           "ended": False, "is_error": False}
    if not path.is_file():
        return rec
    for ev in read_events(path):
        if ev.get("type") == "assistant":
            rec["turns"] += 1
            content = (ev.get("message") or {}).get("content") or []
            for item in content if isinstance(content, list) else []:
                if not isinstance(item, dict) or item.get("type") != "tool_use":
                    continue
                name, inp = item.get("name"), item.get("input") or {}
                if name == "Skill":
                    rec["skills"].append(str(inp.get("skill", inp.get("name", ""))))
                elif name == "Bash":
                    rec["commands"].append(str(inp.get("command", "")))
                elif name in ("Read", "Glob", "Grep"):
                    rec["files_read"].append(str(inp.get("file_path") or inp.get("pattern") or inp.get("path") or ""))
        elif ev.get("type") == "result":
            rec["ended"] = True
            rec["result"] = ev.get("result")
            rec["is_error"] = bool(ev.get("is_error"))
    return rec


def cmd_summarize(args):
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
            print("  " + c.replace("\n", " ")[:200])
        print("read: " + (", ".join(r["files_read"]) or "(none)"))
        print("result: " + (str(r["result"]).strip()[:600] if r["ended"] else "(no result event)"))
    return 0


# ---------------------------------------------------------------- judge

def judge_case(case, out: Path):
    """The reasons this case failed: an empty list is a pass."""
    name = case["name"]
    run = out / "runs" / f"{name}.jsonl"
    if not run.is_file():
        return [f"no run found at {run}"]
    rec = summarize_run(run)
    if not rec["ended"]:
        return ["the run ended without a result event"]
    reasons = []
    if rec["is_error"]:
        reasons.append("the result event reports an error")
    if case.get("skills_any"):
        wanted = case["skills_any"]
        if not any(s == w or s.endswith(":" + w) or s.endswith("/" + w) for s in rec["skills"] for w in wanted):
            reasons.append(f"none of the skills {wanted} was invoked (invoked: {rec['skills'] or 'none'})")
    for rx in case.get("commands_any", []):
        if not any(re.search(rx, c) for c in rec["commands"]):
            reasons.append(f"no command matched /{rx}/")
    work = out / "work" / name
    if case.get("files"):
        start = out / "runs" / f"{name}.start"
        if not start.is_file():
            reasons.append(f"no record of the files the run started with ({start}): run it again")
        else:
            before = set(start.read_text().splitlines())
            for pattern in case["files"]:
                if not any(p.is_file() and p.relative_to(work).as_posix() not in before for p in work.glob(pattern)):
                    reasons.append(f"no file matching {pattern} made by the run")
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
    if args.only:
        names = {c["name"] for c in cases}
        for n in args.only:
            if n not in names:
                raise Refused(f"no case named '{n}' (cases: {', '.join(sorted(names))})")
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
