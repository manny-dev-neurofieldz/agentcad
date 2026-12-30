"""A part made of groups of groups has the volume of all its bodies: build123d counts those of the outermost group alone,
and an assembly of sub-assemblies was "flat or empty"."""

import json

import pytest

from maceff_agentcad.engines import get_engine, list_engines
from tests.gcode_fixtures import run_cli

pytestmark = pytest.mark.skipif("build123d" not in list_engines() or not get_engine("build123d").available(),
                                reason="build123d backend not available")
LID = "Compound(children=[Box(20, 20, 3), Pos(0, 0, 10) * Box(5, 5, 5)])"


@pytest.mark.parametrize("part, volume", [(f"Compound(children=[{LID}])", 1325), (LID, 1325), ("Box(20, 20, 3)", 1200),
                                          (f"Compound(children=[{LID}, Pos(40, 0, 0) * Box(2, 2, 2)])", 1333)])
def test_every_measure_counts_the_bodies_of_inner_groups(tmp_path, capsys, monkeypatch, part, volume):
    monkeypatch.setenv("MACEFF_AGENTCAD_DESIGNS_DIR", str(tmp_path))
    run_cli(capsys, "new-project", "lid", "--engine", "build123d")
    source = tmp_path / "lid" / "source" / "lid.py"
    source.write_text(f"from build123d import *\npart = {part}\n")
    for args in (("start", "lid"), ("iterate", "lid", source), ("finalize", "lid")):
        rc, out, err = run_cli(capsys, "session", *args)
        assert rc == 0, out + err
    record = json.loads((tmp_path / "lid" / "_work" / "session.json").read_text())
    assert record["iterations"][-1]["metadata"]["volume"] == pytest.approx(volume)
    rc, out, err = run_cli(capsys, "probe", "inventory", source)
    assert float(out.split("volume ")[1].split()[0]) == pytest.approx(volume)
    pin = tmp_path / "pin.py"
    pin.write_text("from build123d import *\npart = Box(4, 4, 10)\n")
    rc, out, err = run_cli(capsys, "fit", source, pin)
    assert rc == 1 and "interference 48 mm^3" in out, out + err
    rc, out, err = run_cli(capsys, "compare", source, source)
    assert rc == 0 and out.startswith("the same part")


def test_a_group_in_a_group_is_no_change_of_volume(tmp_path, capsys):
    for name, part in (("a", LID), ("b", f"Compound(children=[{LID}])")):
        (tmp_path / f"{name}.py").write_text(f"from build123d import *\npart = {part}\n")
    rc, out, err = run_cli(capsys, "compare", tmp_path / "a.py", tmp_path / "b.py")
    assert rc == 0 and "volume" not in out.split("point-to-triangle")[0], out
