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


def tilted_plate(tmp_path, monkeypatch, capsys, parts, name="asm"):
    """A finalized assembly of 20 x 10 x 40 box parts, each (name, tilt_deg, [qc.limits] overhang or None). A
    box tilted by t degrees about y has a bottom face turned down 90 - t degrees from vertical."""
    monkeypatch.setattr(cli, "_engine_for", lambda name, cfg: FakeBoxEngine())
    parent = tmp_path / "designs" / name
    parent.mkdir(parents=True)
    (parent / "maceff-agentcad.toml").write_text(
        f'[project]\nname = "{name}"\nengine = "fake"\nparts = ["parts/*"]\n[output]\nbase_dir = "{tmp_path}"\n'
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
    assert "lid: support_material_threshold=40" in line and "drops it without saying so" in line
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


# --- the binding angle, the key's own convention, and what a failed read-back says -------------------------

def faces(*specs):
    """A stub mesh of flat faces high above the bed, each (area_mm2, deg from vertical turned down)."""
    import numpy as np
    tri = []
    for area, deg in specs:
        a, c = math.radians(deg), 2.0 * area
        L = math.sqrt(c)
        tri.append([[0, 0, 100], [L, 0, 100], [0, -c * math.sin(a) / L, 100 - c * math.cos(a) / L]])
    tri = np.array(tri, dtype=float)

    class Stub:
        pass
    m = Stub()
    m.tri, m.orient, m.lo = tri, 1, np.array([0.0, 0.0, 0.0])
    return m


def test_the_lowest_over_limit_angle_with_real_area_binds_not_the_median():
    a = support_needs(faces((100, 50), (150, 80)), limit=45.0, default=45.0)
    assert a["on"] == pytest.approx(50.0, abs=0.5)                       # a larger 80 deg face does not hide it
    table = support_needs(faces((300, 50), (1600, 90)), limit=45.0, default=45.0)
    assert table["on"] == pytest.approx(50.0, abs=0.5)                   # a table underside does not swamp it
    b = support_needs(faces((300, 46), (100, 58)), limit=60.0, default=45.0)
    assert b["off"] == pytest.approx(58.0, abs=0.5)                      # the steepest in-band face with real area
    assert support_needs(faces((1, 50), (200, 80)), limit=45.0, default=45.0)["on"] == pytest.approx(80.0, abs=0.5)


def test_the_conflict_is_printed_in_the_keys_own_convention_with_the_value_to_set():
    (line,) = support_conflicts([("hex", {"on": None, "off": 55.0}), ("bracket", {"on": 50.0, "off": None})])
    assert "40 deg from horizontal" in line and "35 deg from horizontal" in line   # 90 - 50, 90 - 55
    assert "measured from horizontal" in line and "support_material_threshold" in line
    assert "above 40" in line and "at most 35" in line


def test_a_per_object_threshold_is_the_fix_so_the_support_conflict_is_not_repeated(tmp_path, monkeypatch, capsys, base):
    asm = tilted_plate(tmp_path, monkeypatch, capsys, [("arm", 35, 60), ("lug", 40, None)])
    real = targets.JobPart

    def with_override(name, stl, **kw):
        if name == "lug":
            kw["settings"] = {"support_material_threshold": "60"}
        return real(name, stl, **kw)

    monkeypatch.setattr(targets, "JobPart", with_override)
    rc, out, err = stage(capsys, asm, base, tmp_path / "s")
    assert rc == 0 and "warning: support threshold" not in out and "per-object overrides" in out


def test_a_project_that_cannot_be_read_back_says_so_on_stderr_and_a_reader_bug_is_not_swallowed(tmp_path, monkeypatch):
    bad = tmp_path / "broken.3mf"
    bad.write_bytes(b"not a zip")
    notes = []
    assert object_overrides(_Job([_Part("lid", {"layer_height": "0.1"})]), [bad], notes=notes) == {
        "lid": {"layer_height": "0.1"}}
    assert len(notes) == 1 and "broken.3mf" in notes[0] and "could not be read back" in notes[0]
    from maceff_agentcad.targets import prusaslicer_3mf as p3
    monkeypatch.setattr(p3, "read_model_config", lambda path: (_ for _ in ()).throw(RuntimeError("bug")))
    good = tmp_path / "x.3mf"
    good.write_bytes(b"")
    with pytest.raises(RuntimeError):
        object_overrides(_Job([]), [good], notes=[])


def test_a_printer_without_an_overhang_default_says_the_support_check_was_skipped():
    from maceff_agentcad import stagecheck
    assert "skipped" in stagecheck.skipped_note("Formlabs")


# --- a grid engine's mesh, a per-object threshold that concerns one pair, an advisory that fails -----------------

CONE = ('from voxelcad import Cylinder\n\n\ndef build():\n'
        '    return Cylinder(h=8.4, r1=0.5, r2=10.0)        # a cone on its tip: its flank looks down 50 deg\n')


def mixed_plate(tmp_path, monkeypatch, capsys, cone_limit=None):
    """An assembly of a fake box arm (35 deg tilt, [qc.limits] max_overhang_deg 60) and a voxelcad cone."""
    real = cli._engine_for
    monkeypatch.setattr(cli, "_engine_for",
                        lambda name, cfg: FakeBoxEngine() if cfg.engine == "fake" else real(name, cfg))
    parent = tmp_path / "designs" / "asm"
    parent.mkdir(parents=True)
    (parent / "maceff-agentcad.toml").write_text(
        f'[project]\nname = "asm"\nengine = "fake"\nparts = ["parts/*"]\n[output]\nbase_dir = "{tmp_path}"\n'
        'sub_dir = "designs"\n' + SMALL_PRINTER + '[qc]\nprinter = "synth"\n')
    arm = parent / "parts" / "arm"
    cone = parent / "parts" / "cone"
    up = f"[{math.sin(math.radians(35)):.6f}, 0, {math.cos(math.radians(35)):.6f}]"
    for folder, engine, extra in ((arm, "fake", f"[qc]\npose = {{ up = {up} }}\n[qc.limits]\nmax_overhang_deg = 60\n"),
                                  (cone, "voxelcad", "[engine.voxelcad]\nvoxel_size = 0.15\nmc_stride = 1\n")):
        folder.mkdir(parents=True)
        (folder / "maceff-agentcad.toml").write_text(
            f'[project]\nname = "{folder.name}"\nengine = "{engine}"\n[output]\nbase_dir = "{parent}"\n'
            f'sub_dir = "parts"\ndefault_views = ["iso"]\n{extra}')
    (arm / "arm.fake").write_text("volume = 10\nsize = 20, 10, 40\n")
    (cone / "cone.py").write_text(CONE)
    for folder, src in ((arm, "arm.fake"), (cone, "cone.py")):
        for argv in (["session", "start", str(folder)], ["session", "iterate", str(folder), str(folder / src)],
                     ["session", "finalize", str(folder)]):
            cli.main(argv)
    capsys.readouterr()
    return parent


@pytest.mark.skipif("voxelcad" not in __import__("maceff_agentcad.engines", fromlist=["x"]).list_engines()
                    or not __import__("maceff_agentcad.engines", fromlist=["x"]).get_engine("voxelcad").available(),
                    reason="voxelcad backend not available")
def test_a_grid_engines_mesh_is_not_read_for_support_and_the_note_says_why(tmp_path, monkeypatch, capsys, base):
    asm = mixed_plate(tmp_path, monkeypatch, capsys)
    rc, out, err = stage(capsys, asm, base, tmp_path / "s")
    assert rc == 0, err
    assert "warning: support threshold" not in out         # the marching-cubes scatter would put the cone at the limit
    (note,) = [ln for ln in out.splitlines() if "support threshold check skipped for cone" in ln]
    assert "voxelcad" in note and "scatter" in note


def three_part_plate(tmp_path, monkeypatch, capsys):
    return tilted_plate(tmp_path, monkeypatch, capsys, [("arm", 35, 60), ("lug", 40, None), ("cube", 0, None)])


def test_a_per_object_threshold_silences_only_the_pair_it_concerns(tmp_path, monkeypatch, capsys, base):
    asm = three_part_plate(tmp_path, monkeypatch, capsys)
    real = targets.JobPart

    def with_override(name, stl, **kw):
        if name == "cube":
            kw["settings"] = {"support_material_threshold": "60"}
        return real(name, stl, **kw)

    monkeypatch.setattr(targets, "JobPart", with_override)
    rc, out, err = stage(capsys, asm, base, tmp_path / "s")
    assert rc == 0, err
    assert "warning: support threshold: lug needs support" in out      # the cube's override is not the lug's fix


def test_an_advisory_that_fails_is_said_on_stderr_and_keeps_the_files_and_the_exit_status(tmp_path, monkeypatch, capsys, base):
    from maceff_agentcad import stagecheck
    asm = tilted_plate(tmp_path, monkeypatch, capsys, [("arm", 35, 60), ("lug", 40, None)])

    def boom(*a, **k):
        raise ValueError("bad instances_count")

    monkeypatch.setattr(stagecheck, "object_overrides", boom)
    rc, out, err = stage(capsys, asm, base, tmp_path / "s")
    assert rc == 0 and (tmp_path / "s" / "asm.3mf").is_file()
    assert "staged asm" in out and "warning check failed: bad instances_count" in err


def test_a_parts_own_settings_the_plate_does_not_carry_are_named(tmp_path, monkeypatch, capsys, base):
    asm = tilted_plate(tmp_path, monkeypatch, capsys, [("arm", 0, None), ("lug", 0, None)])
    toml = asm / "maceff-agentcad.toml"
    toml.write_text(toml.read_text() + "[print]\nlayer_height = 0.2\n")
    toml = asm / "parts" / "arm" / "maceff-agentcad.toml"
    toml.write_text(toml.read_text() + "[print]\nlayer_height = 0.2\ninfill_percent = 60\n[slice]\nperimeters = 5\n")
    rc, out, err = stage(capsys, asm, base, tmp_path / "s")
    assert rc == 0, err
    (note,) = [ln for ln in out.splitlines() if "settings of its own" in ln]
    assert "arm states" in note and "[print] infill_percent = 60" in note and "[slice] perimeters" in note
    assert "layer_height" not in note                        # the assembly says the same


def test_gcode_of_an_earlier_project_beside_a_new_one_is_named(tmp_path, monkeypatch, capsys, base):
    asm = tilted_plate(tmp_path, monkeypatch, capsys, [("arm", 0, None)])
    rc, out, err = stage(capsys, asm, base, tmp_path / "s")
    assert rc == 0 and "before this stage" not in out, err
    (tmp_path / "s" / "asm.gcode").write_text("G1 X1\n")
    rc, out, err = stage(capsys, asm, base, tmp_path / "s")
    assert rc == 0 and "asm.gcode was there before this stage" in out, err
