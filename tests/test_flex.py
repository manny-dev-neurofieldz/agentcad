"""The flex probe against answers known in closed form, each check paired with a perturbed solver that must fail it.

A number from the probe is a measurement only where the same solver reproduces a known case within a stated band;
the bands asserted here are the ones the policy states."""
import json
import math

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("matplotlib")

from maceff_agentcad import flex  # noqa: E402
from tests.gcode_fixtures import run_cli  # noqa: E402

L, T, E, NU = 10.0, 1.0, 1000.0, 0.34
BEAM = [np.array([[0, -T / 2], [L, -T / 2], [L, T / 2], [0, T / 2]])]
TIP = {"box": [L - 1e-9, -1, L + 1, 1]}


def _beam_spec(h=0.05, gap=None, scales=(1.0,), iterations=40):
    d = {"section": {"plane": "XY", "grid": h, "thickness": 1.0, "nu": NU},
         "held": [{"box": [-1, -1, 1e-9, 1]}],
         "load": [{"name": "tip", "at": TIP, "force": [0, -1.0]}],
         "watch": [{"name": "tip", "at": TIP, "direction": [0, -1]}],
         "material": [{"name": "m", "E": E, "yield": 100}],
         "case": [{"name": "c", "loads": ["tip"], "scale": list(scales)}],
         "solver": {"iterations": iterations}}
    if gap is not None:
        d["gap"] = [{"name": "stop", "pad": {"segment": [[L - 0.5, -T / 2], [L, -T / 2]]}, "normal": [0, -1], "gap": gap}]
    return flex.parse_spec(d)


def _timoshenko(F=1.0):
    I = T ** 3 / 12
    G = E / (2 * (1 + NU))
    return F * L ** 3 / (3 * E * I) + F * L / (5 / 6 * G * T)


def _cantilever_ratio():
    r = flex.run("beam", _beam_spec(), polys=BEAM)["cases"]["c"]["results"][0]
    return r["watch"]["tip"]["linear_mm"] / _timoshenko()


def test_a_cantilever_bends_as_timoshenko_says_within_one_percent():
    assert _cantilever_ratio() == pytest.approx(1.0, abs=0.01)


def test_the_cantilever_check_fails_when_the_solver_is_perturbed(monkeypatch):
    real = flex._q4

    def stiffer(h, nu):
        Ke, D, Bc = real(h, nu)
        return Ke * 1.03, D, Bc
    monkeypatch.setattr(flex, "_q4", stiffer)
    assert abs(_cantilever_ratio() - 1.0) > 0.01


def test_surface_stress_reads_low_by_the_cell_average_and_no_more():
    r = flex.run("beam", _beam_spec(h=0.025), polys=BEAM)["cases"]["c"]["results"][0]
    x = r["peak_at"][0]
    surface = 1.0 * (L - x) * (T / 2) / (T ** 3 / 12) / E          # M y / I over E at the peak's station
    assert 0.9 <= r["peak_strain"] / surface <= 1.0


def test_a_beam_lands_on_its_stop_at_the_beam_formula_load_and_its_stress_stops_rising():
    g = 0.1
    Fc = g / _timoshenko()
    res = flex.run("beam", _beam_spec(gap=g, scales=(0.5 * Fc, 1.5 * Fc, 3 * Fc, 6 * Fc)), polys=BEAM)
    rows = res["cases"]["c"]["results"]
    assert rows[0]["first_gap_closes"]["at_scale"] == pytest.approx(Fc, rel=0.05)
    assert rows[0]["gaps"]["stop"]["closed_nodes"] == 0 and rows[1]["gaps"]["stop"]["closed_nodes"] > 0
    landed = [r["peak_strain"] for r in rows[1:]]
    assert max(landed) / min(landed) < 1.02                           # the stop takes the extra load
    assert all(r["settled"] for r in rows)


def _ramp_spec(start_gap=0.05, r=0.3, steps=12, travel=0.6, iterations=40):
    cx = 10.5 + (r + start_gap) * math.sqrt(2)                       # the face runs (10, -0.5) to (11, 0.5)
    return flex.parse_spec({
        "section": {"plane": "XY", "grid": 0.05, "thickness": 1.0},
        "held": [{"box": [-1, -1, 1e-9, 1]}],
        "pin": [{"name": "pin", "centre": [cx, 0.0], "r": r, "translate": [-travel, 0], "steps": steps}],
        "watch": [{"name": "ramp", "at": {"circle": [10.3, 0.2, 0.15]}, "direction": [0, 1]}],
        "material": [{"name": "m", "E": E}],
        "case": [{"name": "push", "pins": ["pin"]}],
        "solver": {"iterations": iterations}}), cx


RAMP = [np.array([[0, -0.5], [10, -0.5], [11, 0.5], [0, 0.5]])]


def test_a_rigid_pin_drives_a_45_degree_ramp_at_the_kinematic_ratio():
    spec, _ = _ramp_spec()
    rows = flex.run("ramp", spec, polys=RAMP)["cases"]["push"]["results"]
    assert all(r["settled"] for r in rows)
    past = [max(0.6 * r["fraction"] - 0.05 * math.sqrt(2), 0.0) for r in rows]
    up = [r["watch"]["ramp"]["linear_mm"] for r in rows]
    i0, i1 = 3, 6                                                     # 0.08 and 0.23 mm past contact
    assert (up[i1] - up[i0]) / (past[i1] - past[i0]) == pytest.approx(1.0, abs=0.05)
    assert rows[-1]["materials"]["m"]["pin_force_N"][1] > 0           # the pin pushes the ramp up


def test_a_run_without_a_fixed_point_is_not_settled_and_not_a_number(monkeypatch):
    monkeypatch.setattr(flex, "_pass_limit", lambda iterations, gap_pairs: iterations)    # hold it to one pass
    res = flex.run("beam", _beam_spec(gap=0.01, scales=(0.1,), iterations=1), polys=BEAM)
    row = res["cases"]["c"]["results"][0]
    assert row["settled"] is False and "iterations" in row["why"] and "peak_strain" not in row
    assert "NOT SETTLED" in "\n".join(flex.render(res))


def test_a_pin_that_ends_inside_the_part_is_a_false_state_not_a_result():
    spec, _ = _ramp_spec(start_gap=-0.6, steps=1, travel=0.0)        # the pin starts deep in the ramp
    row = flex.run("ramp", spec, polys=RAMP)["cases"]["push"]["results"][-1]
    assert row["settled"] is False and "inside" in row["why"]


@pytest.mark.parametrize("data, said", [
    ({}, "[section]"),
    ({"section": {"plane": "QQ", "thickness": 1}}, "plane"),
    ({"section": {"thickness": 1}}, "[[held]]"),
    ({"section": {"thickness": 1}, "held": [{"circle": [0, 0, 1]}], "material": [{"name": "m", "E": 1}],
      "load": [{"name": "a", "at": {"circle": [0, 0, 1]}}], "case": [{"name": "c", "loads": ["a"]}]}, "force"),
    ({"section": {"thickness": 1}, "held": [{"circle": [0, 0, 1]}], "material": [{"name": "m", "E": 1}],
      "case": [{"name": "c", "loads": ["nope"]}]}, "'nope'"),
])
def test_a_spec_entry_that_cannot_be_used_is_refused_by_name(data, said):
    with pytest.raises(flex.SpecError, match=said.replace("[", r"\[").replace("]", r"\]")):
        flex.parse_spec(data)


PROGRAM = '''from build123d import *

def build(length=10.0):
    return Pos(length / 2, 0, 0) * Box(length, 1.0, 2.0)
'''
SPEC = '''[section]
plane = "XY"
grid = 0.1
thickness = 2.0

[[held]]
box = [-1, -1, 0.0, 1]

[[load]]
name = "tip"
at = {box = [9.99, -1, 11, 1]}
force = [0, -1.0]

[[gap]]
name = "stop"
pad = {segment = [[9.5, -0.5], [10, -0.5]]}
normal = [0, -1]
gap = 0.05

[[material]]
name = "PETG"
E = 2000
yield = 50

[[case]]
name = "push"
loads = ["tip"]
scale = [0.02, 0.5]
'''


def test_the_command_cuts_a_program_and_reports_a_landed_stop(tmp_path, capsys):
    pytest.importorskip("build123d")
    (tmp_path / "arm.py").write_text(PROGRAM)
    (tmp_path / "flex.toml").write_text(SPEC)
    rc, out, err = run_cli(capsys, "probe", "flex", tmp_path / "arm.py", "--spec", tmp_path / "flex.toml", "--json",
                           "--png", tmp_path / "png")
    assert rc == 0, (out, err)
    rows = json.loads(out)["cases"]["push"]["results"]
    assert rows[0]["gaps"]["stop"]["closed_nodes"] == 0 and rows[1]["gaps"]["stop"]["closed_nodes"] > 0
    assert len(list((tmp_path / "png").glob("*.png"))) == 2
    rc, out, err = run_cli(capsys, "probe", "flex", tmp_path / "arm.py", "--spec", tmp_path / "flex.toml", "--case", "x")
    assert rc == 2 and "--case" in err


def test_without_the_extra_the_command_refuses_by_name(tmp_path, capsys, monkeypatch):
    def missing():
        raise flex.FlexUnavailable('the flex probe needs scipy and matplotlib (scipy is not installed): '
                                   'pip install "maceff-agentcad[flex]"')
    monkeypatch.setattr(flex, "_deps", missing)
    (tmp_path / "flex.toml").write_text(SPEC)
    rc, out, err = run_cli(capsys, "probe", "flex", tmp_path / "arm.py", "--spec", tmp_path / "flex.toml")
    assert rc == 2 and "maceff-agentcad[flex]" in err


def test_a_named_peak_reads_the_strain_inside_its_region_only():
    spec = flex.parse_spec({
        "section": {"plane": "XY", "grid": 0.05, "thickness": 1.0, "nu": NU},
        "held": [{"box": [-1, -1, 1e-9, 1]}],
        "load": [{"name": "tip", "at": TIP, "force": [0, -1.0]}],
        "peak": [{"name": "outer half", "in": {"box": [5, -1, 11, 1]}}, {"name": "root", "in": {"ring": [0, 0, 0, 2]}}],
        "material": [{"name": "m", "E": E}], "case": [{"name": "c", "loads": ["tip"]}]})
    r = flex.run("beam", spec, polys=BEAM)["cases"]["c"]["results"][0]
    outer, root = r["peaks"]["outer half"], r["peaks"]["root"]
    assert 5 <= outer["at"][0] <= 5.2 and root["strain"] > 1.5 * outer["strain"]   # bending falls along the beam
    assert outer["stress_MPa"] == pytest.approx(outer["strain"] * E, rel=1e-6)
    with pytest.raises(flex.SpecError, match="no cell"):
        flex.run("beam", flex.parse_spec({**{"section": {"plane": "XY", "grid": 0.05, "thickness": 1.0}},
                                          "held": [{"box": [-1, -1, 1e-9, 1]}], "load": [{"name": "tip", "at": TIP, "force": [0, -1]}],
                                          "peak": [{"name": "away", "in": {"circle": [50, 50, 1]}}],
                                          "material": [{"name": "m", "E": E}], "case": [{"name": "c", "loads": ["tip"]}]}), polys=BEAM)


_BASE = {"section": {"thickness": 1}, "held": [{"circle": [0, 0, 1]}], "material": [{"name": "m", "E": 1}],
         "load": [{"name": "a", "at": {"circle": [0, 0, 1]}, "force": [0, 1]}], "case": [{"name": "c", "loads": ["a"]}]}


def _with(**tables):
    d = {k: v for k, v in _BASE.items()}
    d.update(tables)
    return d


@pytest.mark.parametrize("data, said", [
    (_with(section={"thickness": 1, "grid": 0}), "grid"),
    (_with(section={"thickness": "thin"}), "thickness"),
    (_with(held=[{"circle": [0, 0]}]), "circle"),
    (_with(held=[{"ring": [0, 0, 1]}]), "ring"),
    (_with(held=[{"box": [0, 0, 1]}]), "box"),
    (_with(held=[{"segment": [[0, 0]]}]), "segment"),
    (_with(held=[{"segment": [[0, 0], [1]]}]), "segment"),
    (_with(held=[{"blob": 1}]), "names circle, ring, box or segment"),
    (_with(held=["x"]), "a region is a table"),
    (_with(load=[{"at": {"circle": [0, 0, 1]}, "force": [0, 1]}]), "needs a name"),
    (_with(load=[{"name": "a", "at": {"circle": [0, 0, 1]}, "force": [0, 1], "travel": [0, 1]}]), "one of them"),
    (_with(gap=[{"name": "g", "pad": {"circle": [0, 0, 1]}, "normal": [0, 0], "gap": 1}]), "not zero"),
    (_with(gap=[{"name": "g", "pad": {"circle": [0, 0, 1]}, "normal": [0, 1], "gap": -1}]), "0 or more"),
    (_with(gap=[{"pad": {"circle": [0, 0, 1]}, "normal": [0, 1], "gap": 1}]), "needs a name"),
    (_with(pin=[{"name": "p", "centre": [0, 0], "r": 1}]), "path"),
    (_with(pin=[{"name": "p", "centre": [0, 0], "r": 1, "translate": [1, 0], "steps": 0}]), "at least 1"),
    (_with(pin=[{"centre": [0, 0], "r": 1}]), "needs a name"),
    (_with(watch=[{"name": "w", "at": {"circle": [0, 0, 1]}, "direction": [0, 0]}]), "not zero"),
    (_with(watch=[{"at": {"circle": [0, 0, 1]}}]), "needs a name"),
    (_with(peak=[{"in": {"circle": [0, 0, 1]}}]), "needs a name"),
    (_with(material=[{"name": "m"}]), "E (MPa)"),
    (_with(material=[]), "at least one"),
    (_with(case=[{"name": "c"}]), "names no load and no pin"),
    (_with(case=[{"loads": ["a"]}]), "needs a name"),
    (_with(case=[]), "at least one"),
    (_with(case=[{"name": "c", "loads": ["a"], "gaps": ["nope"]}]), "'nope'"),
])
def test_every_spec_table_refuses_an_entry_it_cannot_use_by_name(data, said):
    with pytest.raises(flex.SpecError, match=said.replace("(", r"\(").replace(")", r"\)")):
        flex.parse_spec(data)


def test_a_spec_file_that_is_missing_or_not_toml_is_refused_by_name(tmp_path):
    with pytest.raises(flex.SpecError, match="--spec"):
        flex.load_spec(tmp_path / "none.toml")
    (tmp_path / "bad.toml").write_text("[section\n")
    with pytest.raises(flex.SpecError, match="not TOML"):
        flex.load_spec(tmp_path / "bad.toml")


def test_a_rotating_pin_reports_a_torque_and_a_radial_watch_both_measures():
    spec = flex.parse_spec({
        "section": {"plane": "XY", "grid": 0.1, "thickness": 1.0}, "held": [{"box": [-1, -1, 1e-9, 1]}],
        "pin": [{"name": "p", "centre": [5.0, 0.85], "r": 0.3, "rotate": {"about": [5.0, 3.0], "deg": -6}, "steps": 3}],
        "watch": [{"name": "w", "at": {"circle": [5, 0.4, 0.2]}, "radial_about": [0, 10], "clear": 0.01}],
        "peak": [{"name": "root", "in": {"box": [0, -1, 1, 1]}}],
        "material": [{"name": "m", "E": E, "yield": 50}], "case": [{"name": "turn", "pins": ["p"], "text": "a turning pin"}]})
    res = flex.run("beam", spec, polys=BEAM)
    rows = res["cases"]["turn"]["results"]
    last = rows[-1]
    assert last["settled"] and "torque_Nm" in last["materials"]["m"]
    w = last["watch"]["w"]
    assert set(w) >= {"linear_mm", "model_error_mm", "displaced_at", "verdict"}
    text = "\n".join(flex.render(res))
    assert "torque" in text and "a turning pin" in text and "step 3" in text


# --- review of the flex probe: a settled result must be right, and NOT SETTLED must mean the model could not say ---

# a beam over a post on one body: base column, floor, and a post under the tip 0.5 mm below the beam
J = [np.array([[-1, -2.5], [L, -2.5], [L, -1.0], [L - 0.5, -1.0], [L - 0.5, -2.0], [0, -2.0], [0, -0.5],
               [L, -0.5], [L, 0.5], [-1, 0.5]])]


def _j_spec(gap, h=0.1):
    return flex.parse_spec({
        "section": {"plane": "XY", "grid": h, "thickness": 1.0, "nu": NU},
        "held": [{"box": [-2, -3, 1e-9, 1]}, {"box": [-2, -3, L + 1, -0.99]}],
        "load": [{"name": "tip", "at": TIP, "force": [0, -1.0]}],
        "gap": [{"name": "post", "pad": {"segment": [[L - 0.5, -0.5], [L, -0.5]]},
                 "stop": {"segment": [[L - 0.5, -1.0], [L, -1.0]]}, "normal": [0, -1], "gap": gap}],
        "material": [{"name": "m", "E": E}], "case": [{"name": "c", "loads": ["tip"], "scale": [0.05]}]})


def test_a_gap_the_geometry_does_not_have_is_refused_naming_both_values():
    rows = flex.run("j", _j_spec(0.5), polys=J)["cases"]["c"]["results"]
    assert rows[0]["settled"]
    for wrong in (0.7, 0.3):
        with pytest.raises(flex.SpecError, match=r"\[\[gap\]\] post.*%g.*0\.5" % wrong):
            flex.run("j", _j_spec(wrong), polys=J)


def test_a_contact_that_only_shrinks_is_given_the_passes_it_needs():
    """A 20 mm beam's whole underside as a pad over the ground 0.05 mm below (the reviewer's case): the first pass
    closes the whole pad and each pass after frees a few nodes from the root; contact ends near the tip only."""
    L2 = 20.0
    beam = [np.array([[0, -0.5], [L2, -0.5], [L2, 0.5], [0, 0.5]])]
    tip = {"box": [L2 - 1e-9, -1, L2 + 1, 1]}
    spec = flex.parse_spec({
        "section": {"plane": "XY", "grid": 0.1, "thickness": 1.0, "nu": NU}, "held": [{"box": [-1, -1, 1e-9, 1]}],
        "load": [{"name": "tip", "at": tip, "force": [0, -1.0]}],
        "watch": [{"name": "tip", "at": tip, "direction": [0, -1]}],
        "gap": [{"name": "floor", "pad": {"segment": [[0.5, -0.5], [L2, -0.5]]}, "normal": [0, -1], "gap": 0.05}],
        "material": [{"name": "m", "E": 2000}], "case": [{"name": "c", "loads": ["tip"], "scale": [0.1, 1.0]}]})
    rows = flex.run("beam", spec, polys=beam)["cases"]["c"]["results"]
    for r in rows:
        assert r["settled"], r.get("why")
        assert 0 < r["gaps"]["floor"]["closed_nodes"] < 20
        assert r["watch"]["tip"]["linear_mm"] == pytest.approx(0.05, abs=0.005)


def test_a_radial_watch_is_linear_and_says_how_large_its_error_is():
    spec = flex.parse_spec({
        "section": {"plane": "XY", "grid": 0.1, "thickness": 1.0, "nu": NU}, "held": [{"box": [-1, -1, 1e-9, 1]}],
        "load": [{"name": "tip", "at": TIP, "force": [0, -1.0]}],
        "watch": [{"name": "r", "at": TIP, "radial_about": [0, 0], "clear": 0.01},
                  {"name": "far", "at": TIP, "radial_about": [0, 0], "clear": -2.0}],
        "material": [{"name": "m", "E": E}], "case": [{"name": "c", "loads": ["tip"], "scale": [0.25]}]})
    r = flex.run("beam", spec, polys=BEAM)["cases"]["c"]["results"][0]
    w = r["watch"]["r"]
    d = 0.25 * _timoshenko()                                   # about 1 mm down at the tip
    assert "by_displaced_position_mm" not in w
    assert w["model_error_mm"] == pytest.approx(d ** 2 / L, rel=0.1)
    assert len(w["displaced_at"]) == 2
    assert w["verdict"] == "WITHIN THE MODEL'S ERROR"         # 0.01 out is inside the d^2/L a linear model cannot see
    assert r["watch"]["far"]["verdict"] == "NOT CLEAR"        # 2 mm in is far past it


def test_peak_stress_says_how_low_its_grid_reads_it_and_gives_the_yield_fraction_with_that_margin():
    r = flex.run("beam", _beam_spec(h=0.05), polys=BEAM)["cases"]["c"]["results"][0]
    assert r["peak_cells_half_thickness"] == pytest.approx(10, abs=1)
    assert r["peak_reads_low"] == pytest.approx(0.1, abs=0.02)
    assert r["of_yield_upper"] > r["of_yield"]
    assert "reads low" in "\n".join(flex.render({**_wrap(r)}))


def _wrap(row):
    return {"source": "beam", "plane": "XY", "offset": 0, "cells": 1, "grid_mm": 0.05, "area_mm2": 1,
            "section_area_mm2": None, "islands_dropped_cells": 0, "limits": "", "cases": {"c": {"text": "", "gap_pairs": {}, "results": [row]}}}


def test_a_landed_stop_reports_its_reaction():
    g = 0.1
    Fc = g / _timoshenko()
    rows = flex.run("beam", _beam_spec(gap=g, scales=(3 * Fc,)), polys=BEAM)["cases"]["c"]["results"]
    assert rows[0]["gaps"]["stop"]["reaction_N"] == pytest.approx(2 * Fc, rel=0.03)    # the load past closing


def test_the_example_builder_builds_the_snap_arm_program_not_its_flex_spec():
    import importlib.util
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location("build_examples", root / "examples" / "build_examples.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.pick_source(root / "examples" / "snap_arm").name == "snap_arm.py"
