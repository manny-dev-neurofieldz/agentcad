"""The point-to-triangle deviation stays bounded on a surface with many small triangles beside large ones.

It once gathered, around every lattice point, every triangle with a lattice point within (distance + the
spacing of the LARGEST cell on the part). A perforated plate (two big face triangles, thousands of tiny wall
triangles) made that thousands of triangles per point and the pair lists reached tens of GB. The tests build
that surface directly as arrays, so they need no CAD kernel and run in seconds.
"""

import tracemalloc

import numpy as np
import pytest

pytest.importorskip("scipy")

from maceff_agentcad import fit


def perforated_plate(n_rings: int = 60, segs: int = 24, r: float = 0.6, wall: float = 6.0):
    """A 200 x 40 plate as two triangles, plus ``n_rings`` tiny cylinder walls (``segs`` quads each)."""
    verts, tris = [[-100, -20, 3], [100, -20, 3], [100, 20, 3], [-100, 20, 3]], [[0, 1, 2], [0, 2, 3]]
    for k in range(n_rings):
        cx, cy = -95 + (k % 30) * 6.0, -10 + (k // 30) * 6.0
        base = len(verts)
        for i in range(segs):
            a = 2 * np.pi * i / segs
            verts += [[cx + r * np.cos(a), cy + r * np.sin(a), 3.0], [cx + r * np.cos(a), cy + r * np.sin(a), 3.0 - wall]]
        for i in range(segs):
            j = (i + 1) % segs
            a0, b0, a1, b1 = base + 2 * i, base + 2 * i + 1, base + 2 * j, base + 2 * j + 1
            tris += [[a0, b0, a1], [b0, b1, a1]]
    return np.array(verts, dtype=float), np.array(tris, dtype=int)


def brute(P, V, T):
    out = np.full(len(P), np.inf)
    for t in T:
        Q = fit._closest_on_triangles(P, np.broadcast_to(V[t[0]], P.shape), np.broadcast_to(V[t[1]], P.shape),
                                      np.broadcast_to(V[t[2]], P.shape))
        out = np.minimum(out, np.linalg.norm(Q - P, axis=1))
    return out


def test_surface_distances_equal_the_brute_force_distance():
    V, T = perforated_plate(n_rings=4, segs=12)
    lattice = fit._tri_lattice(V, T, 1.0)
    rng = np.random.default_rng(3)
    P = np.concatenate([lattice[0][rng.choice(len(lattice[0]), 150, replace=False)],
                        rng.uniform([-100, -20, -4], [100, 20, 5], size=(150, 3))])      # on the surface and off it
    assert np.allclose(fit._surface_distances(P, lattice), brute(P, V, T), atol=1e-9)


def test_surface_distances_peak_memory_stays_bounded():
    V, T = perforated_plate()
    lattice = fit._tri_lattice(V, T, 1.0)
    P = lattice[0] + np.array([0.0, 0.0, 0.01])            # a copy of the surface, shifted: most points read the shift
    tracemalloc.start()
    d = fit._surface_distances(P, lattice)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert d.max() <= 0.011
    assert peak < 400e6, f"peak {peak / 1e6:.0f} MB for {len(P)} points and {len(T)} triangles"
