"""What `--all`, `-D`, `--record`, `--title` and `--declare-on` were given and could not do is said, not passed over."""

import json
import shutil
from pathlib import Path

import pytest

from maceff_agentcad import duty_roles
from maceff_agentcad.report import changed_defines, feature_effect
from tests.gcode_fixtures import run_cli

EXAMPLE = Path(__file__).parents[1] / "examples" / "peg_plate"


@pytest.fixture
def asm(tmp_path, monkeypatch):
    pytest.importorskip("build123d")
    monkeypatch.setenv("MACEFF_AGENTCAD_DESIGNS_DIR", str(tmp_path / "designs"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    folder = tmp_path / "designs" / "asm"
    for name in ("maceff-agentcad.toml", "source/peg_plate.py", "parts/plate/maceff-agentcad.toml", "parts/peg/maceff-agentcad.toml"):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(EXAMPLE / name, folder / name)
        if name.endswith(".toml"):
            text = (folder / name).read_text()
            (folder / name).write_text(text.replace('default_views = ["iso", "front", "top", "right"]', 'default_views = ["iso"]'))
    return folder


def solids(part):
    record = json.loads((part / "_work" / "session.json").read_text())
    return [it["metadata"].get("counts", {}).get("solids") for it in record["iterations"]]


def test_all_names_the_parts_it_could_not_iterate_and_how_to_start_them(asm, capsys):
    source, peg, plate = asm / "source" / "peg_plate.py", asm / "parts" / "peg", asm / "parts" / "plate"
    assert run_cli(capsys, "session", "start", "asm")[0] == 0
    rc, out, err = run_cli(capsys, "session", "iterate", "asm", source, "--all")
    assert rc == 1 and "Iteration v1 recorded" in out and "no new iteration of peg, plate" in err, err
    assert f"session start {peg} -D part=peg" in err and f"session start {plate} -D part=plate" in err
    assert f"session start {peg}" in run_cli(capsys, "session", "finalize", "asm", "--all")[2]

    # as told for one; the other without its name is the whole assembly, and that is said. A finalized project
    # is refused before its parts are touched.
    assert run_cli(capsys, "session", "start", peg, "-D", "part=peg")[0] == 0
    assert run_cli(capsys, "session", "start", plate)[0] == 0
    rc, _, err = run_cli(capsys, "session", "iterate", "asm", source, "--all")
    assert rc == 1 and "already finalized" in err and solids(peg) == [] == solids(plate)
    assert run_cli(capsys, "session", "reopen", "asm")[0] == 0
    rc, _, err = run_cli(capsys, "session", "iterate", "asm", source, "--all")
    assert rc == 0 and "part plate: Warning" in err and "part peg: Warning" not in err, err
    assert solids(peg) == [1] and solids(plate) == [4]

    # one part that does not build: the others go on, and the exit says so
    source.write_text(source.read_text().replace('if part == "peg":', 'if part == "peg":\n        raise ValueError("no peg today")'))
    rc, out, err = run_cli(capsys, "session", "iterate", "asm", source, "--all")
    assert rc == 1 and "no new iteration of peg\n" in err and "no peg today" in err and "part plate: v2 rendered" in out, err


def test_a_define_that_changes_nothing_is_said():
    box = {"volume": 8.0, "area": 24.0, "bbox": {"size": [2, 2, 2]}, "counts": {"solids": 1}}
    assert changed_defines({"a": 1, "b": "2"}, {"a": "1", "c": "3"}) == ["b", "c"] and changed_defines(None, {}) == []
    (said,) = feature_effect(box, box, source_changed=False, defines_changed=["lip"]).warnings
    assert "-D lip changed but nothing measurable did" in said and "the value it already had" in said
    (said,) = feature_effect(box, box, source_changed=True, defines_changed=["lip"]).warnings
    assert said.startswith("source changed")
    assert not feature_effect(box, dict(box, volume=7.0), source_changed=False, defines_changed=["lip"]).warnings


def test_a_session_says_it_of_an_iteration_and_when_it_is_read_again(asm, tmp_path, capsys):
    source = tmp_path / "box.py"
    source.write_text("from build123d import *\ndef build(w=10.0, unused=1.0):\n    return Box(w, 5, 5)\n")
    peg = asm / "parts" / "peg"
    assert run_cli(capsys, "session", "start", peg)[0] == 0
    for defines, expected in (((), False), (("-D", "unused=9"), True), (("-D", "unused=9"), False), (("-D", "w=9"), False)):
        rc, out, err = run_cli(capsys, "session", "iterate", peg, source, *defines)
        assert rc == 0 and ("nothing measurable did" in err) is expected, (defines, err)
    from maceff_agentcad.config import ProjectConfig
    from maceff_agentcad.engines import get_engine
    from maceff_agentcad.session import DesignSession
    again = DesignSession.load_state("peg", engine=get_engine("build123d"), config=ProjectConfig.load(peg / "maceff-agentcad.toml"))
    assert ["nothing measurable did" in " ".join(it.report.warnings) for it in again.iterations] == [False, True, False, False]


def test_a_fit_is_not_measured_for_a_project_that_is_not_there(tmp_path, capsys):
    source = EXAMPLE / "source" / "peg_plate.py"
    rc, out, err = run_cli(capsys, "fit", source, source, "--record", tmp_path / "nothere")
    assert rc == 2 and "no such project" in err and "interference" not in out


def test_the_title_of_an_artifact_is_text(asm, tmp_path, capsys):
    source = asm / "source" / "peg_plate.py"
    assert run_cli(capsys, "session", "start", "asm")[0] == 0
    assert run_cli(capsys, "session", "iterate", "asm", source)[0] == 0
    assert run_cli(capsys, "session", "finalize", "asm")[0] == 0
    title = r"A <b> & \1"
    assert run_cli(capsys, "viewer", "asm", "--artifact", tmp_path / "page", "--title", title)[0] == 0
    assert r"<title>A &lt;b&gt; &amp; \1</title>" in (tmp_path / "page" / "index.html").read_text()
    rc, _, err = run_cli(capsys, "viewer", "asm", "--title", title)
    assert rc == 0 and "--title ignored" in err


def test_the_role_named_is_a_role(tmp_path, monkeypatch, capsys):
    rc, _, err = run_cli(capsys, "duties", tmp_path, "--declare-on", "")
    assert rc == 2 and "--declare-on is empty" in err
    tool = tmp_path / duty_roles.TOOL
    tool.write_text("#!/bin/sh\necho '{\"ok\": false, \"error\": \"no role matches X\"}'\nexit 1\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=":")
    with pytest.raises(duty_roles.RoleError, match="no role matches X"):
        duty_roles.existing("X")
