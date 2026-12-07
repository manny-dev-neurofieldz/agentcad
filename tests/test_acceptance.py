"""The cold-start acceptance harness (tools/acceptance.py), tested with a fake claude: no network, no model."""

import importlib.util
import json
import os
import re
import stat
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("acceptance", ROOT / "tools" / "acceptance.py")
acceptance = importlib.util.module_from_spec(SPEC)
sys.modules["acceptance"] = acceptance
SPEC.loader.exec_module(acceptance)

FAKE = '''#!{python}
import json, os, sys
mode = os.environ.get("FAKE_CLAUDE_MODE", "good")
def emit(ev):
    print(json.dumps(ev), flush=True)
emit({{"type": "system", "subtype": "init"}})
skill = "maceff-agentcad:design-session" if mode != "wrong_skill" else "maceff-agentcad:review"
emit({{"type": "assistant", "message": {{"content": [
    {{"type": "text", "text": "starting"}},
    {{"type": "tool_use", "id": "1", "name": "Skill", "input": {{"skill": skill}}}}]}}}})
emit({{"type": "assistant", "message": {{"content": [
    {{"type": "tool_use", "id": "2", "name": "Bash", "input": {{"command": "maceff_agentcad session start hook"}}}},
    {{"type": "tool_use", "id": "3", "name": "Read", "input": {{"file_path": "README.md"}}}}]}}}})
if mode != "no_png":
    with open("render.png", "wb") as f:
        f.write(b"\\x89PNG")
if mode != "no_result":
    emit({{"type": "result", "subtype": "success", "is_error": False, "result": "done: render.png"}})
'''

CASES = """
[[cases]]
name = "alpha"
mode = "bare"
question = "make a hook"
skills_any = ["design-session"]
commands_any = ['maceff_agentcad session start']
files = ["**/*.png"]
final_matches = ['render\\.png']
max_turns_used = 5
"""


@pytest.fixture
def fake(tmp_path, monkeypatch):
    path = tmp_path / "fakeclaude"
    path.write_text(FAKE.format(python=sys.executable))
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


@pytest.fixture
def cases(tmp_path):
    p = tmp_path / "cases.toml"
    p.write_text(CASES)
    return str(p)


def _run(cases, fake, out, *extra):
    return acceptance.main(["run", cases, "--out", str(out), "--claude", fake, *extra])


def _judge(cases, out):
    return acceptance.main(["judge", cases, "--out", str(out)])


def test_run_then_judge_passes(fake, cases, tmp_path, capsys):
    out = tmp_path / "out"
    assert _run(cases, fake, out) == 0
    assert (out / "runs" / "alpha.jsonl").is_file()
    assert (out / "work" / "alpha" / "render.png").is_file()
    assert _judge(cases, out) == 0
    assert "PASS alpha" in capsys.readouterr().out


def test_judge_names_the_missing_skill(fake, cases, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "wrong_skill")
    out = tmp_path / "out"
    _run(cases, fake, out)
    assert _judge(cases, out) == 1
    text = capsys.readouterr().out
    assert "FAIL alpha" in text and "design-session" in text


def test_judge_fails_a_missing_render(fake, cases, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "no_png")
    out = tmp_path / "out"
    _run(cases, fake, out)
    assert _judge(cases, out) == 1
    assert "**/*.png" in capsys.readouterr().out


def test_judge_fails_a_run_without_a_result(fake, cases, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "no_result")
    out = tmp_path / "out"
    _run(cases, fake, out)
    assert _judge(cases, out) == 1
    assert "without a result event" in capsys.readouterr().out


def test_judge_fails_a_missing_run(cases, tmp_path, capsys):
    assert _judge(cases, tmp_path / "nothing") == 1
    assert "no run found" in capsys.readouterr().out


def test_judge_applies_the_turn_budget_and_final_text(fake, tmp_path, capsys):
    p = tmp_path / "c.toml"
    p.write_text(CASES.replace("max_turns_used = 5", "max_turns_used = 1").replace("render\\.png", "nope"))
    out = tmp_path / "out"
    _run(str(p), fake, out)
    assert _judge(str(p), out) == 1
    text = capsys.readouterr().out
    assert "more than 1" in text and "did not match" in text


def test_summarize_reads_the_stream(fake, cases, tmp_path, capsys):
    out = tmp_path / "out"
    _run(cases, fake, out)
    capsys.readouterr()
    run = str(out / "runs" / "alpha.jsonl")
    assert acceptance.main(["summarize", run, "--json"]) == 0
    rec = json.loads(capsys.readouterr().out)[0]
    assert rec["skills"] == ["maceff-agentcad:design-session"]
    assert rec["commands"] == ["maceff_agentcad session start hook"]
    assert rec["files_read"] == ["README.md"]
    assert rec["turns"] == 2 and rec["result"] == "done: render.png"
    assert acceptance.main(["summarize", run]) == 0
    assert "design-session" in capsys.readouterr().out


def test_only_selects_cases(fake, tmp_path):
    p = tmp_path / "c.toml"
    p.write_text(CASES + CASES.replace("alpha", "beta"))
    out = tmp_path / "out"
    assert _run(str(p), fake, out, "--only", "beta") == 0
    assert (out / "runs" / "beta.jsonl").is_file() and not (out / "runs" / "alpha.jsonl").exists()


def test_plugin_mode_exports_once_and_passes_plugin_dir(tmp_path):
    argv_log = tmp_path / "argv.txt"
    script = tmp_path / "fc"
    script.write_text(f"#!{sys.executable}\nimport sys\nopen({str(argv_log)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
                      "print('{\"type\": \"result\", \"result\": \"ok\"}')\n")
    script.chmod(0o755)
    p = tmp_path / "c.toml"
    p.write_text(CASES.replace("bare", "plugin") + CASES.replace("alpha", "beta").replace("bare", "plugin"))
    out = tmp_path / "out"
    assert acceptance.main(["run", str(p), "--out", str(out), "--claude", str(script)]) == 0
    assert (out / "plugin" / ".claude-plugin").exists()
    lines = argv_log.read_text().splitlines()
    assert len(lines) == 2 and all(f"--plugin-dir {out / 'plugin'}" in x for x in lines)
    assert all("--setting-sources project,local" in x and "--output-format stream-json" in x for x in lines)
    assert (out / "work" / "alpha" / "README.md").is_file()          # the repository copy


def test_timeout_is_reported(tmp_path, capsys):
    script = tmp_path / "slow"
    script.write_text(f"#!{sys.executable}\nimport time\ntime.sleep(30)\n")
    script.chmod(0o755)
    p = tmp_path / "c.toml"
    p.write_text(CASES)
    out = tmp_path / "out"
    assert acceptance.main(["run", str(p), "--out", str(out), "--claude", str(script), "--timeout", "1"]) == 0
    assert "timed out" in capsys.readouterr().out


@pytest.mark.parametrize("what", ["missing_cases", "bad_mode", "no_claude", "unknown_only", "bad_key", "no_question"])
def test_refusals_by_name(what, fake, cases, tmp_path, capsys):
    out = tmp_path / "out"
    claude, case_file, extra = fake, cases, []
    if what == "missing_cases":
        case_file = str(tmp_path / "absent.toml")
    elif what == "bad_mode":
        p = tmp_path / "bad.toml"
        p.write_text(CASES.replace('"bare"', '"hologram"'))
        case_file = str(p)
    elif what == "no_claude":
        claude = str(tmp_path / "no-such-claude")
    elif what == "unknown_only":
        extra = ["--only", "zeta"]
    elif what == "bad_key":
        p = tmp_path / "bad.toml"
        p.write_text(CASES + 'skils_any = ["x"]\n')
        case_file = str(p)
    elif what == "no_question":
        p = tmp_path / "bad.toml"
        p.write_text(CASES.replace('question = "make a hook"\n', ""))
        case_file = str(p)
    assert _run(case_file, claude, out, *extra) == 2
    err = capsys.readouterr().err
    assert err.startswith("Error:")
    needle = {"missing_cases": "absent.toml", "bad_mode": "hologram", "no_claude": "no-such-claude",
              "unknown_only": "zeta", "bad_key": "skils_any", "no_question": "question"}[what]
    assert needle in err
    assert not (out / "work").exists()


def test_judge_refuses_a_missing_cases_file(tmp_path, capsys):
    assert acceptance.main(["judge", str(tmp_path / "absent.toml"), "--out", str(tmp_path)]) == 2
    assert "absent.toml" in capsys.readouterr().err


# ---- the shipped cases file

SHIPPED = ROOT / "tools" / "acceptance_cases.toml"


def test_the_shipped_cases_load_and_have_expectations():
    cases = acceptance.load_cases(SHIPPED)
    by_mode = {}
    for c in cases:
        by_mode.setdefault(c["mode"], []).append(c["name"])
        assert any(k in c for k in ("skills_any", "commands_any", "files", "final_matches")), c["name"]
        assert c["question"].isascii()
    assert len(by_mode["readme"]) == 3 and len(by_mode["bare"]) == 4
    for c in cases:
        if c["mode"] == "readme":
            assert "Say which of the skills fits this goal and follow its route." in c["question"]
            assert c["question"].rstrip().endswith("Finish with the path of the rendered image.")


def test_the_shipped_file_is_ascii():
    SHIPPED.read_text(encoding="utf-8").encode("ascii")
    (ROOT / "tools" / "acceptance.py").read_text(encoding="utf-8").encode("ascii")


def _tree():
    from maceff_agentcad import cli
    return cli.build_parser()


def _command_exists(words, more_follows=False):
    """Walk the parser along WORDS. A group must be followed by one of its commands, unless the pattern goes
    on with regex syntax (``policy (list|read)``), which names the command in a way a word walk cannot."""
    import argparse
    parser = _tree()
    for w in words:
        subs = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
        if not subs or w not in subs[0].choices:
            return not subs                      # a leaf followed by arguments is fine
        parser = subs[0].choices[w]
    is_group = any(isinstance(a, argparse._SubParsersAction) for a in parser._actions)
    return more_follows or not is_group


def test_every_command_the_expectations_name_exists():
    pattern = re.compile(r"maceff_agentcad((?: [a-z][a-z-]*)+)")
    found = 0
    for c in acceptance.load_cases(SHIPPED):
        for rx in c.get("commands_any", []) + c.get("final_matches", []):
            for m in pattern.finditer(rx):
                words = m.group(1).split()
                found += 1
                more = rx[m.end():m.end() + 1] in (" ", "(")
                assert _command_exists(words, more), f"{c['name']}: no such command: maceff_agentcad {' '.join(words)}"
    assert found >= 15


def test_the_command_walker_itself_refuses_a_made_up_command():
    assert _command_exists(["session", "start"]) and _command_exists(["qc"])
    assert not _command_exists(["session", "begin"]) and not _command_exists(["session"])
    assert _command_exists(["session"], more_follows=True)
    assert not _command_exists(["nothing"])


def test_a_render_must_be_made_by_the_run_not_found_in_the_copied_repository(fake, tmp_path, capsys, monkeypatch):
    """readme mode copies the repository, which already holds rendered images: those are not the run's work."""
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "no_png")
    cases = tmp_path / "readme.toml"
    cases.write_text('[[cases]]\nname = "copy"\nmode = "readme"\nquestion = "q"\nfiles = ["**/*.png"]\n')
    cases = str(cases)
    out = tmp_path / "out"
    _run(cases, fake, out)
    assert any((out / "work" / "copy").glob("**/*.png"))           # the copy holds images the run did not make
    assert _judge(cases, out) == 1
    assert "**/*.png" in capsys.readouterr().out


def test_judge_only_judges_the_cases_named(fake, tmp_path, capsys):
    cases = tmp_path / "two.toml"
    cases.write_text('[[cases]]\nname = "a"\nmode = "bare"\nquestion = "q"\n\n'
                     '[[cases]]\nname = "b"\nmode = "bare"\nquestion = "q"\n')
    cases, out = str(cases), tmp_path / "out"
    _run(cases, fake, out, "--only", "a")
    assert acceptance.main(["judge", cases, "--out", str(out), "--only", "a"]) == 0
    assert acceptance.main(["judge", cases, "--out", str(out)]) == 1           # b never ran
