"""The gyroid walkthrough's QC counts, pinned where they are stable and bounded where they are not.

The walkthrough prints its QC summary with the warning count as a wildcard, because that count varies between
environments: on the same VoxelCAD commit, a 2026-12 CI runner (numpy 2.5, scipy 1.18, vtk 9.7) gave 525 warnings
for iteration 1 and a local run (numpy 2.2, scipy 1.15, vtk 9.6) gave 521. Every difference was a
``max_overhang`` warning of "0 mm2" (a sliver fragment whose position moved by a few hundredths of a millimetre,
so the clustering split it differently).

It also varies with VoxelCAD, and so does the number of thin places: one that puts each surface where the program
drew it gives 480 warnings, or 330 with a smoother mesh, and cuts the lattice into fewer thin fragments. (Since
slivers under 0.01 mm2 are left out it's 238, and 297 with an older one.) What the part has in every version is a lattice whose sheets are too thin: one ``min_feature`` wall over nearly all of the
lattice's layers, and one ``min_feature`` floor of 20 to 40 mm2. Those are pinned, with the error count; the
fragments and the overhangs are bounded, so a regression that loses the part's real findings, or doubles the
others, still fails.
"""

import re
import shutil
from pathlib import Path

import pytest

from maceff_agentcad.engines import get_engine, list_engines
from tests.gcode_fixtures import run_cli

pytestmark = pytest.mark.skipif("voxelcad" not in list_engines() or not get_engine("voxelcad").available(),
                                reason="voxelcad backend not available")

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "gyroid_support_plug"


def test_the_gyroid_examples_first_iteration_qc_is_stable_where_it_should_be(tmp_path, monkeypatch, capsys):
    project = tmp_path / "gyroid_support_plug"
    shutil.copytree(EXAMPLE, project, ignore=shutil.ignore_patterns("_work", "exports", "session.json"))
    monkeypatch.chdir(tmp_path)
    assert run_cli(capsys, "session", "start", project.name)[0] == 0
    rc, out, err = run_cli(capsys, "session", "iterate", project.name, f"{project.name}/source/gyroid_support_plug.py")
    assert rc == 0, out + err
    rc, out, err = run_cli(capsys, "qc", project.name)
    assert rc == 0, out + err
    summary = re.search(r"qc: (\d+) error\(s\), (\d+) warning\(s\)", out)
    assert summary, out
    errors, warnings = int(summary.group(1)), int(summary.group(2))
    rules = re.findall(r"^\s*warning: ([a-z_]+):", out, re.M)
    assert errors == 0
    layers = [int(n) for n in re.findall(r"min_feature: a wall .*? runs over (\d+) layer", out)]
    assert sum(n >= 20 for n in layers) == 1, f"the thin lattice is one wall over 20 layers or more; found {layers}"
    floors = [float(a) for a in re.findall(r"min_feature: a floor .*?; ([\d.]+) mm2 of it", out)]
    assert len(floors) == 1 and 20 <= floors[0] <= 40, f"the lattice's thin sheets seen from above; found {floors} mm2"
    thin = rules.count("min_feature") + rules.count("min_wall")
    assert thin <= 8, f"{thin} thin places, more than the 2 to 8 seen across versions"
    overhangs = rules.count("max_overhang")
    assert 150 <= overhangs <= 450, f"{overhangs} max_overhang warnings, outside the 238 and 297 seen in two versions"
    assert warnings == len(rules)
