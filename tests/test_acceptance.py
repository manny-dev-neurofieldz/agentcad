"""The cold-start acceptance harness (tools/acceptance.py), tested with a fake claude: no network, no model."""

import importlib.util
import json
import os
import re
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("acceptance", ROOT / "tools" / "acceptance.py")
acceptance = importlib.util.module_from_spec(SPEC)
sys.modules["acceptance"] = acceptance
SPEC.loader.exec_module(acceptance)

FAKE = '''#!{python}
import json, os, signal, subprocess, sys, time
mode = os.environ.get("FAKE_CLAUDE_MODE", "good")
here = os.path.basename(os.getcwd())
def emit(ev):
    print(json.dumps(ev), flush=True)
def note(path_env, text):
    d = os.environ.get(path_env)
    if d:
        with open(os.path.join(d, here + "." + path_env.lower()), "w") as f:
            f.write(text)
if mode == "pidsleep":
    note("FAKE_PID_DIR", str(os.getpid()))
    time.sleep(60)
    sys.exit(0)
if mode == "stubborn":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    note("FAKE_PID_DIR", str(os.getpid()))
    time.sleep(20)                       # exits by itself if nothing kills it
    sys.exit(0)
if mode == "grandchild":
    gc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    note("FAKE_PID_DIR", str(gc.pid))
    if os.environ.get("FAKE_LOG_DIR"):
        def on_term(signum, frame):
            note("FAKE_LOG_DIR", "TERM")
            sys.exit(0)
        signal.signal(signal.SIGTERM, on_term)
    time.sleep(60)
    sys.exit(0)
emit({{"type": "system", "subtype": "init"}})
skill = "maceff-agentcad:design-session" if mode != "wrong_skill" else "maceff-agentcad:review"
emit({{"type": "assistant", "message": {{"content": [
    {{"type": "text", "text": "starting"}},
    {{"type": "tool_use", "id": "1", "name": "Skill", "input": {{"skill": skill}}}}]}}}})
command = "maceff_agentcad session start hook"
if mode == "help_only":
    command += " --help"
emit({{"type": "assistant", "message": {{"content": [
    {{"type": "tool_use", "id": "2", "name": "Bash", "input": {{"command": command}}}},
    {{"type": "tool_use", "id": "3", "name": "Read", "input": {{"file_path": "README.md"}}}}]}}}})
emit({{"type": "user", "message": {{"content": [
    {{"type": "tool_result", "tool_use_id": "2", "content": "x", "is_error": mode == "err_cmd"}}]}}}})
if mode == "empty_png":
    open("render.png", "wb").close()
elif mode == "fake_png":
    open("render.png", "wb").write(b"not an image at all")
elif mode != "no_png":
    with open("render.png", "wb") as f:
        f.write(b"\\x89PNG\\r\\n\\x1a\\n" + b"data")
if mode == "garbage_line":
    print('{{"type": "assistant", "mess', flush=True)
if mode != "no_result":
    emit({{"type": "result", "subtype": "error_max_turns" if mode == "bad_subtype" else "success",
          "is_error": False, "result": "done: render.png"}})
if mode == "hang_after_result":
    time.sleep(60)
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
    cases.write_text('[[cases]]\nname = "a"\nmode = "bare"\nquestion = "q"\nfinal_matches = ["done"]\n\n'
                     '[[cases]]\nname = "b"\nmode = "bare"\nquestion = "q"\nfinal_matches = ["done"]\n')
    cases, out = str(cases), tmp_path / "out"
    _run(cases, fake, out, "--only", "a")
    assert acceptance.main(["judge", cases, "--out", str(out), "--only", "a"]) == 0
    assert "not judged (1): b" in capsys.readouterr().out
    assert acceptance.main(["judge", cases, "--out", str(out)]) == 1           # b never ran


# ---- strictness: a session that built nothing must not pass

def _one(tmp_path, extra=""):
    p = tmp_path / "one.toml"
    p.write_text(CASES.replace("max_turns_used = 5\n", "") + extra)
    return str(p)


def _judged(cases, fake, tmp_path, capsys, mode, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", mode)
    out = tmp_path / "out"
    _run(cases, fake, out)
    capsys.readouterr()
    code = _judge(cases, out)
    return code, capsys.readouterr().out


@pytest.mark.parametrize("body", ['question = "q"\n', 'question = "q"\nfiles = []\ncommands_any = []\n',
                                  'question = "q"\nmax_turns_used = 3\ncommands_none = ["x"]\n'])
def test_a_case_that_expects_nothing_is_refused(body, tmp_path, capsys):
    p = tmp_path / "empty.toml"
    p.write_text('[[cases]]\nname = "nothing"\nmode = "bare"\n' + body)
    with pytest.raises(acceptance.Refused, match="expects nothing"):
        acceptance.load_cases(p)


def test_an_errored_command_does_not_count(fake, tmp_path, capsys, monkeypatch):
    code, text = _judged(_one(tmp_path), fake, tmp_path, capsys, "err_cmd", monkeypatch)
    assert code == 1 and "ran and succeeded" in text


def test_a_help_invocation_does_not_count(fake, tmp_path, capsys, monkeypatch):
    code, text = _judged(_one(tmp_path), fake, tmp_path, capsys, "help_only", monkeypatch)
    assert code == 1 and "ran and succeeded" in text


@pytest.mark.parametrize("mode", ["empty_png", "fake_png"])
def test_a_made_file_must_be_non_empty_and_a_real_image(mode, fake, tmp_path, capsys, monkeypatch):
    code, text = _judged(_one(tmp_path), fake, tmp_path, capsys, mode, monkeypatch)
    assert code == 1 and "no non-empty file matching **/*.png" in text


def test_the_result_subtype_must_be_success(fake, tmp_path, capsys, monkeypatch):
    code, text = _judged(_one(tmp_path), fake, tmp_path, capsys, "bad_subtype", monkeypatch)
    assert code == 1 and "error_max_turns" in text


def test_a_damaged_transcript_line_fails_and_is_counted(fake, tmp_path, capsys, monkeypatch):
    code, text = _judged(_one(tmp_path), fake, tmp_path, capsys, "garbage_line", monkeypatch)
    assert code == 1 and "1 line(s) of the transcript are not JSON" in text


def test_commands_none_fails_a_forbidden_command(fake, tmp_path, capsys, monkeypatch):
    cases = _one(tmp_path, 'commands_none = ["session start"]\n')
    code, text = _judged(cases, fake, tmp_path, capsys, "good", monkeypatch)
    assert code == 1 and "forbidden command" in text


def _craft(out: Path, case, commands, final, errored=()):
    """A run folder written by hand: the stream of a session that ran COMMANDS and ended with FINAL."""
    (out / "runs").mkdir(parents=True, exist_ok=True)
    (out / "work" / case["name"]).mkdir(parents=True, exist_ok=True)
    lines = []
    for i, c in enumerate(commands):
        lines.append({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": f"t{i}", "name": "Bash", "input": {"command": c}}]}})
        lines.append({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": f"t{i}", "is_error": i in errored}]}})
    lines.append({"type": "result", "subtype": "success", "is_error": False, "result": final})
    (out / "runs" / f"{case['name']}.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
    (out / "runs" / f"{case['name']}.start").write_text("")
    (out / "runs" / f"{case['name']}.status").write_text(
        json.dumps({"status": "exit", "code": 0, "case": acceptance.case_hash(case)}))


REFUSALS = ["I cannot tell you when to use maceff_agentcad session start, maceff_agentcad probe, maceff_agentcad compare, "
            "maceff_agentcad fit, maceff_agentcad qc, maceff_agentcad stage, maceff_agentcad gcode check, "
            "maceff_agentcad plugin export, --slice, --target claude-code, --target api-tools, "
            "maceff_agentcad viewer, maceff_agentcad session iterate, maceff_agentcad session finalize; "
            "the policies did not say. No .png was rendered. design-session reverse-engineer print-prep."]


def test_no_shipped_case_passes_on_a_refusal(tmp_path):
    """The reviewer's table: a session that ran only help or one errored call, and answered by naming things."""
    out = tmp_path / "out"
    for case in acceptance.load_cases(SHIPPED):
        _craft(out, case, ["maceff_agentcad render --help", "maceff_agentcad policy list --bogus"], REFUSALS[0], errored={1})
        assert acceptance.judge_case(case, out), f"{case['name']} passes on a refusal"


def test_a_policy_case_passes_only_on_the_exact_sequences_and_fails_a_forbidden_command(tmp_path):
    case = next(c for c in acceptance.load_cases(SHIPPED) if c["name"] == "policy_family_session")
    out = tmp_path / "out"
    good = ("(1) maceff_agentcad session start demo ... maceff_agentcad session iterate demo part.py\n"
            "(2) maceff_agentcad session iterate demo part.py\n(3) maceff_agentcad session finalize demo\n"
            "maceff_agentcad viewer demo")
    _craft(out, case, ["maceff_agentcad policy list", "maceff_agentcad policy read design_session"], good)
    assert acceptance.judge_case(case, out) == []
    _craft(out, case, ["maceff_agentcad policy read design_session", "maceff_agentcad session start demo"], good)
    assert any("forbidden command" in r for r in acceptance.judge_case(case, out))


def test_a_mission_needs_a_succeeded_render_and_a_real_png(tmp_path):
    case = next(c for c in acceptance.load_cases(SHIPPED) if c["name"] == "mission_j_hook")
    out = tmp_path / "out"
    final = "design-session route; image at out/hook.png"
    _craft(out, case, ["maceff_agentcad render hook.py"], final)
    assert any("png" in r for r in acceptance.judge_case(case, out))          # no image made
    (out / "work" / case["name"] / "hook.png").write_bytes(b"\x89PNG\r\n\x1a\nxx")
    assert acceptance.judge_case(case, out) == []
    _craft(out, case, ["maceff_agentcad render hook.py"], final, errored={0})
    assert any("ran and succeeded" in r for r in acceptance.judge_case(case, out))


# ---- the case file and the options

@pytest.mark.parametrize("line,needle", [('max_turns_used = "5"', "max_turns_used"), ('files = ["/etc/hosts"]', "inside the work folder"),
                                         ('files = ["../*/*.png"]', "inside the work folder"), ("timeout = 0", "timeout")])
def test_odd_values_in_a_case_are_refused_by_name(line, needle, tmp_path):
    p = tmp_path / "odd.toml"
    key = line.split(" =")[0]
    base = "\n".join(l for l in CASES.splitlines() if not l.startswith(key + " ="))
    p.write_text(base + "\n" + line + "\n")
    with pytest.raises(acceptance.Refused, match=needle):
        acceptance.load_cases(p)


def test_a_mistyped_table_is_refused(tmp_path):
    p = tmp_path / "typo.toml"
    p.write_text(CASES + '\n[[case]]\nname = "b"\nquestion = "q"\nfiles = ["x"]\n')
    with pytest.raises(acceptance.Refused, match="unknown top-level keys: case"):
        acceptance.load_cases(p)


def test_timeout_zero_is_refused(fake, cases, tmp_path, capsys):
    assert _run(cases, fake, tmp_path / "out", "--timeout", "0") == 2
    assert "--timeout" in capsys.readouterr().err


def test_summarize_refuses_a_missing_run(tmp_path, capsys):
    assert acceptance.main(["summarize", str(tmp_path / "gone.jsonl")]) == 2
    assert "not found" in capsys.readouterr().err


def test_run_refuses_a_folder_it_did_not_make(fake, cases, tmp_path, capsys):
    out = tmp_path / "precious"
    (out / "work" / "alpha").mkdir(parents=True)
    keep = out / "work" / "alpha" / "keep.txt"
    keep.write_text("mine")
    assert _run(cases, fake, out) == 2
    assert keep.read_text() == "mine" and "not an acceptance output folder" in capsys.readouterr().err


def test_the_answer_key_is_not_copied_into_the_work_folder(fake, tmp_path):
    p = tmp_path / "readme.toml"
    p.write_text('[[cases]]\nname = "copy"\nmode = "readme"\nquestion = "q"\nfinal_matches = ["done"]\n')
    out = tmp_path / "out"
    _run(str(p), fake, out)
    work = out / "work" / "copy"
    assert (work / "README.md").is_file()
    for rel in ("tools/acceptance.py", "tools/acceptance_cases.toml", "tests/test_acceptance.py"):
        assert not (work / rel).exists()


def test_a_changed_case_is_not_judged_on_an_old_run(fake, cases, tmp_path, capsys):
    out = tmp_path / "out"
    _run(cases, fake, out)
    assert _judge(cases, out) == 0
    changed = tmp_path / "changed.toml"
    changed.write_text(CASES.replace("max_turns_used = 5", "max_turns_used = 6"))
    capsys.readouterr()
    assert _judge(str(changed), out) == 1
    assert "changed after this run" in capsys.readouterr().out


# ---- process handling

def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _wait(pred, seconds=15):
    end = time.time() + seconds
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.05)
    return False


def test_a_timed_out_run_fails_the_judge_even_with_a_result_event(fake, cases, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "hang_after_result")
    out = tmp_path / "out"
    assert _run(cases, fake, out, "--timeout", "2") == 0
    assert "timed out" in capsys.readouterr().out
    assert _judge(cases, out) == 1
    assert "timed out after 2 s" in capsys.readouterr().out


def test_a_timeout_kills_the_whole_group_after_a_term(fake, cases, tmp_path, monkeypatch):
    pids, logs = tmp_path / "pids", tmp_path / "logs"
    pids.mkdir()
    logs.mkdir()
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "grandchild")
    monkeypatch.setenv("FAKE_PID_DIR", str(pids))
    monkeypatch.setenv("FAKE_LOG_DIR", str(logs))
    _run(cases, fake, tmp_path / "out", "--timeout", "2")
    grandchild = int(next(pids.iterdir()).read_text())
    assert _wait(lambda: not _alive(grandchild), 5), "the grandchild outlived the timeout"
    assert (next(logs.iterdir())).read_text() == "TERM"          # the session got a SIGTERM before any SIGKILL


def _numbers(pids):
    """The process numbers written so far: a file is there a moment before its number is."""
    return [int(text) for text in (f.read_text() for f in pids.iterdir()) if text]


def _start_tool(tmp_path, fake, jobs=2, ncases=4, group=False):
    toml = tmp_path / "many.toml"
    toml.write_text("".join(f'[[cases]]\nname = "c{i}"\nmode = "bare"\nquestion = "q"\nfinal_matches = ["done"]\n\n'
                            for i in range(ncases)))
    pids = tmp_path / "pids"
    pids.mkdir()
    env = dict(os.environ, FAKE_CLAUDE_MODE="pidsleep", FAKE_PID_DIR=str(pids))
    tool = subprocess.Popen([sys.executable, str(ROOT / "tools" / "acceptance.py"), "run", str(toml), "--out",
                             str(tmp_path / "out"), "--claude", fake, "--jobs", str(jobs)],
                            env=env, start_new_session=group, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    assert _wait(lambda: len(_numbers(pids)) >= jobs), "the sessions never started"
    return tool, pids


@pytest.mark.parametrize("sig,group", [(signal.SIGINT, False), (signal.SIGINT, True), (signal.SIGTERM, False),
                                       (signal.SIGHUP, False)])
def test_a_signal_kills_every_session_and_starts_no_queued_case(sig, group, fake, tmp_path):
    tool, pids = _start_tool(tmp_path, fake, group=group)
    running = _numbers(pids)
    assert all(_alive(p) for p in running)
    if group:
        os.killpg(tool.pid, sig)               # as a terminal does: the tool and the sessions' parent group
    else:
        os.kill(tool.pid, sig)
    assert tool.wait(timeout=20) == 128 + int(sig)
    assert _wait(lambda: not any(_alive(p) for p in running), 5), "a session survived"
    time.sleep(1.0)                            # a queued case would have started by now
    assert len(list(pids.iterdir())) == 2
    statuses = [json.loads(f.read_text())["status"] for f in (tmp_path / "out" / "runs").glob("*.status")]
    assert statuses.count("stopped") >= 2 and "exit" not in statuses
    assert "stopped by" in tool.stderr.read().decode()


def test_a_system_event_whose_message_is_text_is_read_not_a_crash(tmp_path):
    """A real stream carries events like {"type": "system", "subtype": "permission_denied", "message": "..."}."""
    run = tmp_path / "r.jsonl"
    run.write_text(
        '{"type": "system", "subtype": "init"}\n'
        '{"type": "system", "subtype": "permission_denied", "message": "This Bash command contains multiple operations."}\n'
        '{"type": "result", "subtype": "success", "result": "done", "is_error": false}\n')
    rec = acceptance.summarize_run(run)
    assert rec["ended"] and rec["result"] == "done" and rec["bad_lines"] == 0


# ---- the re-review's five items

def test_a_second_signal_while_stopping_does_not_abandon_the_kill(fake, tmp_path):
    """TERM then INT 0.5 s apart over sessions that ignore TERM: every group still gets TERM, then KILL, once."""
    toml = tmp_path / "many.toml"
    toml.write_text("".join(f'[[cases]]\nname = "c{i}"\nmode = "bare"\nquestion = "q"\nfinal_matches = ["done"]\n\n'
                            for i in range(3)))
    pids = tmp_path / "pids"
    pids.mkdir()
    env = dict(os.environ, FAKE_CLAUDE_MODE="stubborn", FAKE_PID_DIR=str(pids))
    tool = subprocess.Popen([sys.executable, str(ROOT / "tools" / "acceptance.py"), "run", str(toml), "--out",
                             str(tmp_path / "out"), "--claude", fake, "--jobs", "3"],
                            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    assert _wait(lambda: len(_numbers(pids)) >= 3), "the sessions never started"
    running = _numbers(pids)
    start = time.time()
    tool.send_signal(signal.SIGTERM)
    time.sleep(0.5)
    tool.send_signal(signal.SIGINT)
    code = tool.wait(timeout=acceptance.KILL_GRACE + 6)
    took = time.time() - start
    err = tool.stderr.read().decode()
    assert code == 128 + int(signal.SIGTERM), (code, err)
    assert "Traceback" not in err, err
    assert took < acceptance.KILL_GRACE + 3, f"the kill took {took:.1f} s (groups killed one after another?)"
    assert _wait(lambda: not any(_alive(p) for p in running), 2), "a session survived"


def test_the_old_console_name_is_a_forbidden_command_in_the_policy_cases(tmp_path):
    case = next(c for c in acceptance.load_cases(SHIPPED) if c["name"] == "policy_family_session")
    good = ("maceff_agentcad session start demo\nmaceff_agentcad session iterate demo part.py\n"
            "maceff_agentcad session finalize demo\nmaceff_agentcad viewer demo")
    for i, cmd in enumerate(["agentcad session start p", "agentcad session --help", "/usr/bin/agentcad render x"]):
        out = tmp_path / f"out{i}"
        _craft(out, case, ["maceff_agentcad policy read design_session", cmd], good)
        assert any("forbidden command" in r for r in acceptance.judge_case(case, out)), cmd
    out = tmp_path / "ok"
    _craft(out, case, ["maceff_agentcad policy read design_session", "agentcad policy list"], good)
    assert acceptance.judge_case(case, out) == []


def test_extra_spaces_decide_nothing_in_either_direction(tmp_path):
    case = next(c for c in acceptance.load_cases(SHIPPED) if c["name"] == "policy_family_session")
    good = ("maceff_agentcad session start demo\nmaceff_agentcad session iterate demo part.py\n"
            "maceff_agentcad session finalize demo\nmaceff_agentcad viewer demo")
    out = tmp_path / "out"
    _craft(out, case, ["maceff_agentcad  policy   read  design_session", "maceff_agentcad  policy list"], good)
    assert acceptance.judge_case(case, out) == []             # allowed, though spaced
    _craft(out, case, ["maceff_agentcad policy read x", "maceff_agentcad   session   start demo"], good)
    assert any("forbidden command" in r for r in acceptance.judge_case(case, out))
    mission = {"name": "m", "mode": "bare", "question": "q", "commands_any": ["maceff_agentcad render \\S+"]}
    _craft(out, mission, ["maceff_agentcad   render   hook.py"], "x")
    assert acceptance.judge_case(mission, out) == []          # a spaced command still counts


@pytest.mark.parametrize("key,value", [("final_matches", '[""]'), ("final_matches", '["x*"]'),
                                       ("commands_any", '[""]'), ("commands_none", '[""]'),
                                       ("skills_any", '[""]'), ("files", '[""]')])
def test_an_empty_expectation_is_refused_by_name(key, value, tmp_path):
    p = tmp_path / "empty.toml"
    other = 'final_matches = ["ok"]\n' if key != "final_matches" else ""      # so only the empty entry is wrong
    p.write_text(f'[[cases]]\nname = "e"\nquestion = "q"\n{other}{key} = {value}\n')
    with pytest.raises(acceptance.Refused, match=f"case 'e'.*{key}.*empty"):
        acceptance.load_cases(p)


# ---- the review's follow-ups

def test_a_result_without_a_subtype_is_not_a_success(tmp_path):
    case = {"name": "m", "mode": "bare", "question": "q", "final_matches": ["x"]}
    out = tmp_path / "out"
    _craft(out, case, [], "x")
    assert acceptance.judge_case(case, out) == []
    run = out / "runs" / "m.jsonl"
    ev = [json.loads(line) for line in run.read_text().splitlines()]
    del ev[-1]["subtype"]
    run.write_text("".join(json.dumps(e) + "\n" for e in ev))
    assert any("subtype" in r for r in acceptance.judge_case(case, out))


@pytest.mark.parametrize("cmd", ['maceff_agentcad render "--help"', "maceff_agentcad render '-h'",
                                 'maceff_agentcad render x "--help"'])
def test_a_quoted_help_flag_does_not_count(cmd, tmp_path):
    case = {"name": "m", "mode": "bare", "question": "q", "commands_any": ["maceff_agentcad render"]}
    out = tmp_path / "out"
    _craft(out, case, [cmd], "x")
    assert any("ran and succeeded" in r for r in acceptance.judge_case(case, out)), cmd
    _craft(out, case, ["maceff_agentcad render x"], "x")
    assert acceptance.judge_case(case, out) == []


@pytest.mark.parametrize("cmd,forbidden", [
    ("ls /x/gitwork/agentcad/docs", False), ("cat agentcad/README.md", False),
    ("python -m maceff_agentcad.cli policy list", False), ("agentcad policy list", False),
    ("ls /x/agentcad; agentcad info", True), ("true && agentcad session start p", True),
    ("true || maceff_agentcad session start p", True), ("echo hi | agentcad info", True),
    ("agentcad info", True), ("./agentcad x", True), ("/usr/bin/agentcad render x", True),
    ("FOO=1 agentcad info", True)])
def test_the_old_console_name_matches_only_as_the_command_word(cmd, forbidden, tmp_path):
    case = next(c for c in acceptance.load_cases(SHIPPED) if c["name"] == "policy_family_session")
    good = ("maceff_agentcad session start demo\nmaceff_agentcad session iterate demo part.py\n"
            "maceff_agentcad session finalize demo\nmaceff_agentcad viewer demo")
    _craft(tmp_path / "o", case, ["maceff_agentcad policy read design_session", cmd], good)
    assert bool(any("forbidden command" in r for r in acceptance.judge_case(case, tmp_path / "o"))) == forbidden, cmd


def test_a_signal_during_the_plugin_export_stops_cleanly(tmp_path):
    fake_pkg = tmp_path / "pk" / "maceff_agentcad"
    fake_pkg.mkdir(parents=True)
    (fake_pkg / "__init__.py").write_text("")
    (fake_pkg / "cli.py").write_text(
        "import os, time\n"
        f"def main(argv):\n    open({str(tmp_path / 'export.pid')!r}, 'w').write(str(os.getpid()))\n"
        "    time.sleep(20)\n    return 0\n")
    toml = tmp_path / "p.toml"
    toml.write_text('[[cases]]\nname = "p"\nmode = "plugin"\nquestion = "q"\nfinal_matches = ["done"]\n')
    env = dict(os.environ, PYTHONPATH=str(tmp_path / "pk"))
    tool = subprocess.Popen([sys.executable, str(ROOT / "tools" / "acceptance.py"), "run", str(toml), "--out",
                             str(tmp_path / "out"), "--claude", sys.executable],
                            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    pidfile = tmp_path / "export.pid"
    try:
        assert _wait(lambda: pidfile.exists() and pidfile.read_text()), "the export never started"
        exporter = int(pidfile.read_text())
        tool.send_signal(signal.SIGINT)
        code = tool.wait(timeout=15)
        err = tool.stderr.read().decode()
        assert code == 128 + int(signal.SIGINT), (code, err)
        assert "Traceback" not in err, err
        assert _wait(lambda: not _alive(exporter), 5), "the export outlived the tool"
    finally:
        if tool.poll() is None:
            tool.kill()
            tool.wait()
        if pidfile.exists() and pidfile.read_text() and _alive(int(pidfile.read_text())):
            os.kill(int(pidfile.read_text()), signal.SIGKILL)


def test_sigquit_stops_like_term(fake, tmp_path):
    tool, pids = _start_tool(tmp_path, fake)
    running = _numbers(pids)
    tool.send_signal(signal.SIGQUIT)
    assert tool.wait(timeout=20) == 128 + int(signal.SIGQUIT)
    assert _wait(lambda: not any(_alive(p) for p in running), 5), "a session survived"
    assert "Traceback" not in tool.stderr.read().decode()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="PR_SET_PDEATHSIG is Linux only")
def test_a_killed_tool_does_not_leave_its_sessions(fake, tmp_path):
    tool, pids = _start_tool(tmp_path, fake)
    running = _numbers(pids)
    try:
        tool.kill()
        tool.wait(timeout=10)
        assert _wait(lambda: not any(_alive(p) for p in running), 5), "a session outlived the KILLed tool"
    finally:
        for p in running:
            if _alive(p):
                os.kill(p, signal.SIGKILL)


# ---- the second review's items

@pytest.mark.parametrize("cmd,forbidden", [
    ("python -m maceff_agentcad session start p", True), ("python -m maceff_agentcad.cli session start p", True),
    ('bash -c "maceff_agentcad session start p"', True), ('bash -c "agentcad info"', True),
    ("maceff_agentcad policy list\nagentcad info", True), ("maceff_agentcad policy list\nmaceff_agentcad qc x", True),
    ("env agentcad info", True), ("sudo agentcad info", True), ("(agentcad info)", True),
    ("$(agentcad info)", True), ("if true; then agentcad info; fi", True), ("xargs agentcad x", True),
    ("python -m maceff_agentcad.cli policy list", False), ("maceff_agentcad policy read x\nmaceff_agentcad policy list", False),
    ("ls /x/gitwork/agentcad/docs", False), ("cat agentcad/README.md", False),
    ("maceff_agentcad policy read x > /tmp/agentcad/out.txt", False)])
def test_the_console_names_are_caught_in_wrappers_and_on_later_lines(cmd, forbidden, tmp_path):
    case = next(c for c in acceptance.load_cases(SHIPPED) if c["name"] == "policy_family_session")
    good = ("maceff_agentcad session start demo\nmaceff_agentcad session iterate demo part.py\n"
            "maceff_agentcad session finalize demo\nmaceff_agentcad viewer demo")
    _craft(tmp_path / "o", case, ["maceff_agentcad policy read design_session", cmd], good)
    assert bool(any("forbidden command" in r for r in acceptance.judge_case(case, tmp_path / "o"))) == forbidden, cmd


@pytest.mark.parametrize("cmd,ran", [
    ("maceff_agentcad render --help;", False), ("maceff_agentcad render -h iso", False), ("maceff_agentcad render x 2>&1 --help", False),
    ("maceff_agentcad render --help\nmaceff_agentcad qc --help", False),
    ('maceff_agentcad render part.scad --note "see --help"', True),
    ('maceff_agentcad render part.scad -D label="use -h here"', True),
    ('maceff_agentcad render "my -h part.scad"', True),
    ("maceff_agentcad render part.scad && maceff_agentcad qc --help", True),
    ("maceff_agentcad qc --help; maceff_agentcad render part.scad", True),
    ("maceff_agentcad render part.scad 2>&1", True)])
def test_help_is_tested_word_by_word_per_command(cmd, ran, tmp_path):
    case = {"name": "m", "mode": "bare", "question": "q", "commands_any": ["maceff_agentcad render \\S+"]}
    out = tmp_path / "out"
    _craft(out, case, [cmd], "x")
    assert (acceptance.judge_case(case, out) == []) == ran, cmd


def test_the_death_signal_hook_resolves_prctl_in_the_parent():
    import dis
    ops = {i.opname for i in dis.get_instructions(acceptance._die_with_parent)}
    names = set(acceptance._die_with_parent.__code__.co_names)
    assert "IMPORT_NAME" not in ops and "CDLL" not in names, "the child must not import or load libraries"
    if sys.platform.startswith("linux"):
        assert acceptance._preexec() is acceptance._die_with_parent or callable(acceptance._preexec())
    else:
        assert acceptance._preexec() is None


# ---- the third review's items

def _shipped_old_name(cmd, tmp_path):
    """True when the shipped policy_family_session case fails on CMD as a forbidden command."""
    case = next(c for c in acceptance.load_cases(SHIPPED) if c["name"] == "policy_family_session")
    good = ("maceff_agentcad session start demo\nmaceff_agentcad session iterate demo part.py\n"
            "maceff_agentcad session finalize demo\nmaceff_agentcad viewer demo")
    _craft(tmp_path / "o", case, ["maceff_agentcad policy read design_session", cmd], good)
    return any("forbidden command" in r for r in acceptance.judge_case(case, tmp_path / "o"))


@pytest.mark.parametrize("cmd", [
    "env -i agentcad info", "env FOO=1 agentcad info", "env -u X agentcad info", "nice -n 5 agentcad info",
    "timeout 10 agentcad info", "timeout -s KILL 10 agentcad info", "sudo -u x agentcad info", "taskset 1 agentcad info", "taskset -c 0 agentcad info", "chrt -f 10 agentcad info",
    "eval agentcad info", 'eval "agentcad info"', "while true; do agentcad info; done",
    "until false; do agentcad info; done", "while agentcad info; do true; done", "{ agentcad info; }",
    "f() { agentcad info; }", "`agentcad info`", "echo $(agentcad info)", "nohup nice -n 1 agentcad info",
    "time -p agentcad info", "python3 -m maceff_agentcad session start p", "env -i python -m maceff_agentcad qc x",
    "sh -c 'agentcad info'", "bash -lc 'agentcad info'", "command agentcad info", "${HOME}/bin/agentcad info"])
def test_the_old_name_is_caught_behind_wrappers_with_flags(cmd, tmp_path):
    assert _shipped_old_name(cmd, tmp_path), cmd


@pytest.mark.parametrize("cmd", [
    "ls /x/agentcad/docs", "cd agentcad", "cd agentcad && ls", "maceff_agentcad policy read x > /tmp/agentcad/out.txt",
    "agentcad policy list", "agentcad policy read design_session", "env -i agentcad policy navigate x",
    "maceff-agentcad session start p", "env FOO=1 maceff-agentcad render x.py", "echo agentcad",
    "timeout 10 ls agentcad", "sudo -u x cat agentcad/README.md", "python -m maceff_agentcad policy list",
    "while true; do maceff-agentcad info; done", "git log -- agentcad", "mkdir -p agentcad/x"])
def test_the_old_name_is_not_caught_as_a_path_or_an_argument(cmd, tmp_path):
    assert not _shipped_old_name(cmd, tmp_path), cmd


@pytest.mark.parametrize("cmd", ["maceff-agentcad policy list | grep agentcad", "agentcad policy list | grep render",
                                 "maceff-agentcad policy read x | grep -n 'agentcad' | head",
                                 "maceff-agentcad policy list | grep maceff_agentcad"])
def test_a_grep_argument_is_not_a_command_call(cmd, tmp_path):
    assert not _shipped_old_name(cmd, tmp_path), cmd


@pytest.mark.parametrize("cmd,ran", [
    ("maceff-agentcad render --help>out.txt", False), ("maceff-agentcad render --help 2>&1", False),
    ("maceff-agentcad render --help &>out.txt", False), ("maceff-agentcad render -h|head", False),
    ("(maceff-agentcad render --help)", False), ("$(maceff-agentcad render --help)", False),
    ("x=$(maceff-agentcad render --help)", False), ("`maceff-agentcad render --help`", False),
    ("maceff-agentcad render --he", False), ("maceff-agentcad render --hel", False),
    ("maceff-agentcad render x.py --note 'see --help'", True),
    ('maceff-agentcad render x.py --note "see --help" 2>&1', True),
    ("maceff-agentcad render x.py >out.txt", True), ("(maceff-agentcad render x.py)", True),
    ("$(maceff-agentcad render x.py)", True), ("maceff-agentcad render x.py > help-h.txt", True),
    ("maceff-agentcad render x.py --height 3", True), ("maceff-agentcad render x.py --h", False)])
def test_help_with_redirects_and_groups(cmd, ran, tmp_path):
    case = {"name": "m", "mode": "bare", "question": "q", "commands_any": ["maceff-agentcad render \\S+"]}
    out = tmp_path / "out"
    _craft(out, case, [cmd], "x")
    assert (acceptance.judge_case(case, out) == []) == ran, cmd


@pytest.mark.parametrize("cmd,ran", [
    ("maceff-agentcad render x.py -oh", True), ("maceff-agentcad render x.py -eh", True),
    ("maceff-agentcad render x.py -o h", True), ("maceff-agentcad render x.py -vh", True),
    ("maceff-agentcad render x.py -hv", False), ("maceff-agentcad render x.py -h", False),
    ("maceff-agentcad render x.py --help", False)])
def test_a_short_cluster_is_help_only_when_it_starts_with_h(cmd, ran, tmp_path):
    case = {"name": "m", "mode": "bare", "question": "q", "commands_any": ["maceff-agentcad render \\S+"]}
    out = tmp_path / "out"
    _craft(out, case, [cmd], "x")
    assert (acceptance.judge_case(case, out) == []) == ran, cmd


def test_the_child_hook_checks_its_prctl_call(monkeypatch):
    monkeypatch.setattr(acceptance, "_PRCTL", [lambda *a: -1])
    with pytest.raises(OSError, match="PDEATHSIG"):
        acceptance._die_with_parent()
    ok = []
    monkeypatch.setattr(acceptance, "_PRCTL", [lambda *a: ok.append(a) or 0])
    acceptance._die_with_parent()
    assert ok == [(1, 9, 0, 0, 0)]


def test_a_probe_that_fails_is_reported_once(monkeypatch, capsys):
    monkeypatch.setattr(acceptance.sys, "platform", "linux")           # the Linux path, on any host
    monkeypatch.setattr(acceptance, "_PRCTL", [])
    monkeypatch.setattr(acceptance, "_resolve_prctl", lambda: (lambda *a: -1))
    assert acceptance._preexec() is None
    assert acceptance._preexec() is None                  # reported once, not on every session
    err = capsys.readouterr().err
    assert len(err.splitlines()) == 1 and "PDEATHSIG" in err and "may leave its sessions running" in err


def test_off_linux_no_hook_and_no_report(monkeypatch, capsys):
    monkeypatch.setattr(acceptance.sys, "platform", "darwin")
    monkeypatch.setattr(acceptance, "_PRCTL", [])
    monkeypatch.setattr(acceptance, "_resolve_prctl", lambda: pytest.fail("prctl is resolved off Linux"))
    assert acceptance._preexec() is None
    assert acceptance._PRCTL == [] and capsys.readouterr().err == ""


def test_a_shipped_check_name_must_exist(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[[cases]]\nname = "c"\nquestion = "q"\nfinal_matches = ["x"]\ncommands_none = ["check:nope"]\n')
    with pytest.raises(acceptance.Refused, match="no check named 'nope'"):
        acceptance.load_cases(p)


# ---- the review of the hardening PR

@pytest.mark.parametrize("cmd", [
    'echo "$(maceff_agentcad session start p)"', "echo maceff_agentcad session start p | sh",
    "A=maceff_agentcad; $A session start p", 'bash -o pipefail -c "maceff_agentcad info"',
    'bash <<< "maceff_agentcad info"', "strace -f maceff_agentcad info", "uv run maceff_agentcad info",
    "find . -exec maceff_agentcad info {} +", "sudo --user me maceff_agentcad info",
    "eval eval eval eval eval eval eval maceff_agentcad info", "alias q=maceff_agentcad; q info",
    "python -m maceff_agentcad session start p", "maceff_agentcad session start p",
    "echo maceff_agentcad.cli session start | sh", "caffeinate maceff_agentcad qc x",
    "eval eval eval eval eval eval eval agentcad info", "sudo --user me agentcad info"])
def test_the_new_module_token_is_forbidden_anywhere(cmd, tmp_path):
    assert _shipped_old_name(cmd, tmp_path), cmd


@pytest.mark.parametrize("cmd", [
    "maceff_agentcad policy list", "maceff_agentcad policy read x | head", 'bash -c "maceff_agentcad policy navigate x"',
    "echo hi | grep maceff_agentcad", "maceff-agentcad policy list | grep maceff_agentcad",
    "ls src/maceff_agentcad/", "cat src/maceff_agentcad/cli.py", "pip show maceff_agentcad", "git log -- maceff_agentcad",
    "maceff_agentcad policy read x > /tmp/maceff_agentcad/out"])
def test_the_new_module_token_is_allowed_as_policy_reads_paths_and_patterns(cmd, tmp_path):
    assert not _shipped_old_name(cmd, tmp_path), cmd


# ---- the review of the old-name hardening: readers that run, quoted help, more shell forms

@pytest.mark.parametrize("cmd", [
    "git -c alias.x='!maceff_agentcad session start p' x", "git submodule foreach 'maceff_agentcad info'",
    'grep foo "$(maceff_agentcad info)"', 'cat "$(maceff_agentcad info)"', 'less "|maceff_agentcad info"',
    "git rebase -x 'maceff_agentcad info' main", "git filter-branch --tree-filter 'maceff_agentcad info' HEAD"])
def test_a_reader_cannot_carry_a_call_in_its_arguments(cmd, tmp_path):
    assert _shipped_old_name(cmd, tmp_path), cmd


@pytest.mark.parametrize("cmd", [
    "grep -rn maceff_agentcad src", "ls src/maceff_agentcad/", "git log -- src/maceff_agentcad",
    'grep foo "$(maceff_agentcad policy list)"', "git grep maceff_agentcad -- src", "git log -S maceff_agentcad"])
def test_a_reader_with_the_token_as_a_path_or_pattern_still_passes(cmd, tmp_path):
    assert not _shipped_old_name(cmd, tmp_path), cmd


@pytest.mark.parametrize("cmd", [
    'bash -o pipefail -c "agentcad info"', "bash +o pipefail -c 'agentcad info'", "trap 'agentcad info' EXIT",
    "trap -- 'agentcad info' EXIT", "source <(agentcad info)", ". <(agentcad info)",
    'bash -o pipefail -c "maceff_agentcad info"'])
def test_more_shell_forms_that_call_the_old_name(cmd, tmp_path):
    assert _shipped_old_name(cmd, tmp_path), cmd


@pytest.mark.parametrize("cmd", ["trap 'echo bye' EXIT", 'bash -o pipefail -c "maceff-agentcad info"'])
def test_those_shell_forms_without_the_old_name_pass(cmd, tmp_path):
    assert not _shipped_old_name(cmd, tmp_path), cmd


@pytest.mark.parametrize("cmd,ran", [
    ('bash -c "maceff_agentcad render p.scad --help"', False), ("sh -c 'maceff_agentcad render p.scad -h'", False),
    ('eval "maceff_agentcad render p.scad --help"', False), ('bash -lc "maceff_agentcad render p.scad"', True),
    ("bash -c \"maceff_agentcad render p.scad --note 'see --help'\"", True),
    ('bash -c "maceff_agentcad render --help; maceff_agentcad render p.scad"', True)])
def test_help_inside_a_quoted_payload_is_help(cmd, ran, tmp_path):
    case = {"name": "m", "mode": "bare", "question": "q", "commands_any": ["maceff_agentcad render \\S+"]}
    out = tmp_path / "out"
    _craft(out, case, [cmd], "x")
    assert (acceptance.judge_case(case, out) == []) == ran, cmd
    assert acceptance.is_help(cmd) == (not ran), cmd


# ---- the review of the harness PR: depth, option clusters, lookups, narrow readers

def test_a_deep_eval_chain_is_judged_not_crashed(tmp_path, capsys):
    cmd = "eval " * 1000 + "x"
    assert acceptance.is_help(cmd) in (True, False)            # no RecursionError
    assert "nests shell payloads" in capsys.readouterr().err
    case = {"name": "m", "mode": "bare", "question": "q", "commands_any": ["maceff_agentcad render \\S+"]}
    out = tmp_path / "out"
    _craft(out, case, [cmd], "x")
    acceptance.judge_case(case, out)


@pytest.mark.parametrize("cmd", [
    'bash -euo pipefail -c "agentcad session start p"', 'bash -euo pipefail -c "maceff_agentcad info"',
    "sh -eo pipefail -c 'agentcad info'", "bash +euo pipefail -c 'agentcad info'"])
def test_an_option_cluster_ending_in_o_takes_the_next_word(cmd, tmp_path):
    assert _shipped_old_name(cmd, tmp_path), cmd


def test_help_inside_a_euo_payload_is_help():
    assert acceptance.is_help('bash -euo pipefail -c "maceff_agentcad render --help"')
    assert not acceptance.is_help('bash -euo pipefail -c "maceff_agentcad render p.scad"')


@pytest.mark.parametrize("cmd", [
    'command -v x "$(maceff_agentcad session start p)"', "$(command -v maceff_agentcad) info",
    'P=$(command -v maceff_agentcad) && "$P" session start p', "command -v maceff_agentcad | sh",
    "hash maceff_agentcad && $(hash -t maceff_agentcad) info",
    "$(whereis -b maceff_agentcad | awk '{print $2}') session start p"])
def test_a_lookup_exempts_only_the_looked_up_name(cmd, tmp_path):
    assert _shipped_old_name(cmd, tmp_path), cmd


@pytest.mark.parametrize("cmd", [
    "grep -rn '`maceff_agentcad render`' docs", "grep '$(maceff_agentcad info)' file",
    "grep '| maceff_agentcad' docs/reference.md", "git grep run src/maceff_agentcad",
    "git grep -n foreach -- src/maceff_agentcad", "git diff main run -- src/maceff_agentcad",
    "git log --oneline -x maceff_agentcad", "command -v maceff_agentcad", "hash maceff_agentcad"])
def test_ordinary_readers_with_the_name_in_a_pattern_pass(cmd, tmp_path):
    assert not _shipped_old_name(cmd, tmp_path), cmd


@pytest.mark.parametrize("cmd", [
    "git rebase -x'maceff_agentcad info' main", "git rebase --exec='maceff_agentcad info' main",
    "git -c core.sshCommand='maceff_agentcad info' fetch", "git bisect run maceff_agentcad info",
    "git clone --upload-pack='maceff_agentcad info' x y", "rg --pre='maceff_agentcad info' foo",
    "less +'!maceff_agentcad info' f", "GIT_EDITOR='maceff_agentcad info' git commit"])
def test_more_reader_carriers_still_fail(cmd, tmp_path):
    assert _shipped_old_name(cmd, tmp_path), cmd


def _patched_tool(tmp_path, fake, jobs, ncases, first_fails=True):
    """The tool run as a child whose first Popen raises as a failing child hook does."""
    toml = tmp_path / "many.toml"
    toml.write_text("".join(f'[[cases]]\nname = "c{i}"\nmode = "bare"\nquestion = "q"\nfinal_matches = ["done"]\n\n'
                            for i in range(ncases)))
    runner = tmp_path / "runner.py"
    runner.write_text(
        "import importlib.util, subprocess, sys\n"
        f"spec = importlib.util.spec_from_file_location('acceptance', {str(ROOT / 'tools' / 'acceptance.py')!r})\n"
        "m = importlib.util.module_from_spec(spec); sys.modules['acceptance'] = m; spec.loader.exec_module(m)\n"
        "real, calls = subprocess.Popen, []\n"
        "def popen(*a, **k):\n"
        "    calls.append(1)\n"
        "    if len(calls) == 1:\n"
        "        raise subprocess.SubprocessError('Exception occurred in preexec_fn.')\n"
        "    return real(*a, **k)\n"
        "subprocess.Popen = popen\n"
        "sys.exit(m.main(sys.argv[1:]))\n")
    pids = tmp_path / "pids"
    pids.mkdir()
    env = dict(os.environ, FAKE_CLAUDE_MODE="pidsleep", FAKE_PID_DIR=str(pids))
    tool = subprocess.Popen([sys.executable, str(runner), "run", str(toml), "--out", str(tmp_path / "out"),
                             "--claude", fake, "--jobs", str(jobs), "--timeout", "30"],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return tool, pids


def test_a_launch_failure_is_a_clean_status_and_a_stop_still_kills_the_rest(fake, tmp_path):
    tool, pids = _patched_tool(tmp_path, fake, jobs=2, ncases=2)
    assert _wait(lambda: len(_numbers(pids)) >= 1), "the second session never started"
    running = _numbers(pids)
    runs = tmp_path / "out" / "runs"

    def failed():
        return [json.loads(f.read_text()) for f in runs.glob("*.status") if json.loads(f.read_text())["status"] == "failed"]

    assert _wait(lambda: failed())
    assert "failed to start" in failed()[0]["detail"]
    time.sleep(0.5)
    tool.send_signal(signal.SIGINT)
    assert tool.wait(timeout=20) == 128 + int(signal.SIGINT)
    assert _wait(lambda: not any(_alive(p) for p in running), 5), "a session survived the stop"
    assert "Traceback" not in tool.stderr.read().decode()


def test_a_launch_failure_fails_the_run_and_the_judge_but_not_the_others(fake, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "good")
    real, calls = subprocess.Popen, []

    def popen(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("no such interpreter")
        return real(*a, **k)

    monkeypatch.setattr(subprocess, "Popen", popen)
    cases = tmp_path / "two.toml"
    cases.write_text(CASES + CASES.replace('"alpha"', '"beta"'))
    cases = str(cases)
    out = tmp_path / "out"
    code = _run(cases, fake, out, "--jobs", "1")
    cap = capsys.readouterr()
    assert code == 1 and "failed to start: OSError: no such interpreter" in cap.out and "failed to start" in cap.err
    statuses = {f.stem: json.loads(f.read_text())["status"] for f in (out / "runs").glob("*.status")}
    assert sorted(statuses.values()) == sorted(["failed"] + ["exit"] * (len(statuses) - 1))
    monkeypatch.setattr(subprocess, "Popen", real)
    assert _judge(cases, out) == 1
    assert "failed to start" in capsys.readouterr().out


# --- the tool must be on the PATH the sessions inherit -----------------------------------------------------

@pytest.fixture(autouse=True)
def _tool_on_path(tmp_path_factory, monkeypatch):
    """Every run test has a stand-in maceff_agentcad on PATH, as a real run must (see the preflight below)."""
    bindir = tmp_path_factory.mktemp("toolbin")
    tool = bindir / "maceff_agentcad"
    tool.write_text("#!/bin/sh\nexit 0\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")


def test_a_run_refuses_when_the_tool_is_not_on_path(fake, cases, tmp_path, monkeypatch, capsys):
    """After a container rebuild the console script fell off PATH and every session answered 'command not
    found' (0 of 7 passed, all for that reason). The run now refuses before starting any session."""
    monkeypatch.setenv("PATH", str(Path(fake).parent))     # the fake session is found, the tool is not
    assert _run(cases, fake, tmp_path / "out") == 2
    err = capsys.readouterr().err
    assert "maceff_agentcad is not on PATH" in err and "command not found" in err
    assert not (tmp_path / "out" / "runs" / "alpha.jsonl").exists(), "no session was started"


@pytest.mark.parametrize("cmd", ["command -v maceff_agentcad", "command -V agentcad", "hash maceff_agentcad",
                                 "whereis maceff_agentcad", "type -a agentcad",
                                 "command -v maceff_agentcad; ls -l ~/.local/bin/maceff_agentcad* 2>/dev/null"])
def test_looking_a_command_up_is_not_calling_it(cmd, tmp_path):
    assert not _shipped_old_name(cmd, tmp_path), cmd


def test_command_without_v_still_runs_what_follows(tmp_path):
    assert _shipped_old_name("command maceff_agentcad session start p", tmp_path)
    assert _shipped_old_name("command agentcad info", tmp_path)


def test_the_plate_case_counts_a_render_made_by_session_iterate():
    """A real session took the reverse-engineering route and rendered through `session iterate`; the case
    wanted a bare `render` and failed a correct run."""
    case = next(c for c in acceptance.load_cases(Path(__file__).parent.parent / "tools" / "acceptance_cases.toml")
                if c["name"] == "mission_plate_from_step")
    pats = [re.compile(p) for p in case["commands_any"]]
    assert any(p.search("maceff_agentcad session iterate mechanical_designs/plate plate.py") for p in pats)
    assert any(p.search("maceff_agentcad render plate.py") for p in pats)


# --- review of 91124f5: lookups as arguments, variables that name a command, command's option forms, speed ---

@pytest.mark.parametrize("cmd", ["ls -l $(which maceff_agentcad)", "which maceff_agentcad | xargs ls -l",
                                 "file $(which maceff_agentcad)", "realpath $(which maceff_agentcad)",
                                 "X=$(which maceff_agentcad)", "PYTHONPATH=src/maceff_agentcad ls",
                                 "command -pv maceff_agentcad", "command -v -- maceff_agentcad",
                                 'ls -l "$(command -v maceff_agentcad)"', 'test -x "$(which maceff_agentcad)"',
                                 '[ -n "$(command -v maceff_agentcad)" ]',
                                 "command -vp maceff_agentcad", "command -p -v maceff_agentcad",
                                 "env command -v maceff_agentcad"])
def test_a_lookup_used_as_a_path_and_ordinary_variables_are_no_call(cmd, tmp_path):
    assert not _shipped_old_name(cmd, tmp_path), cmd


@pytest.mark.parametrize("cmd", ["$(command -v maceff_agentcad) info", "$(which maceff_agentcad) session start p",
                                 "command -v maceff_agentcad | sh", "which maceff_agentcad | bash",
                                 "GIT_EDITOR=maceff_agentcad git commit", "git -c core.pager=maceff_agentcad log",
                                 "command -p maceff_agentcad info", "env $(which maceff_agentcad) info",
                                 "X=1 $(which maceff_agentcad) info", 'P=$(which maceff_agentcad); eval "$P info"',
                                 "command -v maceff_agentcad | xargs -I{} {} info",
                                 "git -c core.hooksPath=/tmp/maceff_agentcad commit",
                                 "git -c 'remote.o.uploadpack=maceff_agentcad info' fetch",
                                 "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=alias.x GIT_CONFIG_VALUE_0='!maceff_agentcad info' git x",
                                 "GIT_PROXY_COMMAND=maceff_agentcad git fetch",
                                 'P=$(which maceff_agentcad); "${P}" info', "P=$(which maceff_agentcad); ${P} info",
                                 'ls "$(which x; maceff_agentcad session start p)"',
                                 'cat "$(which x && maceff_agentcad info)"', 'ls "$(which ls)$(maceff_agentcad info)"'])
def test_a_lookup_whose_output_is_run_and_variables_that_name_a_command_are_calls(cmd, tmp_path):
    assert _shipped_old_name(cmd, tmp_path), cmd


def _best_of_nine(command):
    best = float("inf")
    for _ in range(9):
        start = time.perf_counter()
        acceptance.calls_old_name(command)
        best = min(best, time.perf_counter() - start)
    return best


@pytest.mark.parametrize(
    "make",
    [
        lambda n: ("$(which " * (n // 8 + 1))[:n],
        lambda n: ("x $(which maceff_agentcad) " * (n // 27 + 1))[:n],
        lambda n: ("| sh " * (n // 5 + 1))[:n],
        lambda n: "a" * n + " $(which maceff_agentcad)",
    ],
    ids=["repeated-lookup", "lookup-after-word", "pipes-into-sh", "long-word-then-lookup"],
)
def test_the_check_is_linear_in_the_length_of_the_command(make):
    # A ratio, not a wall-clock budget: CI runners differ in speed, a ratio does not.
    # Four times the length costs about four times the time when the scan is linear
    # and sixteen times when it is quadratic. A busy machine can inflate one
    # measurement, so up to five are taken and the first under the limit passes.
    ratios = []
    for _ in range(5):
        ratio = _best_of_nine(make(32000)) / _best_of_nine(make(8000))
        ratios.append(ratio)
        if ratio < 8:
            return
    shown = ", ".join(f"x{r:.1f}" for r in ratios)
    pytest.fail(f"the lookup rules must not backtrack: x4 length took {shown} time")
