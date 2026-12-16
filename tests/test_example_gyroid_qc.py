"""The gyroid walkthrough's QC counts, pinned where they are stable and bounded where they are not.

The walkthrough prints its QC summary with the warning count as a wildcard, because that count varies between
environments: on the same VoxelCAD commit, a 2026-12 CI runner (numpy 2.5, scipy 1.18, vtk 9.7) gave 525 warnings
for iteration 1 and a local run (numpy 2.2, scipy 1.15, vtk 9.6) gave 521. Every difference was a
``max_overhang`` warning of "0 mm2" (a sliver fragment whose position moved by a few hundredths of a millimetre,
so the clustering split it differently); the structural warnings (``min_feature``, ``min_wall``) and the error
count were identical. This test keeps those exact and bounds the overhang count, so a regression that changes the
part's real findings, or doubles the overhang count, still fails.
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
    assert rules.count("min_feature") == 6 and rules.count("min_wall") == 2, (
        f"structural warnings changed: {rules.count('min_feature')} min_feature, {rules.count('min_wall')} min_wall")
    overhangs = rules.count("max_overhang")
    assert 480 <= overhangs <= 560, f"{overhangs} max_overhang warnings, outside the 480 to 560 seen across environments"
    assert warnings == len(rules)
