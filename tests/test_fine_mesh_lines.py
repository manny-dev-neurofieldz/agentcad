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


def test_long_thin_facets_do_not_fill_the_columns():
    """A tall vase seen from the side: each facet crosses many columns, and listing it in all took a gigabyte."""
    a, z = np.linspace(0, 2 * np.pi, 3001), np.linspace(0, 100, 11)
    at = lambda i, k: np.stack([40 * np.cos(a[i]), 40 * np.sin(a[i]), np.full(len(i), z[k])], axis=1)  # noqa: E731
    i = np.arange(3000)
    tri = np.concatenate([np.stack(t, axis=1) for k in range(10) for t in
                          ((at(i, k), at(i + 1, k), at(i + 1, k + 1)), (at(i, k), at(i + 1, k + 1), at(i, k + 1)))])
    mesh = meshprobe.Mesh("vase.stl", tri)
    for y in (0.013, 20.0, 39.9):
        for origin in ((0.0, y, 5.0), (0.0, y, 50.0), (0.0, y, 77.7)):
            t, s, _ = meshprobe.crossings(mesh, origin, (1.0, 0.0, 0.0))
            assert t == pytest.approx([-np.sqrt(1600 - y * y), np.sqrt(1600 - y * y)], abs=1e-3) and s.tolist() == [-1, 1]
    columns = mesh._columns[0]
    assert len(columns.triangles) <= meshprobe._LISTED * len(tri)
    assert len(mesh.beside(0, np.array([0.0, 20.0, 50.0]))) < 0.05 * len(tri)


def test_facets_wider_than_the_limit_get_wider_columns_and_are_sorted_too():
    """Every facet as tall as the part is over the limit at first: all were tried for every line."""
    i = np.arange(8000)
    at = lambda i, z: np.stack([np.zeros(len(i)), i / 80.0, np.full(len(i), z)], axis=1)  # noqa: E731
    mesh = meshprobe.Mesh("fence.stl", np.stack([at(i, 0.0), at(i + 1, 0.0), at(i + 1, 100.0)], axis=1))
    tried = [mesh.beside(0, np.array([0.0, y, 25.0])) for y in (1.0, 1.0, 1.01, 50.0, 99.0)]
    assert tried[1] is None and max(map(len, tried[2:])) < 0.25 * mesh.n_triangles and not len(mesh._columns[0].wide)


def test_a_flat_mesh_has_columns_too():
    tri = soup()
    tri[:, :, 0] = 7.0                                                  # no size across: one column wide
    mesh = meshprobe.Mesh("flat.stl", tri)
    for _ in range(4):
        t, _, tied = meshprobe.crossings(mesh, (7.0, 20.0, 0.0), (0.0, 0.0, 1.0))
    assert mesh._columns and tied and len(t) == 0                       # it lies in the plane of every triangle
    assert len(meshprobe.crossings(mesh, (0.0, 20.2, 20.3), (1.0, 0.0, 0.0))[0]) > 0
