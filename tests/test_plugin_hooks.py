"""The plugin's hooks: what each answers to a harness's payload (context, a refusal, or nothing), through the
function, through ``maceff_agentcad plugin hook`` and through the exported runner script."""
import io
import json
import os
import subprocess

import pytest

import maceff_agentcad
from maceff_agentcad import plugin, plugin_hooks
from tests.gcode_fixtures import run_cli


def _session(folder, warnings=(), findings=(), images=None, number=3):
    """A project folder holding the session record an iterate leaves."""
    work = folder / "_work"
    work.mkdir(parents=True)
    record = {"iterations": [{"number": 1, "report": {"warnings": ["an old warning"]}, "image_paths": {}},
                             {"number": number, "report": {"warnings": list(warnings)},
                              "judgments": {"findings": list(findings)},
                              "image_paths": images or {}}]}
    (work / "session.json").write_text(json.dumps(record))
    return folder


def _bash(command, cwd):
    return {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


def _edit(tool, path, cwd=None, key="file_path"):
    return {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": {key: str(path)}, "cwd": str(cwd or "/")}


def test_session_start_is_silent_at_the_plugins_version_and_names_both_versions_otherwise():
    assert plugin_hooks.run("session-start", {}, maceff_agentcad.__version__) is None
    assert plugin_hooks.run("session-start", {}, None) is None
    out = plugin_hooks.run("session-start", {}, "9.9.9")["hookSpecificOutput"]
    assert out["hookEventName"] == "SessionStart"
    assert "9.9.9" in out["additionalContext"] and maceff_agentcad.__version__ in out["additionalContext"]
    assert out["additionalContext"].endswith(plugin_hooks.WHY)
    assert "maceff_agentcad policy navigate maceff-agentcad-plugin" in plugin_hooks.WHY and not any(c.isdigit() for c in plugin_hooks.WHY)


def test_after_an_iterate_the_session_is_told_the_last_iterations_warnings_findings_and_renders(tmp_path):
    _session(tmp_path / "bracket", warnings=["2 solids: the part is in two pieces"],
             findings=[{"rule": "solid_count", "severity": "warning", "message": "2 solids: the part is in two pieces"},
                       {"rule": "min_wall", "severity": "error", "sentence": "wall 0.3 mm is under 0.8 mm."},
                       {"rule": "build_volume", "severity": "ok", "sentence": "fits the bed."}],
             images={"iso": "/x/v3_iso.png", "top": "/x/v3_top.png"})
    out = plugin_hooks.run("post-tool-use", _bash("maceff_agentcad session iterate bracket part.py -D w=3", tmp_path))
    text = out["hookSpecificOutput"]["additionalContext"]
    assert out["hookSpecificOutput"]["hookEventName"] == "PostToolUse"
    assert "iteration 3 of bracket" in text and "an old warning" not in text
    assert "tray: 2 solids: the part is in two pieces" in text and text.count("2 solids") == 1, "a tray warning once"
    assert "min_wall: wall 0.3 mm is under 0.8 mm." in text and "fits the bed" not in text
    assert "2 warning(s) and finding(s)" in text
    assert "/x/v3_iso.png, /x/v3_top.png" in text and "before the next iterate" in text


@pytest.mark.parametrize("command", [
    "maceff_agentcad session iterate -D w=3 bracket part.py",
    "maceff_agentcad session iterate --define w=-3 bracket part.py; echo done",
    "maceff_agentcad session iterate \\\n  bracket part.py",
    "(maceff_agentcad session iterate bracket part.py) 2>&1 | tail -5",
    "cd designs\nmaceff_agentcad session iterate bracket part.py",
])
def test_an_iterate_is_recognized_however_the_line_is_written(tmp_path, command):
    """Options before the project, a line continued with a backslash, a subshell: the session heard nothing."""
    _session(tmp_path / ("designs" if "cd designs" in command else ".") / "bracket", warnings=["2 solids"])
    out = plugin_hooks.run("post-tool-use", _bash(command, tmp_path))
    assert out and "tray: 2 solids" in out["hookSpecificOutput"]["additionalContext"]


def test_a_cd_to_the_home_of_no_user_is_no_error(tmp_path):
    """The hook sees every shell line; this one ended it with a traceback."""
    _session(tmp_path / "bracket", warnings=["2 solids"])
    line = "cd ~nosuchuser_here && ls"
    assert not plugin_hooks.run("post-tool-use", _bash(line, tmp_path))
    out = plugin_hooks.run("post-tool-use", _bash(line + "; maceff_agentcad session iterate bracket p.py", tmp_path))
    assert "tray: 2 solids" in out["hookSpecificOutput"]["additionalContext"]


def test_a_long_list_is_cut_with_the_count_left_and_a_clean_iteration_says_so(tmp_path):
    _session(tmp_path / "many", warnings=[f"warning {i}" for i in range(11)])
    text = plugin_hooks.run("post-tool-use", _bash("cd x && maceff_agentcad session iterate many p.py", tmp_path))[
        "hookSpecificOutput"]["additionalContext"]
    assert "warning 7" in text and "warning 8" not in text and "and 3 more: maceff_agentcad session status many" in text
    _session(tmp_path / "clean")
    text = plugin_hooks.run("post-tool-use", _bash("/opt/bin/maceff_agentcad session iterate clean p.py", tmp_path))[
        "hookSpecificOutput"]["additionalContext"]
    assert "No tray warnings or findings." in text


@pytest.mark.parametrize("payload", [
    {"tool_name": "Bash", "tool_input": {"command": "maceff_agentcad session status bracket"}},
    {"tool_name": "Bash", "tool_input": {"command": "maceff_agentcad session iterate nowhere p.py"}},
    {"tool_name": "Bash", "tool_input": {"command": "maceff_agentcad session iterate 'unclosed"}},
    {"tool_name": "Read", "tool_input": {"command": "maceff_agentcad session iterate bracket p.py"}},
    {"tool_name": "Bash"},
])
def test_other_calls_and_projects_without_a_record_get_no_context(tmp_path, payload):
    _session(tmp_path / "bracket", warnings=["w"])
    assert plugin_hooks.run("post-tool-use", dict(payload, cwd=str(tmp_path))) is None


def test_an_iterate_that_records_nothing_new_is_said_to_have_failed_not_reported_again(tmp_path):
    """The record's last iteration is told once; the same command again, with no new iteration in the record (the
    build failed, or the source was refused), says the call recorded nothing, never the old iteration as new."""
    _session(tmp_path / "bracket", warnings=["2 solids"], images={"iso": "/x/v3_iso.png"})
    command = _bash("maceff_agentcad session iterate bracket part.py", tmp_path)
    first = plugin_hooks.run("post-tool-use", command)["hookSpecificOutput"]["additionalContext"]
    assert "recorded iteration 3 of bracket" in first
    again = plugin_hooks.run("post-tool-use", command)["hookSpecificOutput"]["additionalContext"]
    assert "recorded no new iteration of bracket (the latest is still iteration 3)" in again
    assert "tray:" not in again and "v3_iso.png" not in again
    record = tmp_path / "bracket" / "_work" / "session.json"
    state = json.loads(record.read_text())
    state["iterations"].append({"number": 4, "report": {"warnings": []}, "image_paths": {}})
    record.write_text(json.dumps(state))
    assert "recorded iteration 4 of bracket" in plugin_hooks.run("post-tool-use", command)[
        "hookSpecificOutput"]["additionalContext"]


def test_a_session_started_again_reports_its_first_iteration_as_new(tmp_path):
    """After a restart the record numbers from 1 again; its v1 was recorded later than the v1 the hook told of,
    so it is new, however the old record went (archived, or discarded with --no-archive)."""
    folder = tmp_path / "bracket"
    record = folder / "_work" / "session.json"
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps({"iterations": [{"number": 1, "timestamp": "2026-01-01T10:00:00", "report": {}}]}))
    command = _bash("maceff_agentcad session iterate bracket part.py", tmp_path)
    assert "recorded iteration 1 of bracket" in plugin_hooks.run("post-tool-use", command)[
        "hookSpecificOutput"]["additionalContext"]
    record.write_text(json.dumps({"iterations": [{"number": 1, "timestamp": "2026-01-01T10:05:00", "report": {}}]}))
    again = plugin_hooks.run("post-tool-use", command)["hookSpecificOutput"]["additionalContext"]
    assert "recorded iteration 1 of bracket" in again and "no new iteration" not in again


@pytest.mark.parametrize("response", [{"interrupted": True, "stdout": "", "stderr": ""}])
def test_a_call_the_harness_reports_as_cut_short_is_said_to_have_failed_even_the_first_time(tmp_path, response):
    _session(tmp_path / "bracket", warnings=["2 solids"])
    payload = dict(_bash("maceff_agentcad session iterate bracket part.py", tmp_path), tool_response=response)
    text = plugin_hooks.run("post-tool-use", payload)["hookSpecificOutput"]["additionalContext"]
    assert "recorded no new iteration of bracket" in text and "tray:" not in text
    ok = dict(payload, tool_response={"interrupted": False, "stdout": "iteration 3", "stderr": ""})
    assert "recorded iteration 3" in plugin_hooks.run("post-tool-use", ok)["hookSpecificOutput"]["additionalContext"]


def _library(root, table):
    root.mkdir(parents=True, exist_ok=True)
    (root / "maceff-agentcad.toml").write_text(table)
    (root / "parts" / "arm" / "source").mkdir(parents=True)
    return root


def test_an_edit_of_a_guarded_file_is_denied_with_the_librarys_practice(tmp_path):
    lib = _library(tmp_path / "lib", '[library]\nguarded = ["parts/*/source/*", "CATALOG.md"]\n'
                                      'practice = "Copy the part to a new revision folder and edit the copy."\n')
    for tool, key in (("Edit", "file_path"), ("Write", "file_path"), ("MultiEdit", "file_path"),
                      ("NotebookEdit", "notebook_path")):
        out = plugin_hooks.run("pre-tool-use", _edit(tool, lib / "parts/arm/source/arm.py", key=key))
        got = out["hookSpecificOutput"]
        assert got["hookEventName"] == "PreToolUse" and got["permissionDecision"] == "deny", tool
        assert "parts/arm/source/arm.py is guarded" in got["permissionDecisionReason"]
        assert "Copy the part to a new revision folder" in got["permissionDecisionReason"]
        assert got["permissionDecisionReason"].endswith(plugin_hooks.WHY), "a refusal says where its reasoning lives"
    relative = plugin_hooks.run("pre-tool-use", _edit("Write", "CATALOG.md", cwd=lib))
    assert relative["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_edits_outside_the_guarded_patterns_and_other_tools_pass_untouched(tmp_path):
    lib = _library(tmp_path / "lib", '[library]\nguarded = "parts/*/source/*"\n')
    assert plugin_hooks.run("pre-tool-use", _edit("Edit", lib / "parts/arm/notes.md")) is None
    assert plugin_hooks.run("pre-tool-use", _edit("Edit", tmp_path / "elsewhere.py")) is None
    assert plugin_hooks.run("pre-tool-use", _edit("Bash", lib / "parts/arm/source/arm.py")) is None
    assert plugin_hooks.run("pre-tool-use", {"tool_name": "Edit", "tool_input": {}}) is None
    reason = plugin_hooks.run("pre-tool-use", _edit("Edit", lib / "parts/arm/source/arm.py"))[
        "hookSpecificOutput"]["permissionDecisionReason"]
    assert "the library's own notes" in reason, "without a practice the reason still says what to do"
    plain = _library(tmp_path / "plain", '[project]\nname = "x"\n')
    assert plugin_hooks.run("pre-tool-use", _edit("Edit", plain / "parts/arm/source/arm.py")) is None


def test_on_a_volume_that_ignores_case_a_path_in_another_case_is_still_guarded(tmp_path, monkeypatch):
    lib = _library(tmp_path / "lib", '[library]\nguarded = ["parts/*/source/*"]\n')
    other_case = lib / "Parts" / "arm" / "SOURCE" / "arm.py"
    assert plugin_hooks.case_insensitive(lib) in (True, False)
    monkeypatch.setattr(plugin_hooks, "case_insensitive", lambda folder: False)
    assert plugin_hooks.run("pre-tool-use", _edit("Edit", other_case)) is None, "a case-sensitive volume: another file"
    monkeypatch.setattr(plugin_hooks, "case_insensitive", lambda folder: True)
    out = plugin_hooks.run("pre-tool-use", _edit("Edit", other_case))
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert plugin_hooks.run("pre-tool-use", _edit("Edit", lib / "parts/arm/notes.md")) is None


def test_the_volume_case_rule_is_read_from_the_library_folder_itself(tmp_path):
    folder = tmp_path / "lib"
    folder.mkdir()
    (folder / "maceff-agentcad.toml").write_text("[library]\n")
    expected = (folder / "MACEFF-AGENTCAD.TOML").exists()          # what this volume does with the other spelling
    assert plugin_hooks.case_insensitive(folder) is expected
    if not expected:                                        # a volume that keeps case can hold both spellings
        (folder / "MACEFF-AGENTCAD.TOML").write_text("")
        assert plugin_hooks.case_insensitive(folder) is False, "two files, one per spelling: a volume that keeps case"


def test_a_config_that_does_not_parse_is_said_on_stderr_and_the_next_one_up_still_guards(tmp_path, capsys):
    lib = _library(tmp_path / "lib", '[library]\nguarded = ["parts/*"]\n')
    (lib / "parts" / "maceff-agentcad.toml").write_text("not = [toml")
    out = plugin_hooks.run("pre-tool-use", _edit("Edit", lib / "parts/arm/source/arm.py"))
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    err = capsys.readouterr().err
    assert "parts/maceff-agentcad.toml: cannot be read as TOML" in err and "guard it may hold is not applied" in err


def test_a_session_record_that_does_not_parse_is_said_on_stderr_and_gives_no_context(tmp_path, capsys):
    _session(tmp_path / "bracket")
    (tmp_path / "bracket" / "_work" / "session.json").write_text("{half")
    assert plugin_hooks.run("post-tool-use", _bash("maceff_agentcad session iterate bracket p.py", tmp_path)) is None
    assert "session.json cannot be read" in capsys.readouterr().err


def test_the_command_answers_on_stdout_and_says_a_bad_payload_on_stderr(tmp_path, capsys, monkeypatch):
    lib = _library(tmp_path / "lib", '[library]\nguarded = ["parts/*"]\n')
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(_edit("Edit", lib / "parts/arm/x.py"))))
    rc, out, err = run_cli(capsys, "plugin", "hook", "pre-tool-use")
    assert rc == 0 and json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny" and not err
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(_edit("Edit", tmp_path / "free.py"))))
    assert run_cli(capsys, "plugin", "hook", "pre-tool-use") == (0, "", "")
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert run_cli(capsys, "plugin", "hook", "session-start", "--plugin-version", maceff_agentcad.__version__) == (0, "", "")
    monkeypatch.setattr("sys.stdin", io.StringIO("{not json"))
    rc, out, err = run_cli(capsys, "plugin", "hook", "post-tool-use")
    assert rc == 1 and not out and "not JSON" in err
    assert run_cli(capsys, "plugin", "hook", "no-such-event")[0] == 2
    with pytest.raises(ValueError, match="no hook"):
        plugin_hooks.run("no-such-event", {})


def _run_runner(tmp_path, event, path_dirs):
    out = tmp_path / "plug"
    if not out.exists():
        plugin.export(out)
    return subprocess.run([str(out / "hooks" / "run.sh"), event], input="{}", capture_output=True, text=True,
                          env={"PATH": os.pathsep.join(path_dirs)}, timeout=30)


def test_the_runner_hands_the_event_to_the_installed_command_with_the_plugins_version(tmp_path):
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "maceff_agentcad").write_text('#!/bin/sh\necho "called: $*"\n')
    (fake / "maceff_agentcad").chmod(0o755)
    done = _run_runner(tmp_path, "pre-tool-use", [str(fake), "/usr/bin", "/bin"])
    assert done.returncode == 0
    assert done.stdout.strip() == f"called: plugin hook pre-tool-use --plugin-version {maceff_agentcad.__version__}"


def test_without_the_command_the_runner_says_so_once_at_session_start_and_is_silent_otherwise(tmp_path):
    done = _run_runner(tmp_path, "session-start", ["/usr/bin", "/bin"])
    said = json.loads(done.stdout)["hookSpecificOutput"]
    assert done.returncode == 0 and said["hookEventName"] == "SessionStart"
    assert "no maceff-agentcad command is on PATH" in said["additionalContext"] and maceff_agentcad.__version__ in said["additionalContext"]
    for event in ("post-tool-use", "pre-tool-use"):
        done = _run_runner(tmp_path, event, ["/usr/bin", "/bin"])
        assert (done.returncode, done.stdout, done.stderr) == (0, "", ""), event


@pytest.mark.parametrize("line, folder", [
    ("cd -- d", "d"), ("cd -P d", "d"), ("cd -L -- d", "d"), ("cd", "~"), ("cd --", "~"), ("cd -", "."),
    ("(cd d)", "."), ("(cd d && ls)", "."), ("(cd d; (cd e))", "."), ("cd d; (cd e)", "d"), ("ls)", "."),
])
def test_the_folder_a_line_is_in_when_it_iterates(tmp_path, monkeypatch, line, folder):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    want = tmp_path / "home" if folder == "~" else tmp_path / folder
    calls = plugin_hooks._iterate_calls(f"{line}; maceff_agentcad session iterate b p.py", str(tmp_path))
    assert calls == [("b", str(want))]


def test_an_iterate_inside_parentheses_runs_where_the_cd_before_it_went(tmp_path):
    calls = plugin_hooks._iterate_calls("(cd d && maceff_agentcad session iterate b p.py)", str(tmp_path))
    assert calls == [("b", str(tmp_path / "d"))]


def test_a_part_is_found_by_its_own_name_as_the_command_finds_it(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MACEFF_AGENTCAD_DESIGNS_DIR", str(tmp_path / "designs"))
    for folder, text in (("aa", "[project\n"), ("asm", '[project]\nname = "asm"\nparts = ["parts/*"]\n'),
                         ("asm/parts/k", '[project]\nname = "k"\n')):
        (tmp_path / "designs" / folder).mkdir(parents=True)
        (tmp_path / "designs" / folder / "maceff-agentcad.toml").write_text(text)
    part = _session(tmp_path / "designs" / "asm" / "parts" / "k")
    for project, cwd in (("k", tmp_path), (".", part), ("../k", part)):
        out = plugin_hooks.run("post-tool-use", _bash(f"maceff_agentcad session iterate {project} part.py", cwd))
        assert out and f"iteration 3 of {project}" in out["hookSpecificOutput"]["additionalContext"], project
        (part / "_work" / plugin_hooks.SEEN).unlink()
    assert capsys.readouterr().err == ""                                        # another design's broken file is the command's to tell
    assert plugin_hooks.run("post-tool-use", _bash("maceff_agentcad session iterate nosuch part.py", tmp_path)) is None
