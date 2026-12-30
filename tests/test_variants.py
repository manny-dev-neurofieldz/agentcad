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


DIAGONAL = '''from build123d import *

def build(diag=0):
    plate = Box(40, 40, 4)
    s = 1 if diag == 0 else -1
    for x, y in ((10, 10 * s), (-10, -10 * s)):          # two holes on one diagonal, or on the other
        plate -= Pos(x, y, 0) * Cylinder(3, 10)
    return plate
'''


def test_holes_moved_to_the_other_diagonal_are_a_different_part(tmp_path):
    """Volume, area, box, centroid and the moments on the axes are all equal; only the product of inertia Ixy
    changes sign. The inertia measure is the whole tensor, so the sweep moves and the knob is live."""
    p = tmp_path / "diag.py"
    p.write_text(DIAGONAL)
    res = variants.sweep(p, "diag=0,1")
    assert res["moves"] and not res["same_part"] and res["trends"]["inertia"] != "does not move"
    from maceff_agentcad import knobs, probe
    a, b = (knobs._measure(probe.load_shape(p, {"diag": v})) for v in ("0", "1"))
    assert len(a["inertia"]) == 6 and abs(a["inertia"][3]) > 1 and a["inertia"][3] == pytest.approx(-b["inertia"][3], rel=1e-6)


def test_probe_knobs_calls_the_diagonal_knob_live(tmp_path):
    """From diag=0, the knob's one step (+1) moves the holes to the other diagonal: only Ixy changes, and that
    is enough for the knob to be live, not dead."""
    from maceff_agentcad import knobs
    p = tmp_path / "diag.py"
    p.write_text(DIAGONAL.replace("s = 1 if diag == 0 else -1", "s = 1 if diag <= 0 else -1"))
    res = knobs.knob_sweep(p, ["diag=1"])
    (k,) = [k for k in res["knobs"] if k["name"] == "diag"] if isinstance(res["knobs"], list) else [res["knobs"]["diag"]]
    assert k["verdict"] != "dead", k


def test_a_sweep_that_changes_the_number_of_bodies_says_where(tmp_path, capsys):
    """A slot as wide as the plate leaves two: "solids: rises" said it as if more were more."""
    source = tmp_path / "plate.py"
    source.write_text("from build123d import *\n\ndef build(slot=4.0):\n    return Box(30, 20, 6) - Box(5, slot, 8)\n")
    rc, out, err = run_cli(capsys, "variants", source, "--sweep", "slot=4,10,22")
    assert rc == 0, err
    assert "solids: 1 at 4, 10; 2 at 22: the part is not the same number of bodies at every value" in out
    rc, out, err = run_cli(capsys, "variants", source, "--sweep", "slot=4,10")
    assert "solids: does not move" in out
