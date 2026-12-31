"""The closed surfaces of a mesh, and which of them are rooms: a hollow with no opening is a shell of its own that lies
inside the part and faces the other way than its outside. An opening of any size joins the two."""

from typing import List, NamedTuple


class Shells(NamedTuple):
    of: object                  # the shell each triangle belongs to
    rooms: List[int]            # the shells that are rooms, largest first
    volume: object              # signed, by shell
    low: object                 # the box of each shell
    high: object


def read(points, triangles) -> Shells:
    """The shells of a mesh given by its points and each triangle's three of them. A body turned inside out beside the
    part, or a hole that crosses its wall as a shell of its own, is no room; nor is one whose surface has a gap."""
    import numpy as np
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    corners, tri = np.asarray(points, float), np.asarray(triangles).astype(np.int64)
    if len(corners) > len(tri):                                   # each triangle has corners of its own: join them
        corners, at = np.unique(corners.round(5), axis=0, return_inverse=True)
        tri = at.reshape(-1)[tri]
    n = len(corners)
    links = coo_matrix((np.ones(2 * len(tri)), (tri[:, [0, 1]].ravel(), tri[:, [1, 2]].ravel())), shape=(n, n))
    of = np.unique(connected_components(links, directed=False)[1][tri[:, 0]], return_inverse=True)[1].reshape(-1)
    a, b, c = (corners[tri[:, k]] - corners.mean(axis=0) for k in range(3))
    volume = np.bincount(of, np.einsum("ij,ij->i", a, np.cross(b, c)) / 6)
    edges = np.sort(tri[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
    _, first, uses = np.unique(edges[:, 0] * n + edges[:, 1], return_index=True, return_counts=True)
    single = first[uses % 2 == 1]                                 # a gap's edge, or that of a triangle with no width, at a
    single = single[edges[single, 0] != edges[single, 1]]         # ball's pole, from a point to itself
    with_a_gap = set(of[single // 3].tolist())
    low, high = np.full((len(volume), 3), np.inf), np.full((len(volume), 3), -np.inf)
    np.minimum.at(low, np.repeat(of, 3), corners[tri.ravel()])
    np.maximum.at(high, np.repeat(of, 3), corners[tri.ravel()])
    outside = volume[int(np.argmax((high - low).prod(axis=1)))]   # the way the largest shell faces
    solid = volume * outside > 0
    rooms = [k for k, v in enumerate(volume) if v * outside < 0 and k not in with_a_gap
             and (solid & (low < low[k]).all(axis=1) & (high > high[k]).all(axis=1)).any()]
    return Shells(of, sorted(rooms, key=lambda k: -abs(volume[k])), volume, low, high)
