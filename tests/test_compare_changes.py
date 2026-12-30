"""What compare says of a part that was changed: which hole, which side, by how much, and nothing else."""

import json
import math

import numpy as np
import pytest

from maceff_agentcad import changes, cli, fit, probe
from maceff_agentcad.engines import get_engine, list_engines

pytestmark = pytest.mark.skipif("build123d" not in list_engines() or not get_engine("build123d").available(),
                                reason="build123d backend not available")

BRACKET = '''from build123d import *

def build(hx=15.0, hole=4.2, thick=4.0, rib=3.0, round_=3.0, up=30.0, boss=0.0, two=True, void=False, nick=False):
    p = Pos(0, 0, 2) * Box(60, 40, 4) + Pos(0, -20 + thick / 2, 20) * Box(60, thick, 40)
    p += Pos(5, -16, 4) * extrude(Plane.YZ * Polygon((0, 0), (25, 0), (0, 25), align=None), rib / 2, both=True)
    p = fillet(p.edges().filter_by(Axis.Z).group_by(Axis.Y)[-1], round_)
    for x in (-hx, 20) if two else (-hx,):
        p -= Pos(x, 8, 2) * Cylinder(hole / 2, 10)
    for x in (-15, 20):
        p -= Pos(x, -18, up) * Rot(90, 0, 0) * Cylinder(2.1, 20)
    if boss:
        p += Pos(-20, -6, 4 + boss / 2) * Cylinder(2, boss)
    if void:
        p -= Pos(20, -5, 2) * Box(6, 6, 2)
    if nick:
        p -= Pos(-28, -18, 40) * Box(1, 1, 0.6)
    return p
'''


@pytest.fixture(scope="module")
def bracket(tmp_path_factory):
    path = tmp_path_factory.mktemp("changes") / "bracket.py"
    path.write_text(BRACKET)
    return path


@pytest.fixture(scope="module")
def shape(bracket):
    return probe.load_shape(bracket)


def said(shape, other):
    found = changes.face_changes(shape, other)
    assert not found["same_part"]
    return sorted(c["sentence"] for c in found["changes"])


@pytest.mark.parametrize("change, sentences", [
    ({"hx": "15.3"}, ["hole d 4.2 along z at x -15, y 8: moved 0.3 mm to x -15.3, y 8"]),
    ({"hole": "4.4"}, ["hole d 4.2 -> 4.4 along z at x -15, y 8", "hole d 4.2 -> 4.4 along z at x 20, y 8"]),
    ({"up": "30.2"}, ["hole d 4.2 along y at x -15, z 30: moved 0.2 mm to x -15, z 30.2",
                      "hole d 4.2 along y at x 20, z 30: moved 0.2 mm to x 20, z 30.2"]),
    ({"two": "False"}, ["hole d 4.2 along z at x 20, y 8: gone"]),
    ({"boss": "1"}, ["flat side towards +z at z 5: new", "round d 4 along z at x -20, y -6: new"]),
    ({"rib": "2.8"}, ["flat side towards +x: x 6.5 -> 6.4", "flat side towards -x: x 3.5 -> 3.6"]),
    ({"round_": "3.5"}, ["rounded side r 3 -> 3.5 along z at x -27, y 17", "rounded side r 3 -> 3.5 along z at x 27, y 17"]),
    ({"void": "True"}, ["6 flat sides within x 17 to 23, y -8 to -2, z 1 to 3: new"]),
    ({"nick": "True"}, ["5 flat sides within x -28.5 to -27.5, y -18.5 to -17.5, z 39.7 to 40: new"])])
def test_one_change_is_told_and_nothing_else(bracket, shape, change, sentences):
    assert said(shape, probe.load_shape(bracket, change)) == sentences


def b3d():
    import build123d
    return build123d


def laid(name, s):
    b = b3d()
    return {"in place": lambda: s, "moved": lambda: b.Pos(0, 0, -2) * s, "turned": lambda: b.Rot(0, 0, 0.5) * s,
            "half": lambda: b.Rot(0, 0, 180) * s, "mirrored": lambda: b.mirror(s, b.Plane.YZ),
            "askew": lambda: b.Pos(3, -2, 7) * b.Rot(20, 35, 50) * s}[name]()


@pytest.mark.parametrize("name, words", [("in place", ""), ("moved", "moved by (0, 0, -2)"), ("turned", "turned 0.5 deg about z"),
                                         ("half", "turned 180 deg about z"), ("mirrored", "mirrored along x"),
                                         ("askew", "turned 67.975 deg about (0.492, 0.355, 0.795), then moved by (3, -2, 7)")])
def test_a_part_laid_otherwise_is_the_same_part(shape, name, words):
    found = changes.face_changes(shape, laid(name, shape))
    assert found["same_part"] and found["motion"] == words


def round_parts():
    b = b3d()
    square = b.Plane.XY * b.Rectangle(20, 20)
    return {"ring": b.Torus(10, 2), "cup": b.Cylinder(10, 30) - b.Pos(0, 0, 2) * b.Cylinder(8, 30), "dome": b.Sphere(10) & b.Pos(0, 0, 10) * b.Box(20, 20, 20),
            "gear": b.Cylinder(10, 5) + [b.Rot(0, 0, 30 * i) * b.Pos(10, 0, 0) * b.Box(4, 2, 5) for i in range(12)],
            "twist": b.loft([square, b.Pos(0, 0, 30) * b.Rot(0, 0, 40) * square])}


@pytest.mark.parametrize("name", ["ring", "cup", "dome", "gear", "twist"])
def test_parts_with_no_face_of_their_own_size_are_found_turned(name):
    """Every tooth of a gear is as large as the next, and a ring's one face has its centre in the middle."""
    b, part = b3d(), round_parts()[name]
    found = changes.face_changes(part, b.Pos(3, -2, 7) * b.Rot(20, 35, 50) * part)
    assert found["same_part"] and "turned" in found["motion"] and "mirrored" not in found["motion"]
    # the turn told is one that lays the part on the other
    R, t = changes.rigid_motion(changes.read_faces(part), changes.read_faces(b.Pos(3, -2, 7) * b.Rot(20, 35, 50) * part))
    assert np.allclose(R @ R.T, np.eye(3), atol=1e-6) and np.linalg.det(R) == pytest.approx(1)


def test_a_left_hand_twist_is_no_right_hand_twist_turned():
    b, twist = b3d(), round_parts()["twist"]
    assert changes.face_changes(twist, b.mirror(twist, b.Plane.XZ))["motion"].startswith("mirrored")


def test_a_hollow_is_not_the_body_that_fills_it():
    b = b3d()
    outer, inner = b.Box(20, 20, 20), b.Box(6, 6, 6)
    assert not changes.face_changes(outer - inner, b.Compound([outer, inner]))["same_part"]


def test_a_step_file_of_the_part_is_the_same_part(shape, tmp_path):
    b3d().export_step(shape, str(tmp_path / "bracket.step"))
    found = changes.face_changes(shape, probe.load_shape(tmp_path / "bracket.step"))
    assert found["same_part"] and found["motion"] == ""


def test_a_side_that_is_square_to_no_axis_is_told_by_its_distance():
    b = b3d()
    lean = b.Rot(0, 0, 30)
    [one] = said(lean * b.Box(20, 10, 5), lean * (b.Pos(0.25, 0, 0) * b.Box(20.5, 10, 5)))
    assert one.startswith("flat side towards (0.866, 0.5, 0) at ") and one.endswith("0.5 mm out")


def test_a_countersink_that_grew_a_new_one_and_a_ball_that_went():
    b = b3d()
    plate = b.Box(40, 20, 6)

    def sunk(x, r):
        return b.Pos(x, 0, 2) * b.Cone(2, r, 2)
    assert said(plate - sunk(-10, 3), plate - sunk(-10, 4)) == ["1 conical side, at x -10, y 0, z 2.111: changed"]
    assert said(plate - sunk(-10, 3), plate - sunk(-10, 3) - sunk(10, 3))[0].endswith("conical side, at x 10, y 0, z 2.067: new")
    [gone] = [s for s in said(plate + b.Pos(0, 0, 3) * b.Sphere(3), plate) if "ball" in s]
    assert gone.startswith("1 ball side, at x 0, y 0, z ") and gone.endswith(": gone")


def lobed(turn, start=0.0):
    b = b3d()
    ring = [(math.cos(a) * (10 + 2 * math.cos(3 * a)), math.sin(a) * (10 + 2 * math.cos(3 * a)))
            for a in np.arange(72) * math.pi / 36 + math.radians(start)]
    return b.Rot(0, 0, turn) * b.extrude(b.make_face(b.Spline(*ring, periodic=True)), 8)


@pytest.mark.parametrize("hole", [False, True])
def test_a_lobed_side_turned_about_its_middle_is_told(hole):
    """Its area, its centre and its moments are what they were (Bez)."""
    b = b3d()
    plate = b.Box(40, 40, 6)
    was, now = ((plate - b.Pos(0, 0, -4) * lobed(a)) if hole else (plate + b.Pos(0, 0, 3) * lobed(a)) for a in (0, 30))
    [one] = said(was, now)
    assert one.startswith("1 free-form side, at x ") and one.endswith(": changed")
    whole = changes.face_changes(was, b.Pos(1, 2, 3) * b.Rot(0, 0, 30) * was)
    assert whole["same_part"] and whole["motion"] == "turned 30 deg about z, then moved by (1, 2, 3)"


@pytest.mark.parametrize("holes", [60, 86, 120])
def test_a_turned_knob_is_told_on_a_plate_of_many_edges(holes):
    """Only some of the edges are asked then, and the knob's own must be one of them; its first point lies where the
    turned one crosses it (Bez)."""
    b = b3d()
    plate = b.Box(200, 120, 6)
    places = [b.Pos(-95 + 10 * (i % 20), 55 - 10 * (i // 20) if i < 60 else -55 + 10 * (i // 20 - 3), 0) for i in range(holes)]
    plate -= [p * b.Cylinder(2, 10) for p in places]
    was, now = (plate + b.Pos(0, 0, 3) * lobed(a, 15) for a in (0, 30))
    [one] = said(was, now)
    assert "free-form side" in one


def posts(places):
    b = b3d()
    part = b.Box(60, 60, 8)
    for x, y in places:
        part += b.Pos(x, y, 7) * b.Box(4, 4, 6)
    return part


GRID = [(x, y) for x in (-20, 0, 20) for y in (-20, 0, 20)]


def test_a_post_gone_from_a_grid_of_posts_is_told():
    """Each of its sides lies on a plane that other posts still share (Bez)."""
    assert said(posts(GRID), posts([p for p in GRID if p != (0, 0)])) == ["5 flat sides within x -2 to 2, y -2 to 2, z 4 to 10: gone"]


def test_a_post_that_stands_in_another_place_of_the_grid_is_told():
    was, now = [p for p in GRID if p != (0, 0)], [p for p in GRID if p != (20, 20)]
    now = [p for p in now if p != (20, 0)] + [(20, 20)]
    told = said(posts(was), posts(now))
    assert told == sorted(["5 flat sides within x -2 to 2, y -2 to 2, z 4 to 10: new",
                           "5 flat sides within x 18 to 22, y -2 to 2, z 4 to 10: gone"])


def test_a_hole_closed_in_one_arm_of_a_fork_is_told():
    b = b3d()
    fork = b.Box(30, 20, 40) - b.Pos(0, 0, 10) * b.Box(16, 30, 40)
    pin = b.Rot(0, 90, 0)
    both = fork - b.Pos(0, 0, 14) * pin * b.Cylinder(2.5, 60)
    one = fork - b.Pos(15, 0, 14) * pin * b.Cylinder(2.5, 20)
    assert said(both, one) == ["hole d 5 along x at y 0, z 14: gone"]


# --- the command ----------------------------------------------------------------------------------------------

def test_the_command_says_it_first_and_writes_it_down(bracket, tmp_path, capsys):
    cli.main(["compare", str(bracket), str(bracket), "-D", "two=False", "-o", str(tmp_path)])
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "changed, original -> candidate:"
    assert "  through holes 4 -> 3" in out and "  hole d 4.2 along z at x 20, y 8: gone" in out
    data = json.loads((tmp_path / "compare.json").read_text())
    assert data["faces"]["changes"][0]["what"] == "gone" and data["facts"]["original"]["counts"]["through_holes"] == 4
    cli.main(["compare", str(bracket), str(bracket)])
    assert capsys.readouterr().out.startswith("the same part: every face")


def test_an_override_that_the_program_can_not_take_stops_the_command(tmp_path, capsys):
    plain = tmp_path / "plain.py"
    plain.write_text("from build123d import *\nW = 10\nresult = Box(W, 10, 10)\n")
    with pytest.raises(SystemExit) as stop:
        cli.main(["compare", str(plain), str(plain), "-D", "W=12"])
    heard = capsys.readouterr()
    assert stop.value.code == 1 and "-D W can't change plain.py" in heard.err and "deviation" not in heard.out


def test_two_meshes_are_told_by_their_measures(tmp_path, capsys):
    b = b3d()
    for name, h in (("a", 10), ("b", 12)):
        b.export_stl(b.Box(20, 20, h), str(tmp_path / f"{name}.stl"))
    cli.main(["compare", str(tmp_path / "a.stl"), str(tmp_path / "b.stl")])
    out = capsys.readouterr().out
    assert "volume 4000 -> 4800 mm^3 (+20 %)" in out and "box 20 x 20 x 10 -> 20 x 20 x 12 mm" in out and "faces" not in out


# --- the distances --------------------------------------------------------------------------------------------

def test_rounding_is_no_deviation(bracket):
    """A rib 0.2 mm thinner: the worst places are on the rib, not all over the part at 1e-16 mm."""
    dev = probe.compare(bracket, bracket, defines={"rib": "2.8"})["deviation_surface"]["candidate_to_original"]
    assert dev["p50"] == 0 and dev["max"] == pytest.approx(0.1, abs=1e-6)
    low, high = dev["worst5"]["bbox_min"], dev["worst5"]["bbox_max"]
    assert low[0] > 3 and high[0] < 7 and dev["worst5"]["threshold"] > 1e-4


@pytest.mark.parametrize("name", ["apart", "beside a ball", "in a ball"])
def test_far_points_have_the_exact_distance(name, monkeypatch):
    b = b3d()
    one, other = {"apart": (b.Box(10, 4, 10), b.Pos(60, 0, 0) * b.Box(30, 20, 6)),
                  "beside a ball": (b.Pos(40, 9, 0) * b.Box(10, 4, 10), b.Sphere(10)),
                  "in a ball": (b.Pos(1, 2, 0) * b.Box(2, 2, 2), b.Sphere(10))}[name]
    a, lattice = fit._lattice(one, 0.05, 1.0), fit._lattice(other, 0.05, 1.0)
    monkeypatch.setattr(fit, "_DIST_PAIRS", 5000)                     # so that the boxes are asked
    P, V, T = a[0], lattice[2], lattice[3]
    tri = V[T]
    brute = np.array([np.linalg.norm(fit._closest_on_triangles(np.tile(p, (len(T), 1)), tri[:, 0], tri[:, 1], tri[:, 2]) - p,
                                     axis=1).min() for p in P])
    assert np.allclose(fit._surface_distances(P, lattice), brute, atol=1e-9)
    assert math.isfinite(brute.max())


def test_a_post_on_a_trimmed_surface_is_a_cylinder_all_the_same(tmp_path):
    """Posts that touch the walls of their box: the cut leaves some of them on a trimmed surface, for which build123d
    gives no radius. They are cylinders with a radius for compare, for the inventory and for the mates census."""
    from build123d import Align, Box, BuildPart, Cylinder, GridLocations, Locations, Mode

    from maceff_agentcad import census, probe
    from maceff_agentcad.changes import read_faces
    low = (Align.CENTER, Align.CENTER, Align.MIN)
    with BuildPart() as made:
        Box(60, 40, 25, align=low)
        with Locations((0, 0, 2)):
            Box(56, 36, 25, align=low, mode=Mode.SUBTRACT)
        with GridLocations(48, 28, 2, 2):
            with Locations((0, 0, 2)):
                Cylinder(4, 20, align=low)
                Cylinder(1.6, 20, align=low, mode=Mode.SUBTRACT)
    part = made.part
    assert any(f.radius is None for f in part.faces() if "CYLINDER" in str(f.geom_type)), "the case is no longer made"
    radii = [f.get("radius") for f in read_faces(part) if f["kind"] == "cylinder"]
    assert radii and all(r == pytest.approx(4) or r == pytest.approx(1.6) for r in radii)
    assert all(c["radius"] for c in probe.inventory(part)["cylinders"])
    said = []
    assert len(census._cylinders(part, said)) == 8 and not said


def test_a_post_that_comes_free_of_its_wall_is_the_same_post():
    """Found by Bez: told as a rounded side gone and a round one new, though it stands where it stood."""
    from build123d import Box, Cylinder, Pos

    def box(d):
        return Box(30, 30, 10) - Pos(0, 0, 2) * Box(26, 26, 10) + Pos(-9.5, 0, 1) * Cylinder(d / 2, 8)
    assert "rounded side r 4 along z at x -9.5, y 0: now round d 6, all the way round" in said(box(8), box(6))
    assert "round d 6 along z at x -9.5, y 0: now rounded side r 4, no longer all the way round" in said(
        box(6), box(8))


def test_a_gap_filled_between_two_posts_is_a_change():
    """Found by Bez: every plane of the one part is in the other too, and nothing was said."""
    from build123d import Box, Pos

    def cubes(*places):
        first, *rest = [Pos(*p) * Box(1, 1, 1) for p in places]
        return first + rest
    posts = [(0, 0, 0), (0, 1, 0), (2, 0, 0), (2, 0, 1)]
    apart, filled = cubes(*posts), cubes(*posts, (1, 0, 0))
    for one, other in ((apart, filled), (filled, apart)):
        assert said(one, other) == ["no side moved, came or went, but some are larger, smaller or joined"]


def _lobed(lobes, rim=0.0, deep=1.5):
    """A knob whose sides' centres all lie on its axis, though it isn't round about it."""
    from build123d import Axis, BuildLine, BuildPart, BuildSketch, Spline, extrude, fillet, make_face
    around = [2 * math.pi * k / 60 for k in range(60)]
    far = [10 + deep * math.cos(lobes * a) for a in around]
    with BuildPart() as made:
        with BuildSketch():
            with BuildLine():
                Spline(*((r * math.cos(a), r * math.sin(a)) for r, a in zip(far, around)), periodic=True)
            make_face()
        extrude(amount=8)
        if rim:
            fillet(made.edges().group_by(Axis.Z)[-1], rim)
    return made.part


@pytest.mark.parametrize("name", ["lobed", "lobed with a rounded rim", "two scaled balls", "a scaled ball", "an elliptic rod"])
def test_a_part_with_its_centres_on_one_line_is_known_when_turned(name):
    """Found by Bez: the line gives the axis, and nothing gave the angle about it."""
    from build123d import Ellipse, Pos, Rot, Sphere, extrude, scale
    part = {"lobed": lambda: _lobed(3), "lobed with a rounded rim": lambda: _lobed(3, 1),
            "two scaled balls": lambda: scale(Sphere(5), (1, 1.4, 1)) + Pos(0, 0, 7) * scale(Sphere(5), (1.3, 1, 1)),
            "a scaled ball": lambda: scale(Sphere(5), (1, 1.4, 1.9)), "an elliptic rod": lambda: extrude(Ellipse(8, 5), 12)}[name]()
    assert changes.face_changes(part, Rot(0, 25, 0) * part)["motion"] == "turned 25 deg about y"
    assert changes.face_changes(part, Rot(0, 0, 37.3) * part)["motion"] == "turned 37.3 deg about z"
    assert changes.face_changes(part, Pos(3, -2, 7) * Rot(200, 71, 133) * part)["same_part"]


def test_a_lobed_knob_turned_on_its_plate_is_still_another_part():
    from build123d import Box, Pos, Rot
    knob = Pos(0, 0, 2) * _lobed(3)
    assert not changes.face_changes(Box(40, 40, 4) + knob, Box(40, 40, 4) + Rot(0, 0, 17) * knob)["same_part"]


@pytest.mark.parametrize("lobes, deep", [(3, 1.5), (6, 1.0)])
def test_a_knob_turned_and_then_bored_is_known(lobes, deep):
    """Found by Bez: the bore's seam stays where it was, and gives the wrong angle; and of six lobes, turned, the kernel
    gives another volume."""
    from build123d import Cylinder, Rot
    knob, bore = _lobed(lobes, deep=deep), Cylinder(3, 40)
    assert changes.face_changes(knob - bore, Rot(0, 0, 37.3) * knob - bore)["same_part"]


def test_a_hollow_is_not_a_loose_ball():
    from build123d import Box, Compound, Sphere
    hollow = Box(24, 24, 24) - Sphere(1)
    assert not changes.face_changes(hollow, Compound([hollow.solids()[0], Sphere(1)]))["same_part"]
    assert not changes.face_changes(hollow, Compound([Box(24, 24, 24), Sphere(1)]))["same_part"]


def _drilled(*at, d=5):
    b3d = pytest.importorskip("build123d")
    part = b3d.Box(200, 40, 5)
    for x, y in at:
        part -= b3d.Pos(x, y, 0) * b3d.Cylinder(d / 2, 30)
    return part


@pytest.mark.parametrize("was,now,told", [
    ([(-60, 0)], [(60, 5)], ["hole d 5 along z at x -60, y 0: moved 120.104 mm to x 60, y 5"]),
    ([(-60, 0), (-45, 0), (-30, 0)], [(0, 0), (15, 0), (30, 0)],                       # a row, by more than its length
     ["3 x hole d 5 along z: moved 60 mm towards +x, at x -30, y 0; x -45, y 0; x -60, y 0"]),
    ([(-60, 0), (-40, 0)], [(60, 0)],
     ["2 x hole d 5 along z: gone, at x -40, y 0; x -60, y 0", "hole d 5 along z at x 60, y 0: new"])])
def test_a_hole_that_went_far_is_still_the_same_hole(was, now, told):
    from maceff_agentcad.changes import face_changes, short_lines
    assert short_lines(face_changes(_drilled(*was), _drilled(*now))) == told


def test_another_size_far_away_is_another_hole():
    from maceff_agentcad.changes import face_changes, short_lines
    assert short_lines(face_changes(_drilled((-60, 0)), _drilled((60, 0), d=8))) \
        == ["hole d 5 along z at x -60, y 0: gone", "hole d 8 along z at x 60, y 0: new"]


def test_the_floor_of_a_counterbore_goes_with_its_hole():
    b3d = pytest.importorskip("build123d")
    from maceff_agentcad.changes import face_changes, short_lines
    part = lambda x: _drilled((x, 0)) - b3d.Pos(x, 0, 2) * b3d.Cylinder(4, 2)
    assert "flat side towards +z at z 1: moved 90 mm towards +x" in short_lines(face_changes(part(-50), part(40)))


@pytest.mark.parametrize("old, new", [
    ([(-60, -20, 0), (-59.5, 20, 0)], [(30.4, -20, 0), (30, 20, 0)]),              # sorted by x they crossed
    ([(x, 0, 0) for x in (-15, -5, 5, 15)], [(x, 0, 0) for x in (-45, -15, 15, 45)]),   # nearest first they cross
    ([(x, y, 0) for x in (-9, 0, 9) for y in (-6, 6)], [(3 * x + 90, y + 0.2, 0) for x in (-9, 0, 9) for y in (-6, 6)])])
def test_a_group_that_went_far_keeps_who_is_who(old, new):
    from maceff_agentcad.changes import _as_a_group
    n = len(old)
    assert _as_a_group(old, new[::-1]) == [(k, n - 1 - k) for k in range(n)]


def test_a_change_is_told_the_same_however_both_parts_lie():
    """The floor of a cone-ended pocket that moved was told while the part lay straight, and not when it was turned: the
    upright boxes of the old floor and the new one then share a corner."""
    import build123d as b3d
    from maceff_agentcad.changes import face_changes

    def part(x):
        return b3d.Box(40, 30, 12) - b3d.Pos(x, 4, 5) * b3d.Cone(1, 3, 2)

    def posts(x):
        return b3d.Box(40, 30, 4) + b3d.Pos(-10, 0, 5) * b3d.Box(4, 6, 6) + b3d.Pos(x, 0, 5) * b3d.Box(4, 6, 6)

    for make, was, now in ((part, 0.5, 2.5), (posts, 2, 9)):
        for deg in (0, 37, 71):
            def turned(shape):
                return shape.rotate(b3d.Axis((0, 0, 0), (1, 2, 3)), deg)
            told = face_changes(turned(make(was)), turned(make(now)))["changes"]
            kinds = sorted((c["kind"], c["what"]) for c in told)
            if not deg:
                straight = kinds
                assert len(told) == 2, told
            assert kinds == straight, (deg, told)


def test_flat_sides_whose_boxes_touch_are_not_told_as_one_pocket():
    import build123d as b3d
    from maceff_agentcad.changes import _together, read_faces
    apart = b3d.Compound([b3d.Pos(0, 0, 0) * b3d.Rectangle(10, 1), b3d.Pos(0, 3, 0) * b3d.Rectangle(10, 1)])
    for deg in (0, 45):
        assert len(_together(read_faces(apart.rotate(b3d.Axis.Z, deg)))) == 2
    assert len(_together(read_faces(b3d.Box(1, 2, 3)))) == 1
