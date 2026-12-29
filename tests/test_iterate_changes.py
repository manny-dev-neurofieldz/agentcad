"""What an iteration says changed since the one before, face by face."""

import json

import pytest

from maceff_agentcad import cli
from maceff_agentcad.engines import get_engine, list_engines
from maceff_agentcad.report import feature_effect

pytestmark = pytest.mark.skipif("build123d" not in list_engines() or not get_engine("build123d").available(),
                                reason="build123d backend not available")

PLATE = """from build123d import *

def build(x=10.0, d=5.0, t=4.0):
    return Box(40, 20, t) - Pos(x, 0, 0) * Cylinder(d / 2, 20)
"""


@pytest.fixture
def plate(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MACEFF_AGENTCAD_DESIGNS_DIR", str(tmp_path))
    source = tmp_path / "plate.py"
    source.write_text(PLATE)
    cli.main(["new-project", "plate", "--engine", "build123d"])
    cli.main(["session", "start", "plate"])

    def iterate(*defines):
        capsys.readouterr()
        cli.main(["session", "iterate", "plate", str(source),
                  *(w for d in defines for w in ("-D", d))])
        lines = capsys.readouterr().out.splitlines()
        at = next((i for i, line in enumerate(lines) if line.startswith("    changed ")), None)
        said = [] if at is None else [lines[at][15:]]
        while at is not None and lines[at + 1].startswith(" " * 15):
            at += 1
            said.append(lines[at][15:])
        return said
    iterate.work = tmp_path / "plate" / "_work"
    iterate.source = source
    return iterate


def test_each_iteration_says_what_changed_since_the_last(plate, capsys):
    assert plate() == []                                                    # nothing before it
    assert plate("x=11") == ["hole d 5 along z at x 10, y 0: moved 1 mm to x 11, y 0"]
    assert plate("x=11", "d=6") == ["hole d 5 -> 6 along z at x 11, y 0"]
    assert plate("x=11", "d=6") == ["no face"]
    record = json.loads((plate.work / "session.json").read_text())
    assert "faces" not in record["iterations"][1]["metadata"]                # kept beside the images, not in the record
    assert record["iterations"][1]["metadata"]["face_changes"]["since"] == 1
    cli.main(["session", "status", "plate"])                                 # and read back from the record


def test_without_the_earlier_faces_the_report_goes_on(plate):
    plate()
    (plate.work / "v1" / "faces.json").unlink()
    assert plate("x=11") == []
    (plate.work / "v2" / "faces.json").write_text("[{")
    assert plate("x=12") == []


def test_an_iteration_that_did_not_build_is_passed_over(plate):
    plate()
    plate.source.write_text(PLATE.replace("Box(", "Bx("))
    with pytest.raises(SystemExit):
        plate()
    plate.source.write_text(PLATE)
    assert plate("d=6") == ["hole d 5 -> 6 along z at x 10, y 0"]


def test_a_hole_that_only_moved_is_a_change():
    """Its volume, area and counts are the same to the last digit."""
    md = {"volume": 100.0, "area": 50.0, "bbox_size": [1.0, 1.0, 1.0], "counts": {"solids": 1, "faces": 7}}
    told = dict(md, face_changes={"since": 1, "same_part": False, "lines": ["hole d 5 along z at x 10, y 0: moved 1 mm to x 11, y 0"]})
    assert feature_effect(md, told, source_changed=True).changed
    still = feature_effect(md, dict(md, face_changes={"since": 1, "same_part": True, "lines": []}), source_changed=True)
    assert not still.changed and any("nothing measurable did" in w for w in still.warnings)


def test_render_does_not_print_the_faces(tmp_path, capsys):
    source = tmp_path / "plate.py"
    source.write_text(PLATE)
    cli.main(["render", str(source), "-e", "build123d", "-o", str(tmp_path / "out"), "--views", "iso"])
    out = capsys.readouterr().out
    assert "volume" in out and "spread" not in out and "  faces:" not in out
