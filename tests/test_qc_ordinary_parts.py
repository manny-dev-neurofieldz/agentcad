"""QC on what ordinary parts have: corners that aren't square, holes that lie on their side, pieces that start in
the air. Each was wrong, or not told, on a mug, a cable clip or a shelf bracket."""

import math
from pathlib import Path

import numpy as np
import pytest

from maceff_agentcad import qc
from maceff_agentcad.engines import get_engine, list_engines

needs_build123d = pytest.mark.skipif("build123d" not in list_engines() or not get_engine("build123d").available(),
                                     reason="build123d backend not available")
LIMIT = 0.9


def widths(*loops, spacing=0.05):
    return qc.in_layer_widths([np.asarray(p, dtype=float) for p in loops], spacing, corner=LIMIT)[1]


def turned(points, deg):
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return np.asarray(points, dtype=float) @ np.array([[c, s], [-s, c]])


def wedge(deg, side=20.0):
    """A triangle with one corner of ``deg`` between two sides as long."""
    return [(0, 0), (side, 0), (side * math.cos(math.radians(deg)), side * math.sin(math.radians(deg)))]


def corner_of(deg, side=20.0):
    """A block with one corner of ``deg``, none of the others under 30."""
    end = (side * math.cos(math.radians(deg)), side * math.sin(math.radians(deg)))
    return [(0, 0), (side, 0), end] if deg <= 90 else [(0, 0), (side, 0), (side, 2 * side), (end[0], 2 * side), end]


@pytest.mark.parametrize("deg", [35, 45, 60, 65, 83, 89, 91, 120, 170])
@pytest.mark.parametrize("spin", [0, 17, 90])
def test_a_corner_is_no_thin_wall_whatever_its_angle(deg, spin):
    assert widths(turned(corner_of(deg), spin)).min() >= LIMIT


@pytest.mark.parametrize("deg", [5, 12, 20])
def test_a_blade_is_still_thin_at_its_edge(deg):
    assert widths(wedge(deg)).min() < LIMIT


@pytest.mark.parametrize("deg", [50, 65, 90])
def test_a_corner_between_a_straight_and_a_round_side(deg):
    """Where a slot is cut through a ring: the side bends away or towards the cut."""
    a = np.linspace(math.radians(-deg), math.radians(deg), 80)
    loop = np.stack([6.0 * np.cos(a), 6.0 * np.sin(a)], axis=1)               # what the cut leaves of a disc
    assert widths(loop).min() >= LIMIT


@pytest.mark.parametrize("web", [0.2, 0.5, 0.8])
def test_webs_necks_and_walls_are_still_read(web):
    neck = [(0, 0), (10, 0), (10, 4), (5 + web / 2, 4.8), (5 + web / 2, 5.2), (10, 6), (10, 10),
            (0, 10), (0, 6), (5 - web / 2, 5.2), (5 - web / 2, 4.8), (0, 4)]
    assert widths(neck).min() == pytest.approx(web)
    plate = [(0, 0), (20, 0), (20, web), (0, web)]
    assert widths(plate).min() == pytest.approx(web)
    hole = [(web, web), (web, 10), (10, 10), (10, web)]             # a corner post between a hole and two sides
    assert widths([(0, 0), (20, 0), (20, 20), (0, 20)], hole).min() == pytest.approx(web)
    tip = [(0, 0), (20, 0), (20, 10), (web, 1.0), (0, 1.0)]        # a wedge cut off to a stub as wide as the web
    assert widths(turned(tip, 30)).min() <= 1.0


@pytest.mark.parametrize("side", [0.4, 0.8, 1.4])
def test_a_three_sided_pin_is_as_wide_as_the_circle_in_it(side):
    """Its longest line across is its height, half as much again (Bez, on #157)."""
    assert widths(wedge(60, side), spacing=0.02).min() == pytest.approx(side / math.sqrt(3))
    assert widths(wedge(60, 1.7), spacing=0.02).min() >= LIMIT            # a circle of 0.98 mm


def test_a_corner_of_thirty_degrees_is_one_however_it_lies():
    """A 30-60-90 gusset, its coordinates rounded as a file rounds them, was told in half of its turns (Bez)."""
    gusset = np.array([(0, 0), (20, 0), (20, 20 * math.tan(math.radians(30)))]) + 100
    blade = np.array([(0, 0), (20, 0), (20, 20 * math.tan(math.radians(29)))]) + 100
    for spin in np.linspace(0, 359, 60):
        assert widths(turned(gusset, spin).astype(np.float32), spacing=0.2).min() >= LIMIT
        assert widths(turned(blade, spin).astype(np.float32), spacing=0.2).min() < LIMIT


@pytest.mark.parametrize("deg", [50, 70, 90])
@pytest.mark.parametrize("pitch", [0.8, 1.5, 3.0])
def test_the_ridges_of_a_knob_are_no_walls(deg, pitch):
    """Behind a corner's other side a ray crosses air to the next ridge (Bez)."""
    n = int(round(math.pi * 20 / pitch))
    deep = math.pi * 20 / n / 2 / math.tan(math.radians(deg / 2))
    a = np.arange(2 * n) * math.pi / n
    r = np.where(np.arange(2 * n) % 2, 10 - deep, 10)
    assert widths(np.stack([r * np.cos(a), r * np.sin(a)], axis=1), spacing=0.1).min() >= LIMIT


# --- necks that end in a point (Bez, on #157) ---------------------------------------------------------------------

SQUARE = np.array([(0, 0), (20, 0), (20, 20), (0, 20.0)])


def necks(*loops):
    return qc.in_layer_necks([np.asarray(p, dtype=float) for p in loops], LIMIT)[1]


@pytest.mark.parametrize("spin", [0, 21, 90])
@pytest.mark.parametrize("gap", [0.1, 0.3, 0.8])
def test_two_holes_corner_to_corner_have_a_neck(gap, spin):
    one = SQUARE[::-1] * 0.25 + (4, 4)
    two = SQUARE[::-1] * 0.25 + (9 + gap / math.sqrt(2), 9 + gap / math.sqrt(2))
    found = necks(*(turned(p, spin) for p in (SQUARE, one, two)))
    assert len(found) == 2 and found == pytest.approx([gap, gap])


def test_notches_and_a_notch_against_a_side():
    v = [(0, 0), (20, 0), (20, 9), (10.2, 10), (20, 11), (20, 20), (0, 20), (0, 11), (9.8, 10), (0, 9)]
    assert necks(v) == pytest.approx([0.4, 0.4])
    assert necks([(0, 0), (20, 0), (20, 20), (12, 20), (10, 0.5), (8, 20), (0, 20)]) == pytest.approx([0.5])


@pytest.mark.parametrize("outline", [
    [(3.02, 2.65), (1.1, 2.86), (0.13, 1.19), (2.9, 1.29), (2.5, 0.05), (4.4, 1.02), (2.97, 1.51)],
    [(1.15, 0.63), (0.39, 0.07), (0.18, 1.68), (0.63, 2.97), (1.3, 1.16), (2.42, 2.48), (3.88, 0.61), (2.46, 0.07)],
    [(2.44, 3.09), (4.39, 2.98), (4.66, 2.09), (5.36, 3.61), (6.03, 1.76), (1.94, 0.54), (0.61, 1.04), (0.04, 3.22)]])
def test_necks_between_two_points_in_outlines_drawn_at_random(outline):
    found = necks(outline)
    assert len(found) and found.min() < LIMIT


@pytest.mark.parametrize("deg", [40, 50, 60])
@pytest.mark.parametrize("pitch", [0.4, 0.8, 1.0])
def test_the_foot_of_a_ridge_is_no_neck(deg, pitch):
    """A fine knurl (Bez, on #159): from foot to foot of a tooth is short across and long round."""
    n = int(round(math.pi * 20 / pitch))
    deep = pitch / 2 / math.tan(math.radians(deg / 2))
    a = np.arange(2 * n) * math.pi / n
    r = np.where(np.arange(2 * n) % 2, 10 - deep, 10)
    assert not len(necks(np.stack([r * np.cos(a), r * np.sin(a)], axis=1)))


@pytest.mark.parametrize("wide", [0.1, 0.2, 0.4])
def test_a_narrow_slit_hides_no_neck(wide):
    """Two bent slits back to back: each corner has the other wall of its own slit nearer than the neck (Bez, on #159)."""
    ell = np.array([(0, 0), (6, 0), (6, wide), (wide, wide), (wide, 6), (0, 6.0)])
    gap = 0.4 / math.sqrt(2)
    found = necks(SQUARE, (ell + 10 + gap / 2)[::-1], (10 - gap / 2 - ell)[::-1])
    assert len(found) == 2 and found == pytest.approx([0.4, 0.4])


def test_what_is_no_neck():
    stairs = [(0, -5), (10, -5), (10, 0.3), (9, 0.3), (9, 0.6), (8, 0.6), (8, 5), (0, 5)]         # steps as low as a layer
    gear = [(r * math.cos(a), r * math.sin(a)) for i in range(24) for r, a in
            ((9, math.radians(15 * i)), (10, math.radians(15 * i + 4)), (10, math.radians(15 * i + 8)), (9, math.radians(15 * i + 11)))]
    ell = [(0, 0), (10, 0), (10, 2), (2, 2), (2, 10), (0, 10)]
    for name, loop in (("stairs", stairs), ("gear", gear), ("ell", ell), ("square", SQUARE)):
        assert not len(necks(loop)), name
    assert not len(necks(SQUARE, SQUARE[::-1] * 0.5 + 5))


# --- on parts ---------------------------------------------------------------------------------------------------

def _b3d():
    import build123d
    return build123d


def _mesh(tmp_path: Path, shape, name="part"):
    path = tmp_path / f"{name}.stl"
    _b3d().export_stl(shape, str(path), tolerance=0.01, angular_tolerance=0.1)
    return path


def _said(tmp_path, shape, rule, cfg=None, **table):
    rep = qc.run(cfg, _mesh(tmp_path, shape), qc.QCSettings.from_table(table), printer_override="mk4")
    return [f for f in rep["findings"] if f["rule"] == rule], rep


def block(x, y, z, at=(0, 0, 0)):
    b = _b3d()
    return b.Pos(*at) * b.Box(x, y, z, align=(b.Align.CENTER, b.Align.CENTER, b.Align.MIN))


def lying(r, length, z, spin=0.0):
    b = _b3d()
    return b.Pos(0, 0, z) * b.Rot(0, 0, spin) * b.Rot(0, 90, 0) * b.Cylinder(r, length)


@needs_build123d
def test_a_neck_in_a_plate_is_told_but_not_on_a_mesh_read_off_a_grid(tmp_path):
    """The steps of a grid are corners too: a neck between two of them says nothing of the part."""
    off = 2.5 + 0.15 / math.sqrt(2)                                     # 0.3 mm between the corners
    plate = block(30, 30, 3) - block(5, 5, 9, (off, off, -3)) - block(5, 5, 9, (-off, -off, -3))
    stl = _mesh(tmp_path, plate)
    qs = qc.QCSettings.from_table({})
    told, on_grid = (qc.run(None, stl, qs, printer_override="mk4", resolution_mm=res)["findings"] for res in (None, 0.2))
    [neck] = [f for f in told if f["rule"] in ("min_feature", "min_wall")]
    assert "0.3" in neck["sentence"]
    assert not [f for f in on_grid if f["rule"] in ("min_feature", "min_wall")]


@needs_build123d
@pytest.mark.parametrize("spin", [0, 33])
@pytest.mark.parametrize("d, thick", [(3.2, 3), (3.2, 20), (5.4, 4), (5.4, 3.82), (12, 4), (12, 30)])
def test_a_hole_on_its_side_is_one_crown_with_its_width(tmp_path, d, thick, spin):
    b = _b3d()
    part = b.Rot(0, 0, spin) * block(thick, 40, 40) - lying(d / 2, 80, 20, spin)
    found, _ = _said(tmp_path, part, "max_overhang")
    assert len(found) == 1, [f["sentence"] for f in found]
    across = float(found[0]["sentence"].split("a crown ")[1].split(" mm")[0])
    assert across == pytest.approx(d * math.sin(math.radians(45)), abs=0.12 * d)
    assert "teardrop" in found[0]["sentence"]


@needs_build123d
def test_a_dome_is_a_crown_and_ledges_and_threads_are_not(tmp_path):
    b = _b3d()
    dome = b.Sphere(20) - b.Sphere(18) - b.Pos(0, 0, -25) * b.Box(60, 60, 50)
    [found], _ = _said(tmp_path, dome, "max_overhang")
    assert "a crown" in found["sentence"]
    ledge = block(10, 10, 20) + block(30, 10, 2, (10, 0, 18))
    # a collar inside a tube, open in its middle
    collar = b.Cylinder(20, 20) - b.Cylinder(17, 20) + (b.Cylinder(18, 4) - b.Cylinder(12, 4) - b.Pos(0, 0, -0.5) * b.Cone(17, 12, 3))
    for part in (ledge, collar):
        found, _ = _said(tmp_path, part, "max_overhang")
        assert len(found) == 1 and "crown" not in found[0]["sentence"]


@needs_build123d
def test_a_teardrop_hole_says_nothing(tmp_path):
    b = _b3d()
    roof = b.Pos(0, 0, 20) * b.Rot(45, 0, 0) * b.Pos(0, 1.5, 1.5) * b.Box(20, 3, 3)
    found, _ = _said(tmp_path, block(10, 30, 40) - lying(3, 20, 20) - roof, "max_overhang")
    assert found == []


@needs_build123d
def test_a_piece_that_starts_in_the_air_is_told_once(tmp_path):
    b = _b3d()
    handle = b.Pos(14, 0, 20) * b.Rot(90, 0, 0) * (b.Cylinder(12, 6) - b.Cylinder(8, 6))
    mug = b.Pos(0, 0, 20) * b.Cylinder(10, 40) + handle
    [found], rep = _said(tmp_path, mug, "starts_in_air")
    assert "z 8.0" in found["sentence"] and "supports are not planned" in found["sentence"]
    assert rep["sampled"]["air_starts"][0]["joins_mm"] == pytest.approx(20 - 144 ** 0.5 * math.sin(math.acos(-4 / 12)), abs=0.7)
    assert not _said(tmp_path, mug, "starts_in_air", severity={"starts_in_air": "off"})[0]


@needs_build123d
def test_a_start_with_supports_planned_is_listed_and_not_told(tmp_path):
    from types import SimpleNamespace
    hanging = block(40, 10, 2, (0, 0, 20)) + block(4, 4, 20, (-15, 0, 0)) + block(4, 4, 6, (10, 0, 14))
    [found], _ = _said(tmp_path, hanging, "starts_in_air")
    assert "z 14.00" in found["sentence"] and "only at z 20.00" in found["sentence"]
    cfg = SimpleNamespace(qc={}, print=None, print_intent={"supports": True}, printers={})
    found, rep = _said(tmp_path, hanging, "starts_in_air", cfg=cfg)
    assert not found and rep["sampled"]["air_starts"][0]["verdict"] == "supports planned"


@needs_build123d
def test_posts_that_hang_are_each_a_start(tmp_path):
    lid = block(4, 40, 30, (-20, 0, 0)) + block(40, 40, 2, (0, 0, 30))
    for x, y in ((0, -12), (0, 12), (12, -12), (12, 12)):
        lid += block(4, 4, 6, (x, y, 24))
    found, _ = _said(tmp_path, lid, "starts_in_air")
    assert len(found) == 4


@needs_build123d
def test_what_does_not_start_in_the_air(tmp_path):
    b = _b3d()
    parts = {
        "ledge": block(10, 10, 20) + block(30, 10, 2, (10, 0, 18)),
        "pocket": block(20, 20, 20) - block(10, 10, 15, (0, 0, 5)),
        "round pocket": block(20, 20, 20) - b.Pos(0, 0, 20) * b.Sphere(8),
        "sealed hollow": block(20, 20, 20) - b.Pos(0, 0, 10) * b.Sphere(6),
        "bar from a wall": block(4, 20, 30, (-10, 0, 0)) + lying(3, 20, 15),
        "ball on the bed": b.Sphere(10),
        "two on the bed": block(5, 5, 5) + block(5, 5, 9, (20, 0, 0)),
        "bridge": block(4, 10, 10, (-10, 0, 0)) + block(4, 10, 10, (10, 0, 0)) + block(24, 10, 2, (0, 0, 10)),
        "sideways hole": block(20, 20, 20) - lying(4, 40, 10),
    }
    for name, part in parts.items():
        assert not _said(tmp_path, part, "starts_in_air")[0], name


@needs_build123d
def test_a_body_that_joins_nothing(tmp_path):
    loose = block(20, 20, 2) + block(5, 5, 5, (0, 0, 10))
    [found], _ = _said(tmp_path, loose, "starts_in_air")
    assert "a body of its own" in found["sentence"]


@needs_build123d
def test_a_width_at_its_limit_is_not_under_it(tmp_path):
    """0.8998 mm read off a rounded STL was told as `0.900 mm ... is thinner than ... 0.9 mm`."""
    assert not _said(tmp_path, block(0.8998, 20, 10), "min_wall")[0]
    [found], _ = _said(tmp_path, block(0.88, 20, 10), "min_wall")
    assert "0.880 mm" in found["sentence"]


# --- ceilings with an opening ------------------------------------------------------------------------------------

def pocket(across, hole, plate=30, deep=4, square=False):
    """A plate 10 mm thick, the pocket for a screw's head in its underside and the screw's hole through it."""
    b = _b3d()
    up = (b.Align.CENTER, b.Align.CENTER, b.Align.MIN)
    head = b.Box(across, across, deep, align=up) if square else b.Cylinder(across / 2, deep, align=up)
    part = block(plate, plate, 10) - head
    return part - b.Cylinder(hole / 2, 40) if hole else part


@needs_build123d
@pytest.mark.parametrize("square", [False, True])
@pytest.mark.parametrize("across, hole", [(6.5, 3.4), (9, 4.5), (20, 8)])
def test_the_ring_round_a_screws_hole_is_no_bridge(tmp_path, across, hole, square):
    part = pocket(across, hole, square=square)
    [found], rep = _said(tmp_path, part, "max_overhang")
    assert rep["sampled"]["bridges"] == [] and "an opening in it" in found["sentence"]
    long = float(found["sentence"].split("strands up to ")[1].split(" mm")[0])
    # the longest is the one that just meets the hole at its side
    longest = across / 2 if square else math.sqrt(across ** 2 - hole ** 2) / 2
    assert 0.55 * longest <= long <= longest + 0.1


@needs_build123d
def test_what_is_still_a_bridge(tmp_path):
    b = _b3d()
    closed = pocket(9, 0)
    vent = block(50, 20, 10) - block(40, 10, 4) - b.Cylinder(1.5, 40)           # one small hole in a wide roof
    pillar = pocket(20, 0) + b.Pos(0, 0, 2.5) * b.Cylinder(3, 5)
    for name, part in (("closed", closed), ("vent", vent), ("pillar", pillar)):
        found, rep = _said(tmp_path, part, "max_overhang")
        assert not found and len(rep["sampled"]["bridges"]) == 1, name


@needs_build123d
def test_a_pose_says_how_many_pieces_start_in_the_air(tmp_path):
    from maceff_agentcad import meshprobe, poses, printers
    lid = block(30, 30, 2)
    for x, y in ((-8, -8), (8, -8), (0, 8)):
        lid += block(4, 4, 6, (x, y, 2))
    mesh = meshprobe.load_mesh(_mesh(tmp_path, lid))
    mk4 = printers.get("mk4")
    rows = poses.compare(mesh, [poses.parse_up("z"), poses.parse_up("-z")], mk4, qc.limits(mk4, qc.QCSettings()))
    assert [r["air_starts"] for r in rows] == [0, 0]                 # turned over it stands on its three posts
    lid += block(4, 4, 9, (0, 0, 2))
    rows = poses.compare(meshprobe.load_mesh(_mesh(tmp_path, lid)), [poses.parse_up("-z")], mk4, qc.limits(mk4, qc.QCSettings()))
    assert rows[0]["air_starts"] == 3


@needs_build123d
def test_a_plate_whose_holes_almost_meet_is_told(tmp_path):
    b = _b3d()
    shift = 2.5 + 0.3 / math.sqrt(2) / 2
    part = block(30, 30, 4) - b.Pos(shift, shift, 0) * b.Box(5, 5, 20) - b.Pos(-shift, -shift, 0) * b.Box(5, 5, 20)
    [found], _ = _said(tmp_path, part, "min_feature")
    assert "0.300 mm" in found["sentence"] and "20 layer(s)" in found["sentence"]


def test_a_sealed_room_keeps_its_resin_and_one_with_a_hole_does_not(tmp_path):
    """On a resin printer only: the room of a filament print is full of air."""
    b = _b3d()
    box = block(40, 40, 30) - b.Pos(0, 0, 15) * b.Box(28, 26, 20)
    drained = box - b.Pos(10, 10, 0) * b.Cylinder(1, 12)
    two = box + b.Pos(60, 0, 15) * (b.Box(30, 30, 30) - b.Sphere(10))

    def said(shape, printer="form3", **table):
        rep = qc.run(None, _mesh(tmp_path, shape), qc.QCSettings.from_table(table), printer_override=printer)
        return [f for f in rep["findings"] if f["rule"] == "sealed_room"], rep
    [room], rep = said(box, pose={"up": [1, 0, 0]})
    assert room["severity"] == "warning" and room["found"] == "14560 mm3" and "(0.00, 0.00, 15.00)" in room["message"], room
    assert rep["sampled"]["rooms"][0]["size_mm"] == pytest.approx([28, 26, 20])
    assert said(drained)[0] == [] and said(block(20, 20, 20))[0] == []
    assert [f["found"].split()[0] for f in said(two)[0]][0] == "14560" and len(said(two)[0]) == 2
    assert said(box, severity={"sealed_room": "error"})[0][0]["severity"] == "error"
    found, rep = said(box, severity={"sealed_room": "off"})
    assert found == [] and "turned off" in rep["not_measured"]["sealed_room"]
    found, rep = said(box, printer="mk4")
    assert found == [] and "sealed_room" not in rep["not_measured"]             # nothing to say, and nothing said
    found, rep = said(box, printer="mk4", severity={"sealed_room": "error"})
    assert found == [] and "resin prints only" in rep["not_measured"]["sealed_room"]


def test_many_bubbles_are_five_findings_and_a_count():
    rooms = [{"at": [k, 0, 0], "size_mm": [2, 2, 2], "volume_mm3": 8.0 - k / 2} for k in range(16)]
    found = [f for f, *_ in qc.check_rooms(rooms, qc.QCSettings(), qc.Annotated.from_records(None), 0.05)]
    assert len(found) == 5 and found[-1].message.endswith("; and 10 smaller one(s)") and "smaller" not in found[0].message


# --- a part that tips over ------------------------------------------------------------------------------

def _standing(tmp_path, shape, printer="mk4", cfg=None, **table):
    rep = qc.run(cfg, _mesh(tmp_path, shape), qc.QCSettings.from_table(table), printer_override=printer)
    return [f for f in rep["findings"] if f["rule"] == "tips_over"], rep


def _project(tmp_path, text):
    from maceff_agentcad.config import ProjectConfig
    (tmp_path / "maceff-agentcad.toml").write_text(text)
    return ProjectConfig.load(tmp_path / "maceff-agentcad.toml")


def test_a_tall_part_on_a_small_foot_tips_over(tmp_path):
    [found], rep = _standing(tmp_path, block(10, 10, 100))
    assert found["severity"] == "warning" and found["found"] == "5.7 deg"
    assert "100.0 mm tall and stands on 10.0 x 10.0 mm: a lean of 5.7 degrees tips it over" in found["message"]
    [body] = rep["sampled"]["standing"]
    assert body["leans_deg"] == pytest.approx(math.degrees(math.atan2(5, 50))) and body["verdict"] == "tips over"
    assert body["centre_of_mass"] == pytest.approx([0, 0, 50], abs=1e-6)
    assert _standing(tmp_path, block(10, 10, 60))[0] == []                             # 9.5 degrees
    assert _standing(tmp_path, block(10, 10, 100), pose={"up": [1, 0, 0]})[0] == []   # laid down
    assert _standing(tmp_path, block(10, 10, 100), severity={"tips_over": "error"})[0][0]["severity"] == "error"
    assert _standing(tmp_path, block(10, 10, 100), severity={"tips_over": "off"})[0] == []


def test_a_weight_past_its_foot_hangs_on_the_grip_alone(tmp_path):
    b = _b3d()
    flag = block(6, 6, 30) + b.Pos(17, 0, 27) * b.Box(40, 6, 6)
    [found], _ = _standing(tmp_path, flag)
    assert "outside that, so only its grip on the bed holds it up" in found["message"] and found["found"].startswith("-")


def test_legs_count_as_the_table_between_them_and_bodies_one_by_one(tmp_path):
    b = _b3d()
    table = b.Pos(0, 0, 61) * b.Box(60, 60, 4)
    for x, y in ((-1, -1), (-1, 1), (1, -1), (1, 1)):
        table += b.Pos(26 * x, 26 * y, 30) * b.Box(4, 4, 60)
    assert _standing(tmp_path, table)[0] == []
    pins = b.Compound([b.Pos(x, 0, 30) * b.Cylinder(3, 60) for x in (0, 40)] + [b.Pos(80, 0, 5) * b.Box(20, 20, 10)])
    found, rep = _standing(tmp_path, pins)
    assert len(found) == 2 and [s["verdict"] for s in rep["sampled"]["standing"]] == ["tips over"] * 2 + ["stands"]
    ring = b.Pos(0, 0, 30) * (b.Cylinder(8, 60) - b.Cylinder(6, 60)) + b.Pos(0, 0, 30) * b.Cylinder(3, 60)
    assert _standing(tmp_path, ring)[0] == []                                          # a pin in a tube: taken as one


def test_a_hollow_moves_the_centre_of_mass(tmp_path):
    b = _b3d()
    bottle = block(20, 20, 60) - b.Pos(0, 0, 15) * b.Box(16, 16, 26)
    [body] = _standing(tmp_path, bottle)[1]["sampled"]["standing"]
    solid, room = 20 * 20 * 60, 16 * 16 * 26
    assert body["centre_of_mass"][2] == pytest.approx((solid * 30 - room * 15) / (solid - room), abs=1e-4)


@pytest.mark.parametrize("table, said", [
    ("[slice]\nbrim_width = 5\n", False), ("[slice.prusaslicer]\nbrim_width = 5\n", False),
    ("[slice]\nbrim_width = { value = 5, why = \"tall\" }\n", False), ("[slice]\nraft_layers = 2\n", False),
    ("[print]\nsupports = true\n", False),
    ("[slice]\nbrim_width = 1\n", True), ("[slice]\nbrim_width = 5\nbrim_type = \"no_brim\"\n", True), ("", True)])
def test_a_planned_brim_raft_or_supports_hold_it(tmp_path, table, said):
    found, _ = _standing(tmp_path, block(10, 10, 100), cfg=_project(tmp_path, table))
    assert bool(found) == said and ("a 1 mm brim" in str(found)) == ("= 1\n" in table)


def test_a_resin_print_hangs_and_does_not_tip(tmp_path):
    found, rep = _standing(tmp_path, block(10, 10, 100), printer="form3")
    assert found == [] and "tips_over" not in rep["not_measured"]
    found, rep = _standing(tmp_path, block(10, 10, 100), printer="form3", severity={"tips_over": "error"})
    assert found == [] and "filament prints only" in rep["not_measured"]["tips_over"]
