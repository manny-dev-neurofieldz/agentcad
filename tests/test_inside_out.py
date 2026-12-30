"""A part the kernel turned inside out is no part, and a probe option without sense is refused."""

import pytest

from maceff_agentcad.engines import get_engine, list_engines
from tests.gcode_fixtures import run_cli

pytestmark = pytest.mark.skipif("build123d" not in list_engines() or not get_engine("build123d").available(),
                                reason="build123d backend not available")
WHOLE = "from build123d import *\npart = Box(20, 20, 10) - Cylinder(3, 10)\n"
#: As the kernel leaves it after a cut that went wrong; which cuts do depends on its version.
TURNED = WHOLE + "part = Solid(part.solid().wrapped.Reversed())\n"
BESIDE = TURNED + "part = Compound(children=[part, Pos(50, 0, 0) * Box(30, 30, 30)])\n"
CUT = ("from build123d import *\npart = Box(40, 30, 12) - Pos(12, 0, 5) * Sphere(2) - Pos(12, 4, 0) * Cylinder(4, 40)"
       " - Pos(-6, 8, 5) * Sphere(1.5)\n")


def test_every_reader_of_a_part_refuses_one_that_is_inside_out(tmp_path, capsys):
    good, bad, beside = tmp_path / "good.py", tmp_path / "bad.py", tmp_path / "beside.py"
    good.write_text(WHOLE)
    bad.write_text(TURNED)
    beside.write_text(BESIDE)
    for args in (("compare", good, bad), ("fit", good, bad), ("probe", "inventory", bad), ("probe", "section", bad),
                 ("probe", "draft", bad), ("compare", beside, good)):
        rc, out, err = run_cli(capsys, *args)
        assert rc and "is inside out" in err and "Traceback" not in err and len(err.strip().splitlines()) == 1, err
    assert "body 1 of the part" in err


def test_the_cut_that_went_wrong_is_refused_or_right(tmp_path, capsys):
    (tmp_path / "cut.py").write_text(CUT)
    rc, out, err = run_cli(capsys, "probe", "inventory", tmp_path / "cut.py")
    assert "is inside out" in err if rc else "volume 137" in out          # a kernel that cuts it right is welcome


def test_a_session_says_so_at_once_and_does_not_finalize_it(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("MACEFF_AGENTCAD_DESIGNS_DIR", str(tmp_path))
    run_cli(capsys, "new-project", "block", "--engine", "build123d")
    source = tmp_path / "block" / "source" / "block.py"
    source.write_text(TURNED)
    run_cli(capsys, "session", "start", "block")
    rc, out, err = run_cli(capsys, "session", "iterate", "block", source)
    assert rc and "is inside out" in out + err
    rc, out, err = run_cli(capsys, "session", "finalize", "block")
    assert rc and "is inside out" in out + err


@pytest.mark.parametrize("args, says", [
    (("rays", "--fan", "0,0,0:0,0,1:0.000000001"), "360,000,000,000 lines"), (("rays", "--line", "0,0,-9:0,0,1", "--length", "-5"), "--length -5"),
    (("draft", "--samples", "0", "--min-draft", "1"), "--samples 0"), (("section", "--show", "-1"), "--show -1"),
    (("section", "--chain", "1", "--min-len", "-1"), "--min-len -1"), (("section", "--arcs", "--fit-tol", "-1"), "--fit-tol -1")])
def test_a_probe_option_without_sense_is_refused(tmp_path, capsys, args, says):
    (tmp_path / "a.py").write_text(WHOLE)
    rc, out, err = run_cli(capsys, "probe", args[0], tmp_path / "a.py", *args[1:])
    assert rc == 2 and says in err and out == ""
