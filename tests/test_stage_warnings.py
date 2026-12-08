"""stage warns before a fragile or conflicting plate: per-object overrides a slicer version may ignore, and
two parts that ask one support threshold for opposite things (rule: maceff_agentcad.stagecheck)."""

import math

import pytest

from maceff_agentcad import cli, targets
from maceff_agentcad.stagecheck import object_overrides, override_warnings, support_conflicts, support_needs
from tests import targetfixtures as tf
from tests.gcode_fixtures import run_cli
from tests.test_prusaslicer_target import PRUSA, SMALL_PRINTER, base  # noqa: F401  (the base fixture)
from tests.test_prusaslicer_target import private_config_folder  # noqa: F401
from tests.test_qc import FakeBoxEngine


def tilted_plate(tmp_path, monkeypatch, capsys, parts):
    """A finalized assembly of 20 x 10 x 40 box parts, each (name, tilt_deg, [qc.limits] overhang or None). A
    box tilted by t degrees about y has a bottom face turned down 90 - t degrees from vertical."""
    monkeypatch.setattr(cli, "_engine_for", lambda name, cfg: FakeBoxEngine())
    parent = tmp_path / "designs" / "asm"
    parent.mkdir(parents=True)
    (parent / "maceff-agentcad.toml").write_text(
        f'[project]\nname = "asm"\nengine = "fake"\nparts = ["parts/*"]\n[output]\nbase_dir = "{tmp_path}"\n'
        'sub_dir = "designs"\n' + SMALL_PRINTER + '[qc]\nprinter = "synth"\n')
    for name, tilt, limit in parts:
        folder = parent / "parts" / name
        folder.mkdir(parents=True)
        up = f"[{math.sin(math.radians(tilt)):.6f}, 0, {math.cos(math.radians(tilt)):.6f}]"
        limits = f"\n[qc.limits]\nmax_overhang_deg = {limit}\n" if limit else ""
        (folder / "maceff-agentcad.toml").write_text(
            f'[project]\nname = "{name}"\nengine = "fake"\n[output]\nbase_dir = "{parent}"\nsub_dir = "parts"\n'
            f'default_views = ["iso"]\n[qc]\npose = {{ up = {up} }}\n{limits}')
        (folder / f"{name}.fake").write_text("volume = 10\nsize = 20, 10, 40\n")
        for argv in (["session", "start", str(folder)], ["session", "iterate", str(folder), str(folder / f"{name}.fake")],
                     ["session", "finalize", str(folder)]):
            cli.main(argv)
    capsys.readouterr()
    return parent


def stage(capsys, project, base, out):
    return run_cli(capsys, "stage", project, "--target", PRUSA, "--base-config", base, "-o", out)


def test_a_plate_whose_parts_want_opposite_support_thresholds_is_flagged(tmp_path, monkeypatch, capsys, base):
    # arm: its 55 deg overhang is stated printable unsupported (limit 60); lug: its 50 deg overhang is past the
    # default 45 and needs support. One threshold cannot leave 55 bare and support 50.
    asm = tilted_plate(tmp_path, monkeypatch, capsys, [("arm", 35, 60), ("lug", 40, None)])
    rc, out, err = stage(capsys, asm, base, tmp_path / "s")
    assert rc == 0, err
    warn = [ln for ln in out.splitlines() if ln.strip().startswith("warning: support threshold")]
    assert len(warn) == 1 and "lug needs support" in warn[0] and "arm needs overhangs" in warn[0]
    assert "enforcer" in warn[0] and "separate plates" in warn[0]


def test_a_compatible_pair_is_not_flagged(tmp_path, monkeypatch, capsys, base):
    # lug's overhang is 65 deg: steeper than the 55 deg arm keeps bare, so one threshold serves both
    asm = tilted_plate(tmp_path, monkeypatch, capsys, [("arm", 35, 60), ("lug", 25, None)])
    rc, out, err = stage(capsys, asm, base, tmp_path / "s")
    assert rc == 0, err
    assert "warning:" not in out


def test_parts_with_no_stated_overhang_limit_are_never_flagged(tmp_path, monkeypatch, capsys, base):
    asm = tilted_plate(tmp_path, monkeypatch, capsys, [("arm", 35, None), ("lug", 40, None)])
    rc, out, err = stage(capsys, asm, base, tmp_path / "s")
    assert rc == 0 and "warning:" not in out


def test_support_needs_and_conflicts_by_the_rule():
    assert support_conflicts([("a", {"on": None, "off": 55.0}), ("b", {"on": 50.0, "off": None})])
    assert not support_conflicts([("a", {"on": None, "off": 55.0}), ("b", {"on": 65.0, "off": None})])
    assert not support_conflicts([("a", {"on": 50.0, "off": None}), ("b", {"on": 60.0, "off": None})])
    assert not support_conflicts([("a", {"on": 50.0, "off": 55.0})])          # a part never conflicts with itself


def test_support_needs_reads_a_posed_mesh(tmp_path):
    from maceff_agentcad import meshprobe, qc
    from tests.test_target_contract import _box_stl
    box = meshprobe.load_mesh(_box_stl(tmp_path / "b.stl", (20.0, 10.0, 40.0)))
    t = math.radians(35)                      # tilted 35 deg: the bottom looks down 55 deg from vertical
    mesh = qc.posed(box, {"up": [math.sin(t), 0, math.cos(t)]})
    assert support_needs(mesh, limit=45.0, default=45.0) == {"on": pytest.approx(55.0, abs=1.0), "off": None}
    assert support_needs(mesh, limit=60.0, default=45.0) == {"on": None, "off": pytest.approx(55.0, abs=1.0)}
    assert support_needs(mesh, limit=60.0, default=60.0) == {"on": None, "off": None}


class _Part:
    def __init__(self, name, settings=None):
        self.name, self.settings = name, settings or {}


class _Job:
    def __init__(self, parts):
        self.parts = parts


def test_a_job_with_per_object_overrides_is_flagged_and_one_without_is_not():
    flagged = object_overrides(_Job([_Part("lid", {"support_material_threshold": 40}), _Part("peg")]), [])
    assert flagged == {"lid": {"support_material_threshold": "40"}}
    (line,) = override_warnings(flagged, "prusaslicer")
    assert "lid: support_material_threshold=40" in line and "another slicer version may ignore" in line
    assert "[slice.prusaslicer]" in line and "separate plates" in line
    assert override_warnings(object_overrides(_Job([_Part("lid"), _Part("peg")]), []), "prusaslicer") == []


def test_stage_prints_the_override_warning_from_the_written_project(tmp_path, monkeypatch, capsys, base):
    asm = tilted_plate(tmp_path, monkeypatch, capsys, [("lid", 0, None), ("peg", 0, None)])
    real = targets.JobPart

    def with_override(name, stl, **kw):
        if name == "lid":
            kw["settings"] = {"support_material_threshold": "40"}
        return real(name, stl, **kw)

    monkeypatch.setattr(targets, "JobPart", with_override)
    rc, out, err = stage(capsys, asm, base, tmp_path / "s")
    assert rc == 0, err
    (line,) = [ln for ln in out.splitlines() if "per-object overrides" in ln]
    assert line.strip().startswith("warning:") and "lid: support_material_threshold=40" in line
    assert "peg" not in line


def test_stage_without_per_object_overrides_prints_no_override_warning(tmp_path, monkeypatch, capsys, base):
    asm = tilted_plate(tmp_path, monkeypatch, capsys, [("lid", 0, None), ("peg", 0, None)])
    rc, out, err = stage(capsys, asm, base, tmp_path / "s")
    assert rc == 0 and "per-object" not in out and "warning:" not in out
