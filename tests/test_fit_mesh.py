"""fit with a mesh on either side, and compare's point-to-triangle deviation.

A box in a slot is posed three ways (STEP/STEP, STEP/STL, STL/STL): the verdict and the clearance agree within the
tessellation tolerance, a seeded 0.2 mm interference is found in each, and an open mesh is refused by name.
"""
import json
from pathlib import Path

import pytest

from maceff_agentcad import cli

b3d = pytest.importorskip("build123d")

TOL = 0.05           # mm: the agreement asked of a mesh side

BLOCK = ("from build123d import *\n\ndef build():\n"
         "    return Box(30, 30, 10) - Box(11, 6.4, 12)\n")      # a through slot, 6.4 wide (y)
KEY = "from build123d import *\n\ndef build(w=6.0):\n    return Box(10, w, 4)\n"


def _stl(program: Path, out: Path, **defines) -> Path:
    from maceff_agentcad.probe import load_shape
    b3d.export_stl(load_shape(program, {k: str(v) for k, v in defines.items()}), str(out))
    return out


def _step(program: Path, out: Path) -> Path:
    from maceff_agentcad.probe import load_shape
    b3d.export_step(load_shape(program), str(out))
    return out


@pytest.fixture
def parts(tmp_path):
    block, key = tmp_path / "block.py", tmp_path / "key.py"
    block.write_text(BLOCK)
    key.write_text(KEY)
    return {"block.step": _step(block, tmp_path / "block.step"), "key.step": _step(key, tmp_path / "key.step"),
            "block.stl": _stl(block, tmp_path / "block.stl"), "key.stl": _stl(key, tmp_path / "key.stl"),
            "block.py": block, "key.py": key, "dir": tmp_path}


COMBOS = [("block.step", "key.step"), ("block.step", "key.stl"), ("block.stl", "key.step"), ("block.stl", "key.stl")]


@pytest.mark.parametrize("a,b", COMBOS)
def test_a_key_in_its_slot_reads_the_same_whatever_side_is_a_mesh(parts, a, b):
    from maceff_agentcad import fit
    res = fit.fit(parts[a], parts[b], windows={"gap": [-5, -3.3, -2, 5, 3.3, 2]})
    assert res["interference_mm3"] == pytest.approx(0.0, abs=TOL)
    assert res["clearance_mm"] == pytest.approx(0.2, abs=TOL)
    assert res["windows"]["gap"]["min_mm"] == pytest.approx(0.2, abs=TOL)
    mesh_sides = {s for s, n in (("a", a), ("b", b)) if n.endswith(".stl")}
    assert set(res.get("mesh_sides", {})) == mesh_sides
    assert res["interference_estimated"] is bool(mesh_sides)


@pytest.mark.parametrize("a,b", COMBOS)
def test_a_seeded_interference_is_found_with_its_resolution_stated(parts, a, b):
    from maceff_agentcad import fit
    res = fit.fit(parts[a], parts[b], offset=(0, 0.4, 0))       # the key's +y face 0.2 mm into the slot wall
    exact = 0.2 * 10 * 4
    assert res["interference_mm3"] > 0
    if a.endswith(".stl") or b.endswith(".stl"):
        assert res["interference_estimated"] is True
        assert res["interference_spacing_mm"] > 0
        assert abs(res["interference_mm3"] - exact) <= res["interference_uncertainty_mm3"] + 0.25 * exact
    else:
        assert res["interference_mm3"] == pytest.approx(exact, rel=1e-3)
    assert res["clearance_mm"] == pytest.approx(0.0, abs=TOL)


def test_an_open_mesh_is_refused_by_name_before_anything_is_measured(parts, capsys):
    stl = parts["dir"] / "open.stl"
    data = parts["key.stl"].read_bytes()
    import struct
    n = struct.unpack_from("<I", data, 80)[0]
    stl.write_bytes(data[:80] + struct.pack("<I", n - 1) + data[84:84 + 50 * (n - 1)])      # one facet dropped
    with pytest.raises(SystemExit) as e:
        cli.main(["fit", str(parts["block.step"]), str(stl)])
    assert e.value.code == 2
    err = capsys.readouterr().err
    assert "open.stl" in err and "open" in err and "edge" in err
    assert "interference" not in capsys.readouterr().out


def test_the_cli_prints_an_estimate_as_an_estimate_and_the_record_says_which_side_was_a_mesh(parts, capsys):
    out = parts["dir"] / "out"
    with pytest.raises(SystemExit) as e:
        cli.main(["fit", str(parts["block.step"]), str(parts["key.stl"]), "--offset", "0,0.4,0", "-o", str(out)])
    assert e.value.code == 1                                   # the seeded overlap fails the fit
    text = capsys.readouterr().out
    assert "estimated" in text.lower() and "~" in text
    rec = json.loads((out / "fit.json").read_text())
    assert rec["mesh_sides"]["b"]["mean_edge_mm"] > 0 and "a" not in rec["mesh_sides"]
    assert rec["interference_estimated"] is True


def test_the_insertion_sweep_and_map_pose_a_mesh_as_they_pose_a_shape(parts):
    from maceff_agentcad import fit, mates
    swept = fit.fit(parts["block.step"], parts["key.stl"], offset=(0, 0, 0), sweep_axis="z", sweep_travel=8.0,
                    sweep_steps=2, contact_mm=None)
    assert [r["offset_mm"] for r in swept["insertion"]] == [8.0, 4.0, 0.0]
    assert all(r["interference_mm3"] == pytest.approx(0.0, abs=TOL) for r in swept["insertion"])
    moved = fit.fit(parts["block.step"], parts["key.stl"], transform=mates.map_transform("z", 0.0, (0, 0.4, 0)))
    offset = fit.fit(parts["block.step"], parts["key.stl"], offset=(0, 0.4, 0))
    assert moved["interference_mm3"] == pytest.approx(offset["interference_mm3"])
    assert moved["interference_mm3"] > 0


# --- compare ----------------------------------------------------------------------------------------

PLATE = ("from build123d import *\n\ndef build(dx=0.0):\n"
         "    p = Box(100, 60, 4)\n"
         "    for x in (-25, 25):\n"
         "        p -= Pos(x + dx, 0, 0) * Cylinder(12, 6)\n"
         "    return p\n")


def test_compare_measures_point_to_triangle_so_moved_holes_read_their_shift_not_the_vertex_spacing(tmp_path, capsys):
    src = tmp_path / "plate.py"
    src.write_text(PLATE)
    out = tmp_path / "cmp"
    cli.main(["compare", str(src), str(src), "-D", "dx=0.2", "-o", str(out)])
    text = capsys.readouterr().out
    res = json.loads((out / "compare.json").read_text())
    new = res["deviation_surface"]
    for way in ("candidate_to_original", "original_to_candidate"):
        assert new[way]["max"] == pytest.approx(0.2, abs=0.02)
        assert new[way]["n"] > 1000
        assert new[way]["max"] < 0.23
    old = res["deviation"]["candidate_to_original"]                  # the vertex numbers stay under their old keys
    assert {"p50", "p95", "max", "rms", "worst5"} <= set(old)
    assert "point-to-triangle" in text
    # on a flat face the old number is the vertex spacing: a plate against itself, same sampling, reads it too
    same = tmp_path / "same"
    cli.main(["compare", str(src), str(src), "-o", str(same)])
    twin = json.loads((same / "compare.json").read_text())
    assert twin["deviation_surface"]["candidate_to_original"]["max"] == pytest.approx(0.0, abs=1e-6)


def test_compare_reads_a_mesh_candidate_by_the_same_instrument(tmp_path):
    from maceff_agentcad import probe
    src = tmp_path / "plate.py"
    src.write_text(PLATE)
    from maceff_agentcad.probe import load_shape
    stl = tmp_path / "plate.stl"                       # the candidate faceted much finer than the original is sampled
    b3d.export_stl(load_shape(src, {"dx": "0.2"}), str(stl), tolerance=0.002, angular_tolerance=0.02)
    res = probe.compare(src, stl)
    assert res["deviation_surface"]["candidate_to_original"]["max"] == pytest.approx(0.2, abs=0.03)
    # nearest-vertex reads the original's vertex spacing on top of the shift: the old number overstates it
    assert res["deviation"]["candidate_to_original"]["p95"] > 0.28


def _cap_case(tmp_path):
    """A cylinder r=10 and a turned block that clips a curved sliver of its wall: exact volume from the B-rep."""
    sphere = b3d.Cylinder(10, 30)
    block = b3d.Pos(13.2, 1.3, 2.0) * b3d.Rot(0, 0, 17) * b3d.Box(8.0, 9.0, 11.0)   # reaches about 1 mm into the wall
    exact = float((sphere & block).volume)
    sa, sb = tmp_path / "sphere.stl", tmp_path / "block.stl"
    b3d.export_stl(sphere, str(sa))
    b3d.export_stl(block, str(sb))
    return sa, sb, exact


def test_the_mesh_estimate_bounds_its_own_error_tightly(tmp_path):
    """The overlap is exact along z (intervals per column), so the bound is only the XY outline's: it must contain
    the exact overlap and be a small part of it. Before (lattice with refinement, 6 M points): 51.593 +/- 4.990
    for the exact 51.563, 4.6 s; now 51.417 +/- 0.859 (the 0.146 gap is the STL's own facets), 2 s."""
    from maceff_agentcad import fit
    sa, sb, exact = _cap_case(tmp_path)
    a, b = fit.MeshPart.load(sa), fit.MeshPart.load(sb)
    est = fit.estimate_interference(a, b)
    assert abs(est["mm3"] - exact) <= est["uncertainty_mm3"]          # a bound that holds, not a cosmetic one
    assert est["uncertainty_mm3"] <= 0.02 * exact                     # about 0.017 * exact; was 0.097
    assert est["uncertainty_mm3"] <= 4.99 / 5
    coarse = fit.estimate_interference(a, b, 300_000)                 # fewer columns: a looser bound that still holds
    assert abs(coarse["mm3"] - exact) <= coarse["uncertainty_mm3"] and coarse["uncertainty_mm3"] > est["uncertainty_mm3"]
    assert est["refine_levels"] == 0 and est["refined_spacing_mm"] == est["spacing_mm"] < coarse["spacing_mm"]


def _tilted_boxes(tmp_path):
    a = b3d.Box(20, 20, 20)
    b = b3d.Pos(3, 2, 8) * b3d.Rot(3, 0, 0) * b3d.Box(12, 12, 12)       # turned 3 deg, 2 mm into a's top face
    sa, sb = tmp_path / "ta.stl", tmp_path / "tb.stl"
    b3d.export_stl(a, str(sa))
    b3d.export_stl(b, str(sb))
    return sa, sb, float((a & b).volume)


def test_the_column_bound_holds_on_known_volumes_through_stl(tmp_path):
    """Exact B-rep volumes, both sides read through STL: a tilted box in a box, and the edge pressed 1 mm into a
    face (and 0.01 mm, which the old lattice could not see at all: it read 0 for the exact 0.001)."""
    from maceff_agentcad import fit
    # (case, the largest bound as a part of the exact volume): measured 0.0021, 0.011 and 1.3
    cases = [(_tilted_boxes(tmp_path), 0.005), (_edge_into_face(tmp_path, 1.0), 0.03), (_edge_into_face(tmp_path, 0.01), 2.0)]
    for (sa, sb, exact), part in cases:
        e = fit.estimate_interference(fit.MeshPart.load(sa), fit.MeshPart.load(sb))
        assert e["mm3"] > 0 and abs(e["mm3"] - exact) <= e["uncertainty_mm3"]
        assert e["uncertainty_mm3"] <= part * exact and e["columns_unreadable"] == 0


def _edge_into_face(tmp_path, depth, turn=0.0):
    """A cube turned 45 deg about x, its lower edge pressed `depth` mm into the top face of another cube: the
    overlap is a thin wedge, 10 * depth^2 mm^3, read through STL as fit reads a mesh. With ``turn`` the cube is
    then turned about z, so the wedge runs across the face on a diagonal and its box is not thin."""
    a = b3d.Box(10, 10, 10)
    c = b3d.Rot(0, 0, turn) * b3d.Rot(45, 0, 0) * b3d.Box(10, 10, 10)
    c = b3d.Pos(0, 0, 5 - depth - c.bounding_box().min.Z) * c
    sa, sb = tmp_path / "a.stl", tmp_path / f"b{depth}.stl"
    b3d.export_stl(a, str(sa))
    b3d.export_stl(c, str(sb))
    return sa, sb, float((a & c).volume)


def _blind(monkeypatch):
    """The estimator as if its columns missed the overlap: its own result with the volume and bound set to zero.
    The rule under test is the caller's (no volume, but surfaces closer than the spacing is not zero), so it is
    tested on a real near-contact pair without depending on where the columns happen to fall."""
    from maceff_agentcad import fit
    real = fit.estimate_interference

    def blind(a, b, *args, **kw):
        e = real(a, b, *args, **kw)
        e.update(mm3=0.0, uncertainty_mm3=0.0)
        return e
    monkeypatch.setattr(fit, "estimate_interference", blind)


def test_an_overlap_thinner_than_the_columns_is_unresolved_not_zero(tmp_path, monkeypatch):
    from maceff_agentcad import fit
    _blind(monkeypatch)
    sa, sb, exact = _edge_into_face(tmp_path, 0.01)
    assert exact > 0
    res = fit.fit(sa, sb)
    assert res["interference_mm3"] is None and res["interference_unresolved"] is True
    assert res["interference_estimate_mm3"] == 0.0 and "spacing" in res["interference_note"]
    assert fit.overall_verdict(res) == "unmeasured"


def test_an_overlap_the_lattice_resolves_and_a_real_gap_stay_measured(tmp_path):
    from maceff_agentcad import fit
    sa, sb, exact = _edge_into_face(tmp_path, 1.0)
    res = fit.fit(sa, sb)
    assert not res.get("interference_unresolved") and abs(res["interference_mm3"] - exact) <= res["interference_uncertainty_mm3"]
    sa, sb, exact = _edge_into_face(tmp_path, -0.5)                  # half a millimetre apart
    res = fit.fit(sa, sb)
    assert exact == 0 and res["interference_mm3"] == 0.0 and not res.get("interference_unresolved")
    assert fit.overall_verdict(res) == "measured"


def test_the_cli_says_an_unresolved_interference_is_unresolved(tmp_path, capsys, monkeypatch):
    _blind(monkeypatch)
    sa, sb, _ = _edge_into_face(tmp_path, 0.01)
    cli.main(["fit", str(sa), str(sb)])
    out = capsys.readouterr().out
    assert "UNRESOLVED" in out and "interference ~0 " not in out


def test_a_sweep_row_with_an_overlap_thinner_than_its_lattice_is_unresolved(tmp_path, capsys, monkeypatch):
    from maceff_agentcad import fit
    _blind(monkeypatch)
    sa, sb, exact = _edge_into_face(tmp_path, 0.01)
    a, b = fit.MeshPart.load(sa), fit.MeshPart.load(sb)
    rows = fit.insertion_sweep(a, b, "z", travel=1.0, steps=2)         # 1 and 0.5 mm out, then in place
    out, last = rows[:-1], rows[-1]
    assert all(r["interference_mm3"] == 0.0 and not r.get("unresolved") for r in out)   # boxes apart: no overlap
    assert last["offset_mm"] == 0 and last["interference_mm3"] is None and last["unresolved"] is True
    assert last["estimate_mm3"] == 0.0
    cli.main(["fit", str(sa), str(sb), "--sweep", "z", "--travel", "1", "--sweep-steps", "2"])
    printed = capsys.readouterr().out
    assert "insertion at 0 mm out: interference UNRESOLVED" in printed
