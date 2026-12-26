"""Faults that readers of the code found on 2026-12-24, each with the small part or file that showed it."""
import math

import numpy as np
import pytest

from maceff_agentcad import meshprobe, qc
from maceff_agentcad.config import ProjectConfig
from maceff_agentcad.gcode import check, supports
from maceff_agentcad.gcode.model import GCodeModel, Layer, Path, parse, summary
from tests.test_qc_measure import _report, _stl

b3d = pytest.importorskip("build123d")


def box(x, y, z, at=(0, 0, 0)):
    return b3d.Pos(*at) * b3d.Box(x, y, z)


def drill(r, length, at=(0, 0, 0), about=(0, 0, 0)):
    return b3d.Pos(*at) * b3d.Rot(*about) * b3d.Cylinder(r, length)


def bores(shape):
    from maceff_agentcad.census import _cylinders
    return [c for c in _cylinders(shape) if c["kind"] == "bore"]


# --- census -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("apart", [5, 8, 22])
def test_one_hole_through_two_lugs_is_one_whole_bore(apart):
    lugs = box(12, 12, 5, (0, 0, apart)) + box(12, 12, 5, (0, 0, -apart)) + box(4, 12, 2 * apart + 5, (8, 0, 0))
    (bore,) = bores(lugs - drill(3, 100))
    assert bore["arc_deg"] == 360.0
    assert bore["length"] == pytest.approx(2 * apart + 5)


def test_a_hole_across_a_round_bar_is_whole():
    (bore,) = bores(b3d.Cylinder(10, 40) - drill(3, 60, about=(90, 0, 0)))
    assert bore["arc_deg"] == 360.0


def test_holes_drilled_from_opposite_faces_span_the_part():
    from maceff_agentcad.census import _cylinders
    block = box(20, 20, 20) - box(30, 12, 10)
    up = b3d.Solid.make_cylinder(3, 5, b3d.Plane((0, 0, 5), z_dir=(0, 0, 1)))
    down = b3d.Solid.make_cylinder(3, 5, b3d.Plane((0, 0, -5), z_dir=(0, 0, -1)))
    (bore,) = [c for c in _cylinders(block - up - down) if c["kind"] == "bore" and c["radius"] == 3]
    ends = sorted([bore["axis_point"][2], bore["axis_point"][2] + bore["axis_direction"][2] * bore["length"]])
    assert ends == pytest.approx([-10, 10])


def test_a_half_round_seat_keeps_its_arc():
    (seat,) = bores(box(20, 20, 10) - drill(4, 40, (0, 10, 0)))
    assert seat["arc_deg"] == pytest.approx(180, abs=0.1)


def test_a_block_on_a_face_is_no_window():
    from maceff_agentcad.census import _windows
    assert _windows(box(40, 40, 4) + box(10, 8, 6, (0, 0, 5))) == []
    assert len(_windows(box(40, 40, 4) - box(10, 8, 6))) == 1
    (pocket,) = _windows(box(40, 40, 4) - box(10, 8, 2, (0, 0, 1)))
    assert pocket["depth"] == pytest.approx(2)


def test_a_member_that_clears_the_part_shares_no_volume():
    from maceff_agentcad.census import _common
    said = []
    assert _common(box(10, 10, 10), box(2, 2, 2, (20, 0, 0)), said) == 0.0
    assert said == []


# --- fit and compare ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("slid", [0, 1, 1.37])
def test_a_window_reads_the_gap_and_not_the_distance_of_its_samples(slid):
    from maceff_agentcad.fit import window_clearances
    plate, key = box(500, 300, 10, (0, 0, -5)), box(20, 20, 10, (slid, 0, 5.05))
    got = window_clearances(plate, key, {"w": (-15, -15, -1, 15, 15, 1)})["w"]
    assert got["min_mm"] == pytest.approx(0.05, abs=1e-3)


def test_a_window_doesnt_read_a_surface_outside_it():
    from maceff_agentcad.fit import window_clearances
    a = box(10, 10, 10)
    b = box(10, 10, 1, (0, 0, 6)) + box(1, 10, 20, (6, 0, 0)) + box(2, 10, 1, (5.5, 0, 6))
    assert window_clearances(a, b, {"top": (-4, -4, 4, 2, 4, 6)})["top"]["min_mm"] == pytest.approx(0.5, abs=1e-3)


def test_compare_reads_a_straight_edge_between_its_ends():
    from maceff_agentcad.probe import _window_distance, section_loops
    plane = b3d.Plane.XY
    whole = section_loops(box(100, 40, 10), plane)
    read = lambda other, window: _window_distance(whole, section_loops(other, plane), "z=0", window)
    notched = box(100, 40, 10) - box(10, 8, 20, (0, 20, 0))
    assert read(notched, (-20, 10, 20, 25))["max"] == pytest.approx(4, abs=0.05)
    moved = box(100, 43, 10)
    got = read(moved, (-20, 15, 20, 25))
    assert (got["p95"], got["max"]) == pytest.approx((1.5, 1.5), abs=1e-6)
    same = read(box(100, 40, 10), (-20, 15, 20, 25))
    assert same["max"] == pytest.approx(0, abs=1e-9)


# --- printability -------------------------------------------------------------------------------------------

def ring(d, n=48):
    a = np.arange(n) * 2 * math.pi / n
    return np.stack([d / 2 * np.cos(a), d / 2 * np.sin(a)], axis=1)


@pytest.mark.parametrize("d", [0.8, 0.5, 0.3, 0.1])
def test_a_pin_thinner_than_the_corner_rule_is_still_read(d):
    _, widths = qc.in_layer_widths([ring(d)], 0.2, corner=0.9)
    assert np.median(widths) == pytest.approx(d, rel=0.02)


def test_a_square_corner_isnt_read_as_a_thin_wall():
    square = np.array([[0, 0], [10, 0], [10, 10], [0, 10.0]])
    _, widths = qc.in_layer_widths([square], 0.2, corner=0.9)
    assert widths.min() == pytest.approx(10)


def judged(tmp_path, shape, records=None, **table):
    report = _report(_stl(tmp_path, "part", shape), **table) if records is None else qc.run(
        ProjectConfig(name="p"), _stl(tmp_path, "part", shape), qc.QCSettings.from_table({"printer": "mk4", **table}), annotations=records)
    return [f["rule"] for f in report["findings"] if f["severity"] != "ok"], report


def test_a_rule_turned_off_is_listed_and_hides_no_other(tmp_path):
    fin = box(20, 20, 2) + box(0.4, 12, 10, (0, 0, 6))
    rules, report = judged(tmp_path, fin, severity={"min_feature": "off"})
    assert "min_wall" in rules and "min_feature" not in rules
    off = dict.fromkeys(("min_feature", "min_wall", "max_overhang", "max_bridge"), "off")
    listed = judged(tmp_path, fin, severity=off)[1]["not_measured"]
    assert set(off) <= set(listed) and "turned off" in listed["min_wall"]


def test_a_wall_beside_a_declared_flexure_is_still_judged(tmp_path):
    part = box(30, 20, 2, (0, 0, 1)) + box(10, 0.5, 10, (-5, 0, 7)) + box(10, 0.7, 10, (5, 0, 7))
    flexure = {"type": "feature", "kind": "flexure", "name": "hinge", "box": [-10, -1, 2, -0.2, 1, 12],
               "limits": {"min_wall_mm": 0.45, "min_feature_mm": 0.4}, "file": "part.py", "line": 3}
    rules, report = judged(tmp_path, part, [flexure])
    assert [r for r in rules if r in qc.WALL_RULES] == ["min_wall"]
    (wall,) = [f for f in report["findings"] if f["rule"] == "min_wall"]
    assert "joins 'hinge' and lies outside the box" in str(wall)


def test_a_features_stricter_wall_holds_beside_a_thinner_wall(tmp_path):
    part = box(30, 20, 2, (0, 0, 1)) + box(10, 1.5, 10, (-5, 0, 7)) + box(10, 2, 10, (5, 0, 7))
    rib = {"type": "feature", "kind": "rib", "name": "rib", "box": [0.2, -2, 2, 10, 2, 12], "limits": {"min_wall_mm": 3},
           "file": "part.py", "line": 3}
    _, report = judged(tmp_path, part, [rib])
    assert [f["feature"] for f in report["findings"] if f["rule"] == "min_wall"] == ["rib"]


def test_a_ledge_beside_a_post_is_no_bridge():
    ledge = box(4, 10, 20, (-2, 0, 10)) + box(8, 10, 2, (4, 0, 19))
    held = lambda shape: qc.measure_bridges(posed_mesh(shape))["bridges"]
    assert held(ledge + box(4, 10, 20, (11, 0, 10))) == []                   # 1 mm of air between them
    assert len(held(ledge + box(4, 10, 20, (10, 0, 10)))) == 1               # joined: a bridge


@pytest.mark.parametrize("turned", [0, 20, 45])
def test_a_square_ceiling_spans_the_same_however_it_lies(turned):
    pocket = b3d.Rot(0, 0, turned) * (box(20, 20, 10) - box(8, 8, 10, (0, 0, -2)))
    (bridge,) = qc.measure_bridges(posed_mesh(pocket))["bridges"]
    assert bridge["span_mm"] == pytest.approx(8, abs=0.01)


@pytest.mark.parametrize("wide", [100, 260])
def test_a_thin_sloped_roof_is_a_floor_on_a_large_part_too(wide):
    roof = b3d.Rot(30, 0, 0) * box(wide, wide, 0.6)
    floors = qc.measure_floors(posed_mesh(roof), 0.9)["regions"]
    assert floors and floors[0]["thickness_mm"] == pytest.approx(0.6 / math.cos(math.radians(30)), abs=0.01)


def posed_mesh(shape):
    import tempfile
    from pathlib import Path as File
    with tempfile.TemporaryDirectory() as t:
        return qc.posed(meshprobe.load_mesh(_stl(File(t), "part", shape)), None)


def test_the_spin_that_fits_counts_from_the_one_it_has():
    from maceff_agentcad import printers
    corners = np.array([[x, y, z] for x in (0, 100) for y in (0, 240) for z in (0, 10)], dtype=float)
    mk4 = printers.get("mk4")
    assert "spin_deg = 180" in qc.check_build_volume(corners[:, [1, 0, 2]], mk4, {"up": [0, 0, 1], "spin_deg": 90}).fix


def test_a_hollow_part_is_one_body(tmp_path):
    from maceff_agentcad.meshmeasure import measure_stl
    hollow = box(20, 20, 20) - box(10, 10, 10)
    assert measure_stl(_stl(tmp_path, "hollow", hollow))["counts"]["solids"] == 1
    assert measure_stl(_stl(tmp_path, "two", hollow + box(5, 5, 5, (30, 0, 0))))["counts"]["solids"] == 2


# --- meshes and print files ---------------------------------------------------------------------------------

@pytest.mark.parametrize("top", [0.3, 0.7, 4.7, 4.8, 12.1])
def test_a_mesh_cut_at_its_own_top_has_a_loop(top, tmp_path):
    path = tmp_path / "plate.stl"
    b3d.export_stl(box(20, 20, top, (0, 0, top / 2)), str(path))
    (loop,) = meshprobe.plane_loops(meshprobe.load_mesh(path), 2, top)
    assert loop["length"] == pytest.approx(80, abs=1e-3)


@pytest.mark.parametrize("label", [None, "part"])
def test_supports_are_found_with_and_without_object_labels(label):
    line = [(0.0, 0.0), (10.0, 0.0)]
    path = lambda layer, feature, obj: Path(layer, 0.2 * (layer + 1), obj, feature, 0.45, line, 1.0, 10.0)
    model = GCodeModel(paths=[path(0, "Support material", None), path(1, "Perimeter", label), path(0, "Skirt/Brim", None)],
                       layers=[Layer(0, 0.2, 0.2), Layer(1, 0.4, 0.2)], objects={}, filament_net=3,
                       final_retraction=0, features_known=True)
    (band,) = supports.find_contacts(model)
    assert band.object == label


@pytest.mark.parametrize("found, want, same", [
    ("270,215", "270,240", False), ("270,215", [270, 215], True), ("270,215", [270, 240], False), ("215,215", 215, True),
    ("215,300", 215, False), ("50", "50%", False), ("50%", 50, False), ("0.2", 0.2, True)])
def test_every_extruders_value_and_the_percent_sign_count(found, want, same):
    assert check._same("temperature", found, want) is same
    for share in ("fill_density", "raft_first_layer_density", "ironing_flowrate", "wipe_tower_extra_spacing"):
        assert check._same(share, "15%", 15) and not check._same(share, "15%", 16)


def test_a_range_holds_for_every_extruder():
    (f,) = check.check({"bed_temperature": "100,40"}, {"bed_temperature": {"min": 90, "max": 110}}, "job.toml")
    assert f.severity == "warning"


def layers(tops, comment=""):
    out = ["M83", "G92 E0"]
    for z in tops:
        out += [comment.format(z=z), f"G1 Z{z} F6000", ";TYPE:Perimeter", "G1 X0 Y0 F6000", "G1 X10 Y0 E1 F600"]
    return "\n".join([*out, "G1 Z200 F60", "G4 S30"])


def test_layers_without_layer_comments_are_told_by_height():
    model = parse(layers([0.2, 0.4, 0.6]))
    assert [L.z for L in model.layers] == [0.2, 0.4, 0.6]


def test_parking_the_head_is_no_part_of_the_last_layer():
    times = [L.time_est for L in parse(layers([0.2, 0.4, 0.6])).layers]
    assert 0.8 * times[-2] < times[-1] <= times[-2]


def test_the_top_is_the_highest_layer_of_parts_printed_one_by_one():
    assert summary(parse(layers([0.2, 0.4, 0.6, 0.2, 0.4])))["top_z"] == 0.6


def test_contact_area_counts_the_layer_that_touches():
    line = [(0.0, 0.0), (20.0, 0.0)]
    model = GCodeModel(layers=[Layer(i, 0.2 * (i + 1), 0.2) for i in range(6)], objects={}, filament_net=6, final_retraction=0,
                       features_known=True, paths=[Path(i, 0.2 * (i + 1), "part" if i == 5 else None, "Perimeter" if i == 5
                                                        else "Support material", 0.45, line, 1.0, 20.0) for i in range(6)])
    (band,) = supports.find_contacts(model)
    assert band.area_mm2 == pytest.approx(9, rel=0.1) and band.layers == (4, 4)


def test_a_pocket_is_a_cavity_however_the_part_lies():
    pv = pytest.importorskip("pyvista")
    cube = lambda *size: pv.Cube(center=(0, 0, 0), x_length=size[0], y_length=size[1], z_length=size[2]).triangulate()
    walls = cube(20, 20, 20).merge(cube(10, 10, 18.5))
    turned = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], dtype=float)
    lying = walls.transform(np.vstack([np.column_stack([turned, [0, 0, 0]]), [0, 0, 0, 1]]), inplace=False)
    point = turned @ [0, 0, 9]
    assert supports.enclosure([0, 0, 9], walls) == "cavity"
    assert supports.enclosure(point, lying, axes=turned.T) == "cavity"



FORK = [np.array([(-2, 0), (20, 0), (20, 1), (0, 1), (0, 1.5), (20, 1.5), (20, 3), (-2, 3)], dtype=float)]     # 0.5 between


def bend(gap=0.5, pad=(9, 0.9, 11, 1.1), watch=(19, -0.1, 21, 1.1), also_held=()):
    from maceff_agentcad import flex
    spec = {"section": {"plane": "XY", "grid": 0.1, "thickness": 5}, "held": [{"box": [-3, -1, -0.5, 4]}, *also_held],
            "load": [{"name": "tip", "at": {"box": [19, -0.1, 21, 0.5]}, "force": [0, 1]}],
            "gap": [{"name": "stop", "pad": {"box": list(pad)}, "stop": {"box": [9, 1.4, 11, 1.6]}, "gap": gap, "normal": [0, 1]}],
            "watch": [{"name": "end", "at": {"box": list(watch)}, "direction": [0, 1]}],
            "material": [{"name": "m", "E": 2000}], "case": [{"name": "c", "loads": ["tip"]}]}
    return flex.run("fork", flex.parse_spec(spec), polys=FORK)


@pytest.mark.parametrize("wrong, says", [
    ({"gap": 0.8}, "the spec says 0.8 mm"), ({"gap": 0.1}, "the spec says 0.1 mm"), ({"gap": 5.0}, "the spec says 5 mm"),
    ({"pad": (50, 50, 51, 51)}, "stop.pad"), ({"watch": (50, 50, 51, 51)}, "watch.* end"), ({"also_held": [{"box": [50, 50, 51, 51]}]}, "held.* 2")])
def test_a_stop_that_isnt_where_the_spec_says_is_refused(wrong, says):
    from maceff_agentcad.flex import SpecError
    pytest.importorskip("scipy")
    assert bend()["cases"]["c"]["gap_pairs"]["stop"] > 0
    with pytest.raises(SpecError, match=says):
        bend(**wrong)


SUPPORTED = "\n".join(["M83", ";LAYER_CHANGE", ";Z:0.2", ";HEIGHT:0.2", ";TYPE:Support material", ";WIDTH:0.45", "G1 X0 Y0 F6000",
                       "G1 X1 Y0 E1", ";LAYER_CHANGE", ";Z:0.4", ";HEIGHT:0.2", ";TYPE:Perimeter", "G1 X0 Y0 F6000", "G1 X9 Y0 E1", ""])


def test_contacts_that_are_hidden_or_unknown_are_not_called_none(tmp_path, capsys):
    from tests.gcode_fixtures import run_cli
    file = tmp_path / "a.gcode"
    file.write_text(SUPPORTED)
    _, out, _ = run_cli(capsys, "gcode", "supports", str(file))
    assert "1 contact band(s) under 1 mm2" in out and "no support touches" not in out
    file.write_text("\n".join(l for l in SUPPORTED.split("\n") if ";TYPE" not in l))
    assert "isn't known" in run_cli(capsys, "gcode", "supports", str(file))[1]
    assert "supports: unknown" in run_cli(capsys, "gcode", "summary", str(file))[1]


@pytest.mark.parametrize("command", ["summary", "decode"])
def test_a_missing_or_damaged_file_is_said_in_a_line(command, tmp_path, capsys):
    import gzip
    from tests.gcode_fixtures import run_cli
    cut = tmp_path / "cut.gcode.gz"
    cut.write_bytes(gzip.compress(SUPPORTED.encode())[:-12])
    for path in (cut, tmp_path / "none.gcode"):
        rc, _, err = run_cli(capsys, "gcode", command, str(path))
        assert rc == 1 and err.startswith("Error: ") and path.name in err


def test_a_flag_of_the_printer_check_is_0_or_1():
    from maceff_agentcad.gcode import m862
    read = m862.parse("M862.1 P0.4 A2 F5")
    assert (read.abrasive, read.high_flow) == (None, None) and "0 or 1" in read.unread[0]


def test_a_full_circle_counts():
    model = parse("M83\nG1 Z0.2 F600\nG1 X10 Y0 E1\nG2 X10 Y0 I-5 J0 E3")
    assert sum(p.filament for p in model.paths) == pytest.approx(4)
    assert model.paths[0].length == pytest.approx(10 + 10 * math.pi, rel=0.01)


def test_a_mesh_with_triangles_facing_both_ways_is_refused(tmp_path):
    import struct
    from maceff_agentcad.fit import MeshPart
    path = _stl(tmp_path, "cube", box(10, 10, 10))
    data = bytearray(path.read_bytes())
    MeshPart.load(path)
    one, two = (slice(84 + 12 + k * 12, 84 + 24 + k * 12) for k in (0, 1))          # the first facet, turned round
    data[one], data[two] = data[two], data[one]
    assert struct.unpack_from("<I", data, 80)[0] == 12
    path.write_bytes(data)
    with pytest.raises(ValueError, match="face the wrong way"):
        MeshPart.load(path)


def _bodies(path, *cubes):
    """A binary STL of cubes: (centre, half size, inside out)."""
    import struct
    import numpy as np
    corners = np.array([(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)], dtype=float)
    faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    rows = b""
    for centre, half, turned in cubes:
        v = corners * half + np.array(centre)
        for a, b, c, d in faces:
            for tri in ((a, b, c), (a, c, d)):
                rows += struct.pack("<12fH", 0, 0, 0, *v[list(tri[::-1] if turned else tri)].reshape(-1), 0)
    path.write_bytes(b"\0" * 80 + struct.pack("<I", 12 * len(cubes)) + rows)
    return path


@pytest.mark.parametrize("turned", [False, True], ids=["as drawn", "every triangle turned"])
def test_a_body_that_is_inside_out_among_others_is_refused(tmp_path, turned):
    from maceff_agentcad.fit import MeshPart, estimate_interference
    block = MeshPart.load(_bodies(tmp_path / "block.stl", ((0, 0, 0), 20, False)))

    def part(*cubes):
        return _bodies(tmp_path / "part.stl", *((c, h, t != turned) for c, h, t in cubes))
    for cubes, volume in (([((-8, 0, 0), 5, False), ((8, 0, 0), 5, False)], 2000),
                          ([((0, 0, 0), 8, False), ((0, 0, 0), 4, True)], 16 ** 3 - 8 ** 3),                     # a cavity
                          ([((0, 0, 0), 9, False), ((0, 0, 0), 6, True), ((0, 0, 0), 3, False)], 18 ** 3 - 12 ** 3 + 6 ** 3)):
        assert estimate_interference(block, MeshPart.load(part(*cubes)))["mm3"] == pytest.approx(volume, rel=0.02)
    MeshPart.load(part(((-4, 0, 0), 5, False), ((4, 0, 0), 5, False), ((0, 0, 0), 3, True)))                      # across two
    MeshPart.load(part(((0, 0, 0), 9, False), ((0, 0, 0), 6, True), ((0, 0, 0), 4, False), ((0, 0, 0), 2, True)))  # hollow in hollow
    for cubes in ([((-8, 0, 0), 6, False), ((8, 0, 0), 5, True)],                                                 # beside it
                  [((0, 0, 0), 8, False), ((7, 0, 0), 3, True)],                                                  # half in it
                  [((0, 0, 0), 9, False), ((0, 0, 0), 6, True), ((0, 0, 0), 3, True)]):                           # in its hollow
        with pytest.raises(ValueError, match="1 of its separate bodies"):
            MeshPart.load(part(*cubes))


def test_a_point_above_an_edge_lies_in_one_of_the_bodies_that_share_it():
    """Sixteen cubes side by side, turned: a point under the middle of an edge or a diagonal is in exactly one of them."""
    import numpy as np
    from maceff_agentcad.fit import _winding
    corners = np.array([(x, y, z) for x in (0, 1) for y in (0, 1) for z in (0, 1)], dtype=float)
    faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    one = np.array([corners[list(t)] for a, b, c, d in faces for t in ((a, b, c), (a, c, d))])
    where = [(i + di, j + dj, 0.5) for i in range(1, 3) for j in range(1, 3) for di, dj in ((0, .5), (.5, 0), (.5, .5), (.3, .3))]
    flat = np.concatenate([one + (i, j, 0) for i in range(4) for j in range(4)])
    # each corner is turned once: turned per triangle, some processors give a shared corner two values
    once, back = np.unique(flat.reshape(-1, 3), axis=0, return_inverse=True)
    for deg in np.linspace(3, 357, 60):
        c, s = np.cos(np.radians(deg)), np.sin(np.radians(deg))
        turn = np.array([(c, -s, 0), (s, c, 0), (0, 0, 1)])
        tri = (once @ turn.T)[back.ravel()].reshape(flat.shape)
        lo, hi = tri.min(axis=1), tri.max(axis=1)
        assert {abs(_winding(turn @ np.array(q), tri, lo, hi)) for q in where} == {1}, deg
