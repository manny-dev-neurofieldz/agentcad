"""A report on a mesh is one on the part: cutting the triangles finer, evenly or on one side, leaves it as it was."""

import numpy as np
import pytest

from maceff_agentcad import qc
from maceff_agentcad.meshprobe import Mesh


def _box(x0, y0, z0, x1, y1, z1):
    """The twelve triangles of a box, wound outward."""
    c = np.array([[x, y, z] for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)], dtype=float)
    quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    return np.array([[c[q[0]], c[q[i]], c[q[i + 1]]] for q in quads for i in (1, 2)])


def _evenly(t):
    a, b, c = t[:, 0], t[:, 1], t[:, 2]
    ab, bc, ca = (a + b) / 2, (b + c) / 2, (c + a) / 2
    return np.concatenate([np.stack(p, axis=1) for p in ((a, ab, ca), (ab, b, bc), (ca, bc, c), (ab, bc, ca))])


def _on_one_side(t):
    """Three times, each triangle past the middle cut in three at its centre: its sides stay whole, so the mesh stays closed."""
    middle = (t[:, :, 0].min() + t[:, :, 0].max()) / 2
    for _ in range(3):
        far = t.mean(axis=1)[:, 0] > middle
        s, m = t[far], t[far].mean(axis=1)
        t = np.concatenate([t[~far], *(np.stack([s[:, i], s[:, (i + 1) % 3], m], axis=1) for i in range(3))])
    return t


#: A post with a plate over it, further out on one side; the plate is 0.6 mm thick.
LEDGE = np.concatenate([_box(-5, -5, 0, 5, 5, 10), _box(-3, -7, 10.5, 27, 13, 11.1)])


@pytest.mark.parametrize("finer", [_evenly, _on_one_side])
def test_a_finer_mesh_of_the_same_part_gives_the_same_report(finer):
    def report(tri):
        mesh = Mesh("part.stl", tri)
        found = {"overhang": qc.measure_overhang(mesh, 45), "wall": qc.measure_walls(mesh, 0.9)["regions"],
                 "floor": qc.measure_floors(mesh, 0.8)["regions"]}
        return {(kind, i, key): value for kind, regions in found.items() for i, region in enumerate(regions)
                for key, value in region.items() if key not in ("faces", "read_at")}

    plain, fine = report(LEDGE), report(finer(LEDGE))
    assert {kind for kind, _, _ in plain} == {"overhang", "floor"} and fine.keys() == plain.keys()
    for key, value in plain.items():
        assert fine[key] == pytest.approx(value, abs=1e-6), key


def test_an_overhang_is_placed_at_the_centre_of_its_area():
    [region] = qc.measure_overhang(Mesh("part.stl", _on_one_side(LEDGE)), 45)
    assert region["area_mm2"] == pytest.approx(600) and region["at"] == pytest.approx([12, 3, 10.5])
