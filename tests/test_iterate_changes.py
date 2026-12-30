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
    assert record["iterations"][1]["metadata"]["face_changes"]["since"] == 1
    cli.main(["session", "status", "plate"])                                 # and read back from the record


def test_without_the_earlier_shape_the_report_goes_on(plate):
    plate()
    (plate.work / "v1" / "shape.brep").unlink()
    assert plate("x=11") == []
    (plate.work / "v2" / "shape.brep").write_text("no shape")
    assert plate("x=12") == []
    assert plate("x=13") == ["hole d 5 along z at x 12, y 0: moved 1 mm to x 13, y 0"]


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


def test_a_project_that_exists_is_left_alone_and_the_export_is_named(plate, capsys):
    """It said "Created project ... (engine: openscad)" of a build123d project it had not touched."""
    plate()
    capsys.readouterr()
    toml = plate.work.parent / "maceff-agentcad.toml"
    before = toml.read_text()
    cli.main(["new-project", "plate"])
    out, err = capsys.readouterr()
    assert "is a project already (engine: build123d)" in out and "Created" not in out and str(toml) in err
    assert toml.read_text() == before
    cli.main(["session", "finalize", "plate"])
    out = capsys.readouterr().out
    export = next(line.split(maxsplit=1)[1] for line in out.splitlines() if line.strip().startswith("Export:"))
    assert export.endswith("plate_v1.stl") and __import__("pathlib").Path(export).is_file()
