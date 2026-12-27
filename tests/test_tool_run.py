"""maceff_agentcad tool run: one call of the api-tools export, run as the command line it stands for."""
import io
import json
import subprocess

from tests.gcode_fixtures import run_cli


def test_a_call_runs_and_returns_its_command_line_exit_and_output(capsys):
    rc, out, err = run_cli(capsys, "tool", "run", "maceff_agentcad_info")
    assert rc == 0, err
    rec = json.loads(out)
    assert rec["tool"] == "maceff_agentcad_info" and rec["command"] == ["maceff_agentcad", "info"]
    assert rec["exit"] == 0 and "Registered engines" in rec["stdout"]


def test_a_failing_call_is_reported_in_the_record_not_as_a_refusal(tmp_path, capsys):
    rc, out, err = run_cli(capsys, "tool", "run", "maceff_agentcad_probe_rays",
                           "--input", json.dumps({"source": str(tmp_path / "none.py"), "line": ["0,0,0:1,0,0"]}))
    rec = json.loads(out)
    assert rc == 0 and rec["exit"] != 0 and rec["command"][-2:] == ["--", str(tmp_path / "none.py")]
    assert rec["stderr"]


def test_the_input_can_come_from_stdin(capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("{}"))
    rc, out, err = run_cli(capsys, "tool", "run", "maceff_agentcad_info", "--input", "-")
    assert rc == 0 and json.loads(out)["exit"] == 0


def test_a_call_that_cannot_be_made_is_refused_by_what_is_wrong(capsys):
    for argv, said in ((("maceff_agentcad_probe_rayz",), "nearest: maceff_agentcad_probe_rays"),
                       (("maceff_agentcad_info", "--input", "{nope"), "--input: not JSON"),
                       (("maceff_agentcad_info", "--input", "[1]"), "a JSON object"),
                       (("maceff_agentcad_probe_rays", "--input", '{"nope": 1}'), "has no argument nope"),
                       (("maceff_agentcad_probe_rays", "--input", "{}"), "needs source")):
        rc, out, err = run_cli(capsys, "tool", "run", *argv)
        assert rc == 2 and said in err and not out, (argv, err)


def test_a_call_stopped_by_the_time_limit_is_a_record_with_what_it_had_printed(capsys, monkeypatch):
    def stopped(cmd, **kwargs):
        assert kwargs["env"]["PYTHONIOENCODING"] == "utf-8"
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"], output="half \u00d8".encode("utf-8")[:-1], stderr=None)

    monkeypatch.setattr("maceff_agentcad.commands.tool.subprocess.run", stopped)
    rc, out, err = run_cli(capsys, "tool", "run", "maceff_agentcad_info", "--timeout", "2")
    rec = json.loads(out)
    assert rc == 0 and rec["exit"] is None and rec["timed_out"] == "stopped after 2 s"
    assert rec["stdout"] == "half \ufffd" and rec["stderr"] == ""
