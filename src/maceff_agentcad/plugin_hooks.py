"""The plugin's hooks: what a harness session is told, or refused, around maceff-agentcad's own commands.

Each hook reads the harness's JSON payload on stdin and answers with JSON on stdout, or with nothing when it has
nothing to say. They run through the installed ``maceff_agentcad plugin hook EVENT`` (the plugin's hooks/run.sh finds it,
or says how to install it), so the plugin holds no maceff-agentcad code:

    session-start   maceff-agentcad is installed at the plugin's version, or the session is told what differs.
    post-tool-use   after a shell call that ran ``maceff_agentcad session iterate``: the iteration's tray warnings and
                    findings, and the renders to read before the next iterate; or, when the call failed or
                    recorded nothing new, that it recorded no new iteration.
    pre-tool-use    an edit (Edit, Write, MultiEdit, NotebookEdit) of a file a library's [library] table guards
                    is denied, with the library's own practice as the reason.

The guard sees the edits the harness makes through those tools, not what a program it runs writes.
"""
import contextlib
import fnmatch
import io
import json
import os
import re
import shlex
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import maceff_agentcad
from maceff_agentcad.config import tomllib
from maceff_agentcad.textfile import read_toml

EVENTS = ("session-start", "post-tool-use", "pre-tool-use")
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
#: How many tray warnings and findings one iteration's context carries before it says how many more there are.
SHOWN = 8
#: Where the reasoning behind a hook's refusal or warning lives; said with each one.
WHY = "Why: maceff_agentcad policy navigate maceff-agentcad-plugin (the hooks, the library guard)."


def _warn(text: str) -> None:
    """A hook that cannot do its work says so on stderr, where the harness's hook log shows it, and stays out of
    the session's way; it never fails a tool call over its own trouble."""
    print(f"maceff_agentcad plugin hook: {text}", file=sys.stderr)


def _context(event: str, text: str) -> Dict[str, Any]:
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}


def session_start(payload: Dict[str, Any], plugin_version: Optional[str]) -> Optional[Dict[str, Any]]:
    """Nothing when the installed maceff-agentcad is the plugin's version; else what differs and what to do."""
    if not plugin_version or plugin_version == maceff_agentcad.__version__:
        return None
    return _context("SessionStart", (
        f"The maceff_agentcad plugin was exported from maceff_agentcad {plugin_version}, but the maceff-agentcad command here is "
        f"{maceff_agentcad.__version__}. Its skills may name commands or flags this install does not have, or miss "
        f"ones it has: install maceff-agentcad {plugin_version}, or export the plugin again from this install "
        f"(maceff_agentcad plugin export --target claude-code -o DIR). {WHY}"))


# --- after maceff_agentcad session iterate ---------------------------------------------------------------

#: What ends one command of a shell line and starts the next.
_ENDS = ";&|()\n"


def _cd(folder: Path, args: List[str]) -> Path:
    """Where ``cd`` with these arguments leaves a shell that was in ``folder``."""
    while args and re.fullmatch(r"-[LPe@]+", args[0]):
        args = args[1:]
    if args[:1] == ["--"]:
        args = args[1:]
    if args[:1] == ["-"]:                                # the folder before: not followed
        return folder
    with contextlib.suppress(RuntimeError):              # ~name of no user here, or no home: the shell stays
        return folder / Path(args[0] if args else "~").expanduser()
    return folder


def _iterate_calls(command: str, cwd: Optional[str] = None) -> List[Tuple[str, str]]:
    """(project, the folder the shell is in) of each ``maceff_agentcad session iterate`` in a shell command line. The
    command's own parser finds the project, since options may stand before it; a ``cd`` before it on the line counts,
    and one inside parentheses only until they close."""
    from maceff_agentcad.cli import build_parser

    lexer = shlex.shlex(command.replace("\\\n", " "), posix=True, punctuation_chars=_ENDS)
    lexer.whitespace, lexer.whitespace_split, lexer.commenters = " \t\r", True, ""
    try:
        words = list(lexer)
    except ValueError:
        return []
    calls: List[Tuple[List[str], str]] = []              # each call, and the punctuation after it
    call: List[str] = []
    for w in words:
        if w.strip(_ENDS):
            call.append(w)
        else:
            calls.append((call, w))
            call = []
    calls.append((call, ""))
    found, folder, outside = [], Path(cwd or "."), []
    for call, after in calls:
        if call[:1] == ["cd"]:
            folder = _cd(folder, call[1:])
        for i, w in enumerate(call):
            if Path(w).name != "maceff_agentcad" or call[i + 1:i + 3] != ["session", "iterate"]:
                continue
            try:
                with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                    args, _ = build_parser().parse_known_args(call[i + 1:])
            except SystemExit:            # a call the command itself refuses, or --help
                continue
            found.append((args.project, str(folder)))
        for mark in after:
            if mark == "(":
                outside.append(folder)
            elif mark == ")" and outside:
                folder = outside.pop()
    return found


def _project_dir(project: str, cwd: Optional[str]) -> Optional[Path]:
    """The folder of the project the command itself would find from ``cwd``, when it has a session."""
    from maceff_agentcad.cli import _project_path

    with contextlib.redirect_stderr(io.StringIO()):                 # the command has said what it had to say
        try:
            folder = _project_path(project, cwd or ".")
        except ValueError:                          # two parts of that name: the command was refused
            return None
    return folder if (folder / "_work" / "session.json").is_file() else None


#: Beside the session record: the last iteration this hook told the session about, by its number and the time it
#: was recorded. The time is the key: a session started again numbers from 1, and its v1 is not the old v1.
SEEN = "plugin_hook_seen.json"


def _call_failed(payload: Dict[str, Any]) -> bool:
    """Whether the harness reports the shell call as cut short. A shell call that exits non-zero gets no
    post-tool-use call at all; one that exits 0 carries stdout, stderr and ``interrupted``, and no exit status. So
    an iterate that failed inside a line that still exited 0 (``iterate ...; echo done``) is found by the seen
    marker, not here."""
    response = payload.get("tool_response")
    return isinstance(response, dict) and bool(response.get("interrupted"))


def _key(it: Dict[str, Any]) -> Dict[str, Any]:
    return {"iteration": it.get("number"), "timestamp": it.get("timestamp")}


def _seen(work: Path) -> Optional[Dict[str, Any]]:
    try:
        seen = json.loads((work / SEEN).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return seen if isinstance(seen, dict) else None


def _iteration_context(project: str, project_dir: Path, failed: bool = False) -> Optional[str]:
    work = project_dir / "_work"
    try:
        state = json.loads((work / "session.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        _warn(f"{work / 'session.json'} cannot be read ({e}); nothing said about the iteration")
        return None
    iterations = state.get("iterations") or []
    it = iterations[-1] if iterations else None
    number = it.get("number") if it else None
    if failed or (it is not None and _key(it) == _seen(work)):
        latest = f"the latest is still iteration {number}" if it else "it has no iteration yet"
        return (f"maceff_agentcad session iterate recorded no new iteration of {project} ({latest}): the call failed or "
                f"was refused, and its own output says why. Fix that before reading any render.")
    if it is None:
        return None
    try:
        (work / SEEN).write_text(json.dumps(_key(it)), encoding="utf-8")
    except OSError as e:
        _warn(f"{work / SEEN} cannot be written ({e}); a later failed iterate may be reported as this one")
    lines = [f"maceff_agentcad session iterate recorded iteration {number} of {project}."]
    warnings = list((it.get("report") or {}).get("warnings") or [])
    findings = [f for f in ((it.get("judgments") or {}).get("findings") or [])
                if f.get("severity") != "ok" and f.get("message") not in warnings]
    said = [f"tray: {w}" for w in warnings] + [
        f"{f.get('rule') or f.get('key')}: {f.get('sentence') or f.get('message') or f.get('why') or ''}".rstrip(": ")
        for f in findings]
    if said:
        lines.append(f"{len(said)} warning(s) and finding(s):")
        lines += [f"- {s}" for s in said[:SHOWN]]
        if len(said) > SHOWN:
            lines.append(f"- and {len(said) - SHOWN} more: maceff_agentcad session status {project}")
    else:
        lines.append("No tray warnings or findings.")
    images = sorted((it.get("image_paths") or {}).values())
    if images:
        lines.append("Read these renders, and say what each shows, before the next iterate (the render gate): "
                     + ", ".join(images))
    return "\n".join(lines)


def post_tool_use(payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if payload.get("tool_name") != "Bash":
        return None
    command = str((payload.get("tool_input") or {}).get("command") or "")
    texts = []
    failed = _call_failed(payload)
    for project, cwd in _iterate_calls(command, payload.get("cwd")):
        # the harness may name the folder the shell was in before the line, or the one it ended in
        folder = _project_dir(project, cwd) or _project_dir(project, payload.get("cwd"))
        text = _iteration_context(project, folder, failed) if folder else None
        if text:
            texts.append(text)
    return _context("PostToolUse", "\n\n".join(texts)) if texts else None


# --- the library guard ----------------------------------------------------------------------------

def _library(start: Path) -> Optional[tuple]:
    """(folder, table) of the nearest maceff-agentcad.toml above ``start`` that has a [library] table."""
    if tomllib is None:
        _warn("no TOML reader in this Python (install tomli); no library guard is applied")
        return None
    for folder in [start, *start.parents]:
        config = folder / "maceff-agentcad.toml"
        if config.is_file():
            try:
                table = read_toml(config).get("library")
            except (OSError, ValueError) as e:
                _warn(f"{e}; a [library] guard it may hold is not applied")
                continue
            if isinstance(table, dict):
                return folder, table
    return None


def case_insensitive(folder: Path) -> bool:
    """Whether the volume ``folder`` is on ignores case in names (macOS and Windows by default): its maceff-agentcad.toml
    is also found, as the same file, under the name spelled in the other case."""
    config = folder / "maceff-agentcad.toml"
    other = folder / "MACEFF-AGENTCAD.TOML"
    try:
        return other.exists() and os.path.samefile(config, other)
    except OSError:
        return False


def guarded_by(path: Path) -> Optional[str]:
    """The reason an edit of ``path`` is refused, or None. A [library] table's ``guarded`` globs are relative to
    its maceff-agentcad.toml; ``practice`` says what to do instead. On a volume that ignores case the match ignores it
    too, since a path spelled in another case there names the same guarded file."""
    path = path.resolve()
    found = _library(path.parent)
    if not found:
        return None
    folder, table = found
    globs = table.get("guarded") or []
    globs = [globs] if isinstance(globs, str) else [str(g) for g in globs]
    try:
        rel = path.relative_to(folder).as_posix()
    except ValueError:
        return None
    fold = case_insensitive(folder)
    for pattern in globs:
        if fnmatch.fnmatchcase(rel.casefold(), pattern.casefold()) if fold else fnmatch.fnmatchcase(rel, pattern):
            practice = str(table.get("practice") or "").strip()
            return (f"{rel} is guarded by the [library] table of {folder / 'maceff-agentcad.toml'} (pattern {pattern!r})."
                    + (f" {practice}" if practice else " Change it the way the library's own notes say, not by "
                                                       "editing it in place.") + f" {WHY}")
    return None


def pre_tool_use(payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if payload.get("tool_name") not in EDIT_TOOLS:
        return None
    tool_input = payload.get("tool_input") or {}
    target = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not target:
        return None
    path = Path(target)
    if not path.is_absolute():
        path = Path(payload.get("cwd") or ".") / path
    reason = guarded_by(path)
    if not reason:
        return None
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


def run(event: str, payload: Dict[str, Any], plugin_version: Optional[str] = None) -> Optional[Dict[str, Any]]:
    if event == "session-start":
        return session_start(payload, plugin_version)
    if event == "post-tool-use":
        return post_tool_use(payload)
    if event == "pre-tool-use":
        return pre_tool_use(payload)
    raise ValueError(f"no hook {event!r} (there is: {', '.join(EVENTS)})")
