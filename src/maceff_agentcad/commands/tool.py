"""``maceff_agentcad tool run NAME --input JSON``: one call of the api-tools export, run as the command line it stands for.

A harness on a model API receives a tool call (a name and its JSON input) and has to turn it into a command line,
run it and return what it printed. This does those three steps the way the export's README describes, so the
loop a harness writes is one call: the JSON it prints carries the command line, the exit status, stdout and stderr.
"""
import json
import os
import subprocess
import sys

from maceff_agentcad.params import BadValue


def _tools():
    from maceff_agentcad import bundle
    from maceff_agentcad.cli import build_parser

    return {t.name: t for t in bundle.tools_of(build_parser())}


def cmd_tool_run(args):
    from maceff_agentcad import bundle

    if args.timeout <= 0:
        raise BadValue(f"--timeout {args.timeout:g}: a time above 0 seconds")
    tools = _tools()
    tool = tools.get(args.name)
    if tool is None:
        import difflib
        near = difflib.get_close_matches(args.name, list(tools), n=3)
        print(f"Error: {args.name}: no such tool" + (f" (nearest: {', '.join(near)})" if near else
                                                       "; `maceff_agentcad plugin export --target api-tools` lists them"),
              file=sys.stderr)
        return 2
    raw = sys.stdin.read() if args.input == "-" else args.input
    try:
        values = json.loads(raw or "{}")
    except ValueError as e:
        print(f"Error: --input: not JSON ({e})", file=sys.stderr)
        return 2
    if not isinstance(values, dict):
        print("Error: --input: a tool's input is a JSON object, its arguments by name", file=sys.stderr)
        return 2
    try:
        argv = bundle.argv_for(tool, values)
    except bundle.BundleError as e:
        print(f"Error: --input: {e}", file=sys.stderr)
        return 2
    try:
        done = subprocess.run([sys.executable, "-c", "import sys; from maceff_agentcad.cli import main; sys.exit(main())",
                               *argv], capture_output=True, encoding="utf-8", errors="replace", timeout=args.timeout,
                              env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        result = {"exit": done.returncode, "stdout": done.stdout, "stderr": done.stderr}
    except subprocess.TimeoutExpired as e:
        result = {"exit": None, "stdout": _text(e.stdout), "stderr": _text(e.stderr),
                  "timed_out": f"stopped after {args.timeout:g} s"}
    print(json.dumps({"tool": tool.name, "command": ["maceff_agentcad", *argv], **result}, indent=2))
    return 0


def _text(output) -> str:
    """What a stopped command had printed: Python hands it over as bytes, whatever encoding was asked for."""
    return output.decode("utf-8", "replace") if isinstance(output, bytes) else output or ""


def register(subparsers, groups):
    p = subparsers.add_parser("tool", help="Run a call of the api-tools export as the command line it stands for")
    sub = p.add_subparsers(dest="tool_cmd", required=True)
    groups["tool"] = sub
    pr = sub.add_parser("run", help="Run one tool call (a name and its JSON input) and print the command line, exit "
                                    "status, stdout and stderr as JSON")
    pr.add_argument("name", help="The tool's name, as the api-tools export names it (maceff_agentcad_probe_rays)")
    pr.add_argument("--input", default="{}", help="The call's input: a JSON object of arguments by name, or - to read "
                                                  "it from stdin (default: {})")
    pr.add_argument("--timeout", type=float, default=600.0, help="Stop the call after this many seconds (default 600)")
    pr.set_defaults(func=cmd_tool_run)
