"""Print poses compared: the areas of known solids, whole and per declared feature."""

import json
import math

import pytest

np = pytest.importorskip("numpy")

from maceff_agentcad import cli, meshprobe, poses, printers, qc  # noqa: E402
from tests.test_qc import FakeBoxEngine  # noqa: E402

LIMITS = {"max_overhang_deg": (45.0, "a test")}


def _boxes(*boxes):
    """A mesh of closed boxes (x0, y0, z0, x1, y1, z1), two triangles to a face."""
    tri = []
    for x0, y0, z0, x1, y1, z1 in boxes:
        c = [(x, y, z) for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)]
        for a, b, d, e in ((0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)):
            tri += [(c[a], c[b], c[d]), (c[a], c[d], c[e])]
    return meshprobe.Mesh("boxes.stl", np.asarray(tri, dtype=float))


@pytest.fixture(scope="module")
def table():
    """A 10 x 10 x 20 post with a 40 x 10 x 4 plate on it, over one side: an overhang of 30 x 10 when upright."""
    return _boxes((0, 0, 0, 10, 10, 20), (0, 0, 20, 40, 10, 24))


def _compare(mesh, ups, features=()):
    return poses.compare(mesh, [poses.parse_up(u) for u in ups], printers.registry(None)["mk4"], LIMITS, features)


def test_each_pose_has_its_height_its_bed_and_its_overhang():
    row, over = _compare(_boxes((0, 0, 0, 30, 10, 4), (10, 0, 4, 20, 10, 24)), ["z", "-z"])
    assert (row["height_mm"], row["bed_mm2"], row["overhang_mm2"], row["worst_deg"]) == pytest.approx((24, 300, 100, 90))
    assert over["bed_mm2"] == pytest.approx(100) and over["overhang_mm2"] == pytest.approx(300)
    assert row["fits"] and over["fits"]


def test_each_pose_says_when_it_tips(table):
    up, down = _compare(table, ["z", "-z"])
    x, z = (2000 * 5 + 1600 * 20) / 3600, (2000 * 10 + 1600 * 22) / 3600        # the middle of post and plate together
    assert up["tips_at_deg"] == pytest.approx(math.degrees(math.atan2(10 - x, z)))      # past the post's side: negative
    assert down["tips_at_deg"] == pytest.approx(math.degrees(math.atan2(5, 24 - z)))
    post, = _compare(_boxes((0, 0, 0, 10, 10, 100)), ["z"])
    assert post["tips_at_deg"] == pytest.approx(math.degrees(math.atan2(5, 50)))


def test_the_command_says_what_a_negative_lean_is(run):
    code, out, _ = run()
    assert code == 0 and "tips at deg" in out and "negative: it is out of balance" in out


def test_a_feature_gets_the_share_of_a_face_that_is_in_its_box(table):
    seal = {"name": "seal", "box": [20, 0, 19.9, 30, 10, 20.1], "limits": {}}
    lens = {"name": "lens", "box": [0, 0, 23.9, 40, 5, 24.1], "limits": {}}
    up, down = _compare(table, ["z", "-z"], [seal, lens])
    assert up["features"][0]["overhang_mm2"] == pytest.approx(100) and up["features"][0]["bed_mm2"] == 0
    assert up["features"][1] == {"name": "lens", "bed_mm2": 0, "overhang_mm2": 0}
    assert down["features"][0]["overhang_mm2"] == 0
    assert down["features"][1]["bed_mm2"] == pytest.approx(200)


def test_a_face_that_stands_on_its_edge_is_not_on_the_bed():
    plate = _boxes((0, 0, 0, 40, 40, 5))
    face = {"name": "face", "box": [0, 0, 5, 40, 40, 5], "limits": {}}
    side, flat = _compare(plate, ["x", "-z"], [face])
    assert side["features"] == [{"name": "face", "bed_mm2": 0, "overhang_mm2": 0}]
    assert flat["features"][0]["bed_mm2"] == pytest.approx(1600)
    off = {**face, "box": [0, 0, 5.04, 40, 40, 5.04]}               # a box a little beside its face still has it
    assert _compare(plate, ["-z"], [off])[0]["features"][0]["bed_mm2"] == pytest.approx(1600)


def test_a_features_own_limit_is_its_limit():
    wedge = [(0, 0, 0), (10, 0, 10), (10, 0, 0)]                   # its slope looks down at 45 deg when -z is up ... or +x
    a, b = np.array(wedge, dtype=float), np.array(wedge, dtype=float) + (0, 10, 0)
    tri = [(a[0], a[2], a[1]), (b[0], b[1], b[2])]
    for i, j in ((0, 1), (1, 2), (2, 0)):
        tri += [(a[i], a[j], b[j]), (a[i], b[j], b[i])]
    mesh = meshprobe.Mesh("wedge.stl", np.asarray(tri))
    strict = {"name": "strict", "box": [0, 0, 0, 10, 10, 10], "limits": {"max_overhang_deg": 40.0}}
    rows = _compare(mesh, ["-z", "x", "-x"], [strict])
    assert all(r["overhang_mm2"] == 0 for r in rows)                # 45 is not past 45
    assert max(r["features"][0]["overhang_mm2"] for r in rows) == pytest.approx(math.sqrt(200) * 10, rel=1e-3)


def test_a_bridge_is_no_overhang():
    row, = _compare(_boxes((0, 0, 0, 5, 10, 24), (25, 0, 0, 30, 10, 24), (5, 0, 20, 25, 10, 24)), ["z"])
    assert row["longest_bridge_mm"] == pytest.approx(20) and row["overhang_mm2"] == 0 and row["worst_deg"] is None


def test_a_round_part_lies_on_what_its_first_layer_covers():
    r, length, n = 3.0, 50.0, 90
    ring = [(r * math.cos(2 * math.pi * i / n), r * math.sin(2 * math.pi * i / n)) for i in range(n)]
    tri = []
    for (y0, z0), (y1, z1) in zip(ring, ring[1:] + ring[:1]):
        a, b, c, d = (0, y0, z0), (length, y0, z0), (length, y1, z1), (0, y1, z1)
        tri += [(a, c, b), (a, d, c), ((0, 0, 0), d, a), ((length, 0, 0), b, c)]
    row, = _compare(meshprobe.Mesh("rod.stl", np.asarray(tri, dtype=float)), ["z"])
    assert row["bed_mm2"] == pytest.approx(2 * math.sqrt(2 * r * 0.2 - 0.04) * length, rel=0.02)


def test_the_candidates_are_the_parts_own_pose_and_the_other_axes():
    names = [poses.name_of(p) for p in poses.candidates({"up": [0, 0, -2], "spin_deg": 30})]
    assert names == ["up -z, spin 30", "up x", "up -x", "up y", "up -y", "up z"]
    assert [poses.name_of(p) for p in poses.candidates(None)][0] == "up z" and len(poses.candidates(None)) == 6
    tilted = {"matrix": qc.pose_rotation({"up": [0, 1, 1]}).tolist()}
    assert poses.name_of(tilted) == "up 0,0.707,0.707" and len(poses.candidates(tilted)) == 7


@pytest.mark.parametrize("text", ["w", "0,0,0", "1,2", "1,2,nan", ""])
def test_a_direction_that_is_none_is_refused(text):
    with pytest.raises(ValueError, match="--up takes an axis"):
        poses.parse_up(text)


def test_the_share_of_a_triangle_in_a_box():
    tri = np.array([[(0, 0, 0), (10, 0, 0), (0, 10, 0)]], dtype=float)
    assert poses.share_in_box(tri, [0, 0, -1, 5, 5, 1])[0] == pytest.approx(0.5)
    assert poses.share_in_box(tri, [-1, -1, -1, 11, 11, 1])[0] == 1
    assert poses.share_in_box(tri, [6, 6, -1, 9, 9, 1])[0] == 0         # its bounding box is hit, the triangle is not
    assert poses.share_in_box(tri, [0, 0, 1, 9, 9, 2])[0] == 0


class _Shifted(FakeBoxEngine):
    """A box whose mesh starts at its own corner while the program built it at x = 100, with its top face declared
    and a pose of its own that turns that face down."""
    MESH_FRAME = True

    def _measure(self, source_path):
        return {**super()._measure(source_path), "mesh_offset": [100.0, 0.0, 0.0], "qc_annotations": [
            {"type": "feature", "name": "seal", "box": [100, 0, 229.9, 120, 20, 230.1], "limits": {}},
            {"type": "pose", "pose": {"up": [0, 0, -1]}}]}


@pytest.fixture
def run(tmp_path, monkeypatch, capsys):
    """``poses`` on a 20 x 20 x 230 box with one iteration: its exit code, stdout and stderr."""
    monkeypatch.setattr(cli, "_engine_for", lambda name, cfg: _Shifted())
    proj = tmp_path / "designs" / "tall"
    proj.mkdir(parents=True)
    (proj / "maceff-agentcad.toml").write_text(f'[project]\nname = "tall"\nengine = "fake"\n[output]\nbase_dir = "{tmp_path}"\n'
                                               'sub_dir = "designs"\ndefault_views = ["iso"]\n[qc]\nprinter = "mk4"\n')
    (proj / "tall.fake").write_text("volume = 10\nsize = 20, 20, 230\n")
    cli.main(["session", "start", str(proj)])
    cli.main(["session", "iterate", str(proj), str(proj / "tall.fake")])

    def call(*args):
        capsys.readouterr()
        try:
            code = cli.main(["poses", str(proj), *args]) or 0
        except SystemExit as e:
            code = e.code
        return (code, *capsys.readouterr())
    return call


def test_the_command_starts_from_the_programs_pose_and_places_its_features(run):
    code, out, _ = run("--json")
    rows = json.loads(out)["poses"]
    assert code == 0 and [r["name"] for r in rows] == ["up -z", "up x", "up -x", "up y", "up -y", "up z"]
    assert rows[0]["features"] == [{"name": "seal", "bed_mm2": pytest.approx(400), "overhang_mm2": 0}]
    assert [r["features"][0]["bed_mm2"] for r in rows[1:]] == pytest.approx([0, 0, 0, 0, 0], abs=5)
    assert [r["fits"] for r in rows] == [False, True, True, True, True, False]
    same = [run("--up", "-y", "--up", "-1,0,0"), run("--up=-y", "--up=-1,0,0")]
    assert same[0] == same[1] and same[0][0] == 0 and "up -x" in same[0][1] and "up -y" in same[0][1]
    code, out, _ = run("--up", "x")
    assert "230.0 (too large)" in out and "seal: 400 mm2 on the bed, 0 mm2 overhang" in out and "up y" not in out


def test_the_command_says_why_it_measures_nothing(run, monkeypatch):
    code, out, err = run("--printer", "form3")
    assert code == 2 and not out and "no overhang limit" in err and "--printer" in err
    monkeypatch.setattr(qc, "load_mesh", lambda stl: None)
    code, out, err = run()
    assert code == 2 and not out and "can't be read as a mesh" in err
