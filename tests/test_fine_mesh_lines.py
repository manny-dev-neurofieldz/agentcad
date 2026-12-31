"""Lines along an axis through a fine mesh: sorted into columns, the triangles give what trying all of them gives."""
import numpy as np
import pytest

from maceff_agentcad import meshprobe


def soup(seed=3):
    """Triangles on a coarse lattice, so that lines meet vertices and edges, with fine ones and a few very wide."""
    rng = np.random.default_rng(seed)
    at = rng.integers(0, 40, size=(6000, 1, 3)).astype(float)
    small = at + rng.integers(-2, 3, size=(6000, 3, 3))
    fine = rng.uniform(0, 40, size=(3000, 1, 3)) + rng.uniform(-0.3, 0.3, size=(3000, 3, 3))
    wide = rng.integers(0, 41, size=(60, 3, 3)).astype(float)
    return np.concatenate([small, wide, fine, wide[::-1]])


def lines(mesh):
    rng = np.random.default_rng(5)
    yield from rng.uniform(-3, 43, size=(40, 3))
    yield from rng.integers(-3, 44, size=(40, 3)).astype(float)         # through vertices and along edges
    yield from (mesh.lo, mesh.hi, mesh.lo - 1e-9, mesh.hi + 1e-9)        # on the box and just off it


@pytest.mark.parametrize("axis", [0, 1, 2])
@pytest.mark.parametrize("sign", [1.0, -2.5])
def test_the_columns_give_every_crossing_in_the_same_order(axis, sign, monkeypatch):
    mesh = meshprobe.Mesh("soup.stl", soup())
    direction = np.zeros(3)
    direction[axis] = sign
    met = ties = 0
    for origin in lines(mesh):
        for rule in range(4):
            got = meshprobe.crossings(mesh, origin, direction, rule)
            with monkeypatch.context() as m:
                m.setattr(meshprobe, "_SORT_FROM", 10 ** 9)
                all_tried = meshprobe.crossings(mesh, origin, direction, rule)
            assert np.array_equal(got[0], all_tried[0]) and np.array_equal(got[1], all_tried[1]) and got[2] == all_tried[2]
            met, ties = met + len(got[0]), ties + got[2]
    assert list(mesh._columns) == [axis] and met > 1000 and ties > 50


def test_a_line_tries_few_triangles_of_a_fine_mesh():
    mesh = meshprobe.Mesh("fine.stl", soup()[6000:])                    # 3,000 fine triangles and 120 wide ones
    origin = np.array([20.2, 20.3, 0.0])
    assert mesh.beside(2, origin) is None and mesh.beside(2, origin) is None        # two lines are not worth sorting for
    assert len(mesh.beside(2, origin)) < 0.05 * mesh.n_triangles
    coarse = meshprobe.Mesh("few.stl", soup()[:500])
    assert all(coarse.beside(2, origin) is None for _ in range(9))


def test_a_flat_mesh_has_columns_too():
    tri = soup()
    tri[:, :, 0] = 7.0                                                  # no size across: one column wide
    mesh = meshprobe.Mesh("flat.stl", tri)
    for _ in range(4):
        t, _, tied = meshprobe.crossings(mesh, (7.0, 20.0, 0.0), (0.0, 0.0, 1.0))
    assert mesh._columns and tied and len(t) == 0                       # it lies in the plane of every triangle
    assert len(meshprobe.crossings(mesh, (0.0, 20.2, 20.3), (1.0, 0.0, 0.0))[0]) > 0
