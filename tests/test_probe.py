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
    assert build123d.Solid.fillet.__qualname__.startswith("Mixin3D") and not hasattr(build123d.Solid.fillet, "__wrapped__")


# A block with 3 mm corners: a chamfer on its top can't be larger than the corners' radius
ROUNDED = ("from build123d import *\n\n"
           "def build(r=3.0, c=11.0):\n"
           "    part = Box(30, 20, 10)\n"
           "    part = fillet(part.edges().filter_by(Axis.Z), r)\n"
           "    return chamfer(part.faces().sort_by(Axis.Z)[-1].edges(), c)\n")


def _fillet(capsys, tmp_path, text, *flags):
    from tests.gcode_fixtures import run_cli
    p = tmp_path / "part.py"
    p.write_text(text)
    rc, out, err = run_cli(capsys, "probe", "fillet", p, *flags)
    assert "Traceback" not in err
    return rc, out, err


def test_probe_fillet_goes_to_the_call_that_fails_and_finds_what_it_would_take(tmp_path, capsys):
    """It looked into the first fillet and said "ok" at 1 mm, while the program asked its chamfer for 11."""
    rc, out, err = _fillet(capsys, tmp_path, ROUNDED)
    assert rc == 0 and "chamfer call 0" in out and "8 edge(s) selected, size 11.0, line 6: FAILS" in out, out + err
    assert "fillet 0 (line 5) builds, chamfer 0 (line 6) FAILS" in out
    from maceff_agentcad import probe
    res = probe.fillet_probe(tmp_path / "part.py")
    assert 2.7 < res["largest"] <= 3.0 and not res["builds"]
    res = probe.fillet_probe(tmp_path / "part.py", defines={"c": "2"})
    assert res["builds"] and (res["op"], res["index"], res["size_in_source"]) == ("fillet", 0, 3.0) and res["whole"] == {}


def test_probe_fillet_uses_the_overrides_when_the_module_code_calls_build_itself(tmp_path, capsys):
    text = ROUNDED.replace("c=11.0", "c=1.0") + "\nresult = build()\n"
    rc, out, err = _fillet(capsys, tmp_path, text, "--at", "fillet", "-D", "r=2")
    assert rc == 0 and "size 2.0, line 5: builds" in out, out + err
    rc, out, err = _fillet(capsys, tmp_path, ROUNDED + "\nresult = build()\n", "-D", "c=1")        # it fails before that
    assert rc == 0 and "size 11.0, line 6: FAILS" in out and "before -D c is used" in out, out + err


def test_probe_fillet_says_when_the_edges_only_run_into_each_other(tmp_path, capsys):
    text = ("from build123d import *\nwith BuildPart() as p:\n    Box(20, 20, 5)\n    try:\n"
            "        fillet(p.edges().filter_by(Axis.X), 4)\n    except Exception:\n        pass\nresult = p.part\n")
    rc, out, err = _fillet(capsys, tmp_path, text)                      # swallowed by the program, found all the same
    assert rc == 0 and "size 4, line 5: FAILS" in out and "each edge takes 4 alone: together they run into each other" in out
    assert "takes up to about 2.4" in out or "takes up to about 2.5" in out, out


def test_probe_fillet_names_the_pairs_that_fail_together(tmp_path, capsys, monkeypatch):
    """A slot 4 mm wide takes 3 mm at each corner, but not at both corners of its narrow end."""
    slot = ("from build123d import *\ndef build(r=3.0):\n    b = Box(40, 30, 10) - Pos(0, 11, 0) * Box(20, 4, 10)\n"
            "    return fillet(b.edges().filter_by(Axis.Z), r)\n")
    from maceff_agentcad import probe
    _, out, _ = _fillet(capsys, tmp_path, slot)
    res = probe.fillet_probe(tmp_path / "part.py")
    assert [(c["i"], c["j"], round(c["apart"], 6)) for c in res["clashes"]["pairs"]] == [(4, 5, 4.0), (6, 7, 4.0)]
    assert "    edges 4 and 5 fail as a pair: 4.000 mm apart, together they take about 1.99" in out.splitlines()
    assert "tried:" not in out

    monkeypatch.setattr(probe, "PAIRS", 1)                   # a long chain is not tried to the end, and says so
    _, out, _ = _fillet(capsys, tmp_path, slot)
    assert "    tried: the nearest 1 of 28 pairs" in out.splitlines()


@pytest.mark.parametrize("block, size, pairs, takes", [
    ("extrude(RegularPolygon(10, 6), 10)", 8.7, {(0, 3), (1, 4), (2, 5)}, 8.66),       # neighbours but one fail for the bare edge between
    ("Box(30, 20, 10) - Pos(0, 6, 0) * Cylinder(3, 10)", 1.4, 1, 0.5),                 # not the hole and the far side, 16 mm away
    ("extrude(RegularPolygon(10, 3), 10)", 5.3, set(), None)])                         # any two take it; the three don't
def test_probe_fillet_names_only_the_pairs_that_set_the_limit(tmp_path, capsys, block, size, pairs, takes):
    from maceff_agentcad import probe
    _, out, _ = _fillet(capsys, tmp_path, "from build123d import *\ndef build():\n    b = " + block +
                        f"\n    return fillet(b.faces().sort_by(Axis.Z)[-1].edges(), {size})\n")
    found = probe.fillet_probe(tmp_path / "part.py")["clashes"]["pairs"]
    if pairs == 1:                                                                     # the edges' order is the kernel's
        assert len(found) == 1 and found[0]["apart"] == pytest.approx(1.0)
    else:
        assert {(c["i"], c["j"]) for c in found} == pairs
    assert all(c["takes"] == pytest.approx(takes, abs=0.05) for c in found)
    assert ("no two of them set the limit: it takes more than two" in out) == (not found)


def test_probe_fillet_names_the_file_a_helpers_line_is_in(tmp_path, capsys):
    (tmp_path / "low_f").mkdir()
    rim = "from build123d import *\ndef {0}(b, r):\n    return fillet(b.edges().filter_by(Axis.Z), r)\n"
    (tmp_path / "beside_f.py").write_text(rim.format("rim"))
    (tmp_path / "low_f" / "lib.py").write_text(rim.format("low"))
    rc, out, err = _fillet(capsys, tmp_path, "from build123d import *\nfrom beside_f import rim\nfrom low_f.lib import low\n"
                           "def build():\n    low(Box(9, 9, 9), 1)\n    return rim(Box(10, 10, 10), 9)\n")
    below = str(Path("low_f") / "lib.py")
    assert rc == 0 and "size 9, beside_f.py line 3: FAILS" in out, out + err
    assert f"fillet 0 ({below} line 3) builds, fillet 1 (beside_f.py line 3) FAILS" in out


def test_probe_fillet_says_when_the_program_fails_after_its_calls(tmp_path, capsys):
    text = ("from build123d import *\ndef build(r=1.0):\n    b = fillet(Box(9, 9, 9).edges(), r)\n"
            "    return b - Cylinder(-3, 5)\n")
    rc, out, _ = _fillet(capsys, tmp_path, text)
    assert "size 1.0, line 3: builds" in out and "every call builds; the program fails after them: " in out
    assert "(part.py line 4: return b - Cylinder(-3, 5))" in out


def test_probe_fillet_says_when_nothing_was_selected(tmp_path, capsys):
    text = "from build123d import *\ndef build():\n    return fillet(Box(9, 9, 9).edges().filter_by(GeomType.CIRCLE), 1)\n"
    rc, out, _ = _fillet(capsys, tmp_path, text)
    assert "0 edge(s) selected" in out and "nothing was selected" in out and "carry no parent" not in out


def test_an_edge_alone_never_takes_less_than_all_of_them(tmp_path):
    from maceff_agentcad import probe
    (tmp_path / "part.py").write_text("from build123d import *\ndef build(r=14.0):\n"
                                      "    return fillet(Box(20, 20, 8).edges().filter_by(Axis.X), r)\n")
    res = probe.fillet_probe(tmp_path / "part.py")
    assert 3.5 < res["largest"] < 4 and all(row["takes"] >= res["largest"] for row in res["each"])


def test_probe_fillet_sees_a_solids_own_method_and_an_iterator_of_edges(tmp_path, capsys):
    text = ("from build123d import *\ndef build(r=6.0):\n    b = Box(20, 10, 8)\n"
            "    b = b.fillet(1.0, (e for e in b.edges().filter_by(Axis.Z)))\n"
            "    return b.fillet(radius=r, edge_list=b.edges().group_by(Axis.Z)[-1])\n")
    rc, out, err = _fillet(capsys, tmp_path, text)
    assert rc == 0 and "fillet call 1" in out and "8 edge(s) selected, size 6.0, line 5: FAILS" in out, out + err
    rc, out, err = _fillet(capsys, tmp_path, text, "-D", "r=1", "--index", "0")
    assert rc == 0 and "4 edge(s) selected, size 1.0, line 4: builds" in out, out + err


def test_probe_fillet_reads_the_corners_of_a_sketch(tmp_path, capsys):
    text = ("from build123d import *\nwith BuildPart() as p:\n    with BuildSketch() as s:\n        Rectangle(20, 6)\n"
            "        fillet(s.vertices(), 4)\n    extrude(amount=5)\nresult = p.part\n")
    rc, out, err = _fillet(capsys, tmp_path, text)
    assert rc == 0 and "4 corner(s) selected, size 4, line 5: FAILS" in out, out + err
    assert "live sketch: area 120, 1 faces, 4 edges" in out and "between sides of 6.000 and 20.000 mm" in out
    assert "takes up to about 3, of the 4 asked for" in out and "each corner takes 4 alone" in out


@pytest.mark.parametrize("flags,said", [((), "part.py line 3: b = Box(10, 10, 0))"), (("--at", "rounding"), "--at must be"),
                                        (("--radii", "1,x"), "--radii '1,x': 'x' is not a number"),
                                        (("--radii", "1,nan"), "--radii '1,nan': 'nan' is not a number"),
                                        (("--radii", "0"), "a size is more than 0")])
def test_probe_fillet_says_in_one_line_what_it_cannot_do(tmp_path, capsys, flags, said):
    rc, out, err = _fillet(capsys, tmp_path, "from build123d import *\ndef build(r=1.0):\n    b = Box(10, 10, 0)\n"
                                             "    return fillet(b.edges(), r)\n", *flags)
    assert rc in (1, 2) and out == "" and err.count("\n") == 1 and said in err, out + err


@pytest.mark.parametrize("words", [("compare", "{}", "{}"), ("probe", "inventory", "{}"), ("probe", "datums", "{}")])
def test_a_program_that_fails_is_named_by_its_line_wherever_it_is_read(tmp_path, capsys, words):
    from tests.gcode_fixtures import run_cli
    p = tmp_path / "part.py"
    p.write_text(ROUNDED)
    rc, out, err = run_cli(capsys, *(w.format(p) for w in words))
    assert rc and "Traceback" not in err and "part.py line 6: return chamfer(" in err, out + err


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
    told = probe.render_draft(res)                              # without a minimum the range alone was easily read past
    assert "undercut, it locks along this pull: 4 face(s), the worst 3:" in told and sum("UNDERCUT" in x for x in told) == 3
    assert "no draft, it drags: 4 face(s) (--min-draft DEG lists them)" in told
    # the pocket floor and the block's top and bottom are perpendicular to the pull: counted, never given a draft
    perp = [r for r in res["faces"] if r["class"] == "perpendicular"]
    assert len(perp) == 3 and all("min_deg" not in r for r in perp)


@pytest.mark.parametrize("pull,said", [("0,0,0", "not all 0"), ("1,0", "three numbers"), ("0,0,up", "'up' is not a number")])
def test_probe_draft_refuses_a_pull_that_is_no_direction(tmp_path, capsys, pull, said):
    from tests.gcode_fixtures import run_cli
    p = tmp_path / "pocket.py"
    p.write_text(POCKET)
    rc, out, err = run_cli(capsys, "probe", "draft", p, "--pull", pull)
    assert rc == 2 and out == "" and said in err and "Traceback" not in err, out + err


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
