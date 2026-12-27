"""RECOVER and COMPARE on small exact shapes: section loops, the arc fit,
cylinder axes, and the loop-count gate proved in both polarities.
"""

import json
from pathlib import Path

import pytest

from maceff_agentcad.engines import get_engine, list_engines

pytestmark = pytest.mark.skipif("build123d" not in list_engines() or not get_engine("build123d").available(),
                                reason="build123d backend not available")

PLATE = (
    "from build123d import *\n"
    "\n"
    "def build(holes=2, d=4.0):\n"
    "    p = Box(40, 20, 6)\n"
    "    for i in range(holes):\n"
    "        p -= Pos(-10 + 20 * i / max(holes - 1, 1), 0, 0) * Cylinder(d / 2, 10)\n"
    "    return p\n"
)


@pytest.fixture
def plate(tmp_path) -> Path:
    p = tmp_path / "plate.py"
    p.write_text(PLATE)
    return p


def test_section_loops_count_the_outline_and_the_holes(plate):
    from maceff_agentcad import probe
    shape = probe.load_shape(plate)
    plane, coord = probe.parse_plane("z=mid", shape)
    loops = probe.section_loops(shape, plane)
    assert coord == pytest.approx(0.0, abs=1e-6)
    assert loops[0]["total_on_plane"] == 3            # outline + two holes
    kinds = sorted(e["type"] for e in loops[0]["edges"])
    assert kinds == ["line"] * 4
    hole = loops[-1]
    assert all(e["type"] == "circle" for e in hole["edges"])
    assert hole["edges"][0]["radius"] == pytest.approx(2.0, abs=1e-6)


def test_the_cap_is_printed_and_recorded_never_silent(plate, capsys):
    from maceff_agentcad import probe
    shape = probe.load_shape(plate)
    plane, _ = probe.parse_plane("z=0", shape)
    loops = probe.section_loops(shape, plane, max_loops=1)
    assert len(loops) == 1 and loops[0]["total_on_plane"] == 3
    assert "cap max_loops=1 applied: 3 loops" in capsys.readouterr().err


def test_inventory_reports_cylinder_axes_not_centroids(plate):
    from maceff_agentcad import probe
    inv = probe.inventory(probe.load_shape(plate))
    cyl = [c for c in inv["cylinders"] if c["type"] == "cylinder"]
    assert len(cyl) == 2
    for c in cyl:
        assert abs(c["axis_direction"][2]) == pytest.approx(1.0, abs=1e-6)
        assert c["axis_origin"][1] == pytest.approx(0.0, abs=1e-6)
    assert inv["face_census"]["cylinder"] == 2


def test_circle_fit_recovers_a_polylined_arc():
    import math
    from maceff_agentcad import probe
    pts = [[3 + 5 * math.cos(a), -2 + 5 * math.sin(a), 0.0] for a in [i * 2 * math.pi / 40 for i in range(40)]]
    fit = probe.fit_circle(pts)
    assert fit["radius"] == pytest.approx(5.0, abs=1e-6)
    assert fit["center"][0] == pytest.approx(3.0, abs=1e-6) and fit["rms"] < 1e-9


def test_loop_gate_is_red_on_a_missing_hole_and_green_on_the_same_part(plate, tmp_path):
    from maceff_agentcad import probe
    same = probe.compare(plate, plate, planes=["z=mid"], out_dir=tmp_path / "cmp")
    assert same["gate"] is True and same["planes"][0]["equal"]
    assert same["deviation"]["candidate_to_original"]["max"] == pytest.approx(0.0, abs=1e-9)
    assert (tmp_path / "cmp" / "overlay_z_mid.png").exists()
    one_hole = probe.compare(plate, plate, planes=["z=mid"], defines={"holes": "1"})
    assert one_hole["gate"] is False
    assert (one_hole["planes"][0]["loops_original"], one_hole["planes"][0]["loops_candidate"]) == (3, 2)
    assert one_hole["deviation"]["original_to_candidate"]["max"] > 1.0


def test_loops_json_round_trips(plate, tmp_path):
    from maceff_agentcad import probe
    shape = probe.load_shape(plate)
    plane, coord = probe.parse_plane("z=mid", shape)
    data = {"source": str(plate), "planes": [{"plane": "z=mid", "coordinate": coord,
                                              "loops": probe.section_loops(shape, plane)}]}
    path = probe.write_json(data, tmp_path / "loops.json")
    back = json.loads(path.read_text())
    assert back["planes"][0]["loops"][0]["edges"][0]["type"] == "line"
    assert len(back["planes"][0]["loops"]) == 3


# --- probe fillet ---------------------------------------------------------------

FILLET_BOX = "from build123d import *\n\npart = Box(20, 20, 20)\nmodel = fillet(part.edges().filter_by(Axis.Z), 1.0)\n"
FILLET_STEP = ("from build123d import *\n\n"
               "part = Box(20, 20, 10) + Pos(0, 5, 5.05) * Box(20, 10, 0.1)   # a 0.1 mm step on half the top\n"
               "model = fillet(part.edges().filter_by(Axis.X).filter_by(lambda e: e.center().Z > 4.9), 1.0)\n")
TWO_CALLS = ("from build123d import *\n\n"
             "part = Box(20, 20, 20)\n"
             "part = fillet(part.edges().filter_by(Axis.Z), 1.0)\n"
             "model = chamfer(part.edges().filter_by(Axis.X), 0.5)\n"
             "model = fillet(model.edges().filter_by(Axis.Y), 0.3)\n")


def test_probe_fillet_on_a_box_takes_every_radius(tmp_path):
    from maceff_agentcad import probe
    p = tmp_path / "box.py"
    p.write_text(FILLET_BOX)
    res = probe.fillet_probe(p, radii=(2.0, 1.0, 0.5))
    assert res["n_selected"] == 4 and res["size_in_source"] == 1.0
    assert res["live_part"]["volume"] == pytest.approx(8000.0)   # the part BEFORE the fillet
    assert all(v == "ok" for v in res["whole"].values())
    assert all(row["takes"] == 2.0 for row in res["each"])
    assert res["steps"] == [] and not any(e["short"] for e in res["chain"])
    assert res["watertight"] and res["watertight"]["ok"]
    lines = probe.render_fillet_probe(res)
    assert any("whole selection at 2.0: ok" in line for line in lines)


def test_probe_fillet_across_a_step_refuses_and_names_the_step(tmp_path):
    from maceff_agentcad import probe
    p = tmp_path / "step.py"
    p.write_text(FILLET_STEP)
    res = probe.fillet_probe(p, radii=(1.0, 0.25))
    assert res["whole"]["1.0"] != "ok"                            # the chain will not take the radius
    assert res["steps"] and all(s["length"] == pytest.approx(0.1, abs=1e-6) for s in res["steps"])
    assert any(s["touches"] for s in res["steps"])                  # and the step names the edges it touches
    assert any(row["takes"] is not None for row in res["each"])     # the edges away from the step do take it
    assert any("STEP 0.100 mm" in line for line in probe.render_fillet_probe(res))


def test_probe_fillet_captures_the_call_by_index_and_leaves_build123d_intact(tmp_path):
    import build123d
    from maceff_agentcad import probe
    real = build123d.fillet
    p = tmp_path / "two.py"
    p.write_text(TWO_CALLS)
    first = probe.capture_call(p, "fillet", 0)
    second = probe.capture_call(p, "fillet", 1)
    cham = probe.capture_call(p, "chamfer", 0)
    assert (first.size, second.size, cham.size) == (1.0, 0.3, 0.5)
    assert len(first.objects) == 4 and len(second.objects) > 4     # the second call sees a chamfered part
    with pytest.raises(LookupError):
        probe.capture_call(p, "fillet", 2)
    assert build123d.fillet is real                                 # restored after every run


def test_probe_fillet_on_a_program_with_fewer_calls_is_refused_with_the_count_not_a_traceback(tmp_path, capsys):
    from tests.gcode_fixtures import run_cli
    p = tmp_path / "two.py"
    p.write_text(TWO_CALLS)
    rc, out, err = run_cli(capsys, "probe", "fillet", p, "--index", "2")
    assert rc == 2 and out == ""
    assert "no fillet call number 2 (saw 2)" in err and "Traceback" not in err and "--index counts from 0" in err


# --- probe draft ---------------------------------------------------------------------------------

POCKET = ("from build123d import *\n\n"
          "def build(angle=0.0):\n"
          "    part = Box(40, 30, 20) - Pos(0, 0, 6) * Box(20, 12, 8)\n"
          "    if angle == 0.0:\n"
          "        return part\n"
          "    sides = part.faces().filter_by(lambda f: abs(f.normal_at().Z) < 1e-6 and 1.9 < f.center().Z < 9.9\n"
          "                                   and abs(f.center().X) < 10.5 and abs(f.center().Y) < 6.5)\n"
          "    return draft(sides, Plane.XY.offset(10), angle)\n")


def _pocket_sides(res):
    return [r for r in res["faces"] if r["class"] == "side" and abs(r["center"][0]) < 10.6 and abs(r["center"][1]) < 6.6
            and 1.9 < r["center"][2] < 10.1]


def test_probe_draft_controls_read_zero_and_the_drafted_angle(tmp_path):
    """The instrument first: an undrafted pocket reads exactly 0 and a +2 draft exactly +2 on every wall."""
    from maceff_agentcad import probe
    p = tmp_path / "pocket.py"
    p.write_text(POCKET)
    flat = probe.draft_analysis(probe.load_shape(p))
    walls = _pocket_sides(flat)
    assert len(walls) == 4 and all(abs(r["min_deg"]) < 1e-6 and abs(r["max_deg"]) < 1e-6 for r in walls)
    drafted = probe.draft_analysis(probe.load_shape(p, {"angle": "2.0"}))
    walls = _pocket_sides(drafted)
    assert len(walls) == 4 and all(abs(r["min_deg"] - 2.0) < 1e-6 and abs(r["max_deg"] - 2.0) < 1e-6 for r in walls)
    assert not [r for r in probe.draft_failures(drafted, 1.0) if r in walls]


def test_probe_draft_flags_an_undercut_and_does_not_judge_faces_along_the_pull(tmp_path):
    from maceff_agentcad import probe
    p = tmp_path / "pocket.py"
    p.write_text(POCKET)
    res = probe.draft_analysis(probe.load_shape(p, {"angle": "-2.0"}))
    walls = _pocket_sides(res)
    assert all(abs(r["min_deg"] + 2.0) < 1e-6 for r in walls)
    bad = probe.draft_failures(res, 1.0)
    assert all(r in bad for r in walls)
    assert any("UNDERCUT" in line for line in probe.render_draft(res, 1.0))
    # the pocket floor and the block's top and bottom are perpendicular to the pull: counted, never given a draft
    perp = [r for r in res["faces"] if r["class"] == "perpendicular"]
    assert len(perp) == 3 and all("min_deg" not in r for r in perp)


@pytest.mark.parametrize("program", ["from build123d import *\nimport sys\npart = Box(5, 5, 5)\nsys.exit(0)\n",
                                     "from build123d import *\nimport sys\ndef build(w=5):\n    sys.exit()\n"])
def test_a_program_that_exits_does_not_end_the_probe_in_silence(tmp_path, program):
    from maceff_agentcad import probe
    p = tmp_path / "ends.py"
    p.write_text(program)
    with pytest.raises(RuntimeError, match="ended itself"):
        probe.load_shape(p)


def test_two_programs_in_one_process_read_the_files_beside_them(tmp_path, monkeypatch):
    """The engine runs a program in its own folder; so does a probe, and part B does not get part A's module."""
    from maceff_agentcad import probe
    monkeypatch.chdir(tmp_path)
    volumes = []
    for name, width in (("a", 4), ("b", 9)):
        folder = tmp_path / name
        folder.mkdir()
        (folder / "dims.py").write_text(f"WIDTH = {width}\n")
        (folder / "depth.txt").write_text("2")
        (folder / "part.py").write_text("from build123d import *\nfrom dims import WIDTH\n"
                                        "def build(h=1):\n    return Box(WIDTH, float(open('depth.txt').read()), h)\n")
        volumes.append(probe.load_shape(Path(name) / "part.py").volume)
    assert volumes == pytest.approx([8.0, 18.0])


def test_only_the_programs_own_modules_are_forgotten(tmp_path, monkeypatch):
    """With Python, or this package, below the program's folder (all in a home folder), their modules stay loaded."""
    import sys

    from maceff_agentcad.engines import build123d_worker as worker
    home = tmp_path.resolve()
    monkeypatch.setattr(sys, "prefix", str(home / "env"))
    monkeypatch.setattr(sys, "base_prefix", str(home / "miniforge"))
    monkeypatch.setattr(worker, "__file__", str(home / "src" / "maceff_agentcad" / "engines" / "build123d_worker.py"))

    def own(path, folder=home):
        return worker._own_module(str(home / path), str(folder))

    assert own("dims.py") and own("lib/dims.py")
    assert not own("miniforge/lib/python3.12/colorsys.py") and not own("env/lib/wave.py")
    assert not own("src/maceff_agentcad/annotate.py") and not own("../elsewhere/dims.py")
    assert own("env/parts/dims.py", home / "env" / "parts"), "a program kept inside the environment has its own files"
