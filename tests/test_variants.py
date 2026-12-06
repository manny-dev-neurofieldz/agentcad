"""maceff_agentcad variants: one parameter swept, each build measured, a sweep that moves nothing refused."""
import json

import pytest

pytest.importorskip("build123d")

from maceff_agentcad import variants  # noqa: E402
from tests.gcode_fixtures import run_cli  # noqa: E402

PART = '''from build123d import *

def build(wall=2.0, pitch=10.0, clamp=3.0, label=0):
    plate = Box(60, 20, max(wall, 1.0))                  # wall is clamped below 1 mm
    for x in (-pitch, pitch):
        plate -= Pos(x, 0, 0) * Cylinder(2, 10)          # holes spread symmetrically
    plate -= Pos(0, 5, 0) * Cylinder(min(clamp, 2.0), 10)
    return plate
'''


@pytest.fixture
def part(tmp_path):
    p = tmp_path / "part.py"
    p.write_text(PART)
    return p


def test_a_live_sweep_says_how_each_measure_moves(part):
    res = variants.sweep(part, "wall=1.5,2,3")
    assert res["moves"] and res["trends"]["volume"] == "rises" and res["trends"]["solids"] == "does not move"
    assert [r["as_typed"] for r in res["runs"]] == ["1.5", "2", "3"] and not res["same_part"]


def test_a_symmetric_spread_moves_only_the_inertia(part):
    res = variants.sweep(part, "pitch=8,10,12")
    assert res["moves"] and res["trends"]["inertia"] != "does not move"
    assert all(res["trends"][m] == "does not move" for m in ("volume", "area", "size", "centroid"))


def test_values_a_clamp_swallows_are_named_as_the_same_part(part):
    res = variants.sweep(part, "wall=0.5,0.8,2")
    assert ["0.5", "0.8"] in res["same_part"]
    assert any("SAME PART: wall=0.5 and wall=0.8" in line for line in variants.render(res))


def test_a_sweep_that_moves_nothing_is_refused_with_exit_1(part, tmp_path, capsys):
    rc, out, err = run_cli(capsys, "variants", part, "--sweep", "label=0,1,2", "-o", tmp_path / "v.json")
    assert rc == 1 and "DOES NOT MOVE: every value of label" in out
    assert json.loads((tmp_path / "v.json").read_text())["schema"] == "maceff_agentcad.variants/1"
    rc, out, err = run_cli(capsys, "variants", part, "--sweep", "pitch=8,12", "--measure", "volume")
    assert rc == 1 and "DOES NOT MOVE" in out                         # by the measure asked for, it does not


@pytest.mark.parametrize("argv, said", [
    (["--sweep", "wall=2"], "two values or more"),
    (["--sweep", "wall=2,2"], "given twice"),
    (["--sweep", "wall"], "NAME=V1,V2"),
    (["--sweep", "nope=1,2"], "no parameter 'nope'"),
    (["--sweep", "wall=1,x"], "every value is a number"),
    (["--sweep", "wall=1,2", "-D", "wall=3"], "set by --sweep"),
])
def test_a_sweep_that_cannot_run_is_refused_by_what_is_wrong(part, capsys, argv, said):
    rc, out, err = run_cli(capsys, "variants", part, *argv)
    assert rc == 2 and said in err, err


def test_a_value_that_does_not_build_is_shown_and_too_few_builds_is_said(tmp_path, capsys):
    src = tmp_path / "frail.py"
    src.write_text("from build123d import *\n\ndef build(r=2.0):\n    return Cylinder(r, 5)\n")
    rc, out, err = run_cli(capsys, "variants", src, "--sweep", "r=-1,0,2")
    assert rc == 1 and "does not build" in out and "empty solid" in out and "TOO FEW BUILDS" in out
