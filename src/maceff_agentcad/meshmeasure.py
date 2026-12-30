"""Measured facts from a triangle mesh file.

Engines whose kernels do not expose geometry (OpenSCAD renders through its
CLI) still produce an STL, and an STL carries enough to fill the report's
tray: the bounding box, the enclosed volume (signed sum of tetrahedra, so a
consistently wound mesh reports the true volume) and the number of
connected bodies, which is the connectivity gate a render cannot be.

Every measurement is best effort: a missing dependency or an unreadable
file becomes a ``<key>_error`` entry, never an exception, so a failed
measurement cannot fail the export that produced the mesh.
"""

import struct
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from maceff_agentcad.textfile import Damaged


def read_stl(path: Path) -> Tuple["Any", "Any"]:
    """Vertices (N, 3) and triangle index rows (M, 3) from a binary or ASCII STL. Damaged (a ValueError) for a file
    that is neither, or that ends before its last triangle: the part of a mesh that is there would pass for the whole."""
    import numpy as np

    data = Path(path).read_bytes()
    if data[:5] == b"solid" and (b"vertex" in data[:4096] or b"endsolid" in data[:4096]) and not _looks_binary(data):
        pts = []
        for n, line in enumerate(data.decode("ascii", errors="replace").splitlines(), 1):
            parts = line.split()
            if parts and parts[0] == "vertex":
                try:
                    x, y, z = parts[1:]
                    pts.append([float(x), float(y), float(z)])
                except ValueError:
                    raise Damaged(path, "an STL", f"line {n} is not a vertex with three numbers") from None
        if len(pts) % 3 or not data.rstrip().rsplit(b"\n", 1)[-1].lstrip().startswith(b"endsolid"):    # of the last solid
            raise Damaged(path, "an STL", f"it stops after {len(pts) // 3} triangles, without its last line")
        V = np.array(pts, dtype=np.float64).reshape(-1, 3)
    else:
        if len(data) < 84:
            raise Damaged(path, "an STL", f"it holds {len(data)} bytes, and the header alone is 84")
        count = struct.unpack_from("<I", data, 80)[0]
        if len(data) < 84 + 50 * count:
            raise Damaged(path, "an STL", f"where an STL counts its triangles it says {count:,}, and there is room for "
                                          f"{(len(data) - 84) // 50:,}")
        rec = np.frombuffer(data, dtype=np.dtype([("n", "<3f4"), ("v", "<9f4"), ("a", "<u2")]), count=count, offset=84)
        V = rec["v"].astype(np.float64).reshape(-1, 3)
    if not np.isfinite(V).all():
        raise Damaged(path, "an STL", f"{int((~np.isfinite(V).all(axis=1)).sum())} of its vertices are not at any place (nan or inf)")
    F = np.arange(len(V)).reshape(-1, 3)
    return V, F


def _looks_binary(data: bytes) -> bool:
    if len(data) < 84:
        return False
    count = struct.unpack_from("<I", data, 80)[0]
    return len(data) == 84 + 50 * count


def _cavities(V, tri, label, count: int) -> int:
    """How many of the connected surfaces are walls of a hollow: wound the other way round than the mesh as a whole,
    and inside the box of a surface that isn't."""
    import numpy as np
    of, corners = label[tri[:, 0]], V[tri]
    volume = np.bincount(of, np.einsum("ij,ij->i", corners[:, 0], np.cross(corners[:, 1], corners[:, 2])), minlength=count)
    lo, hi = np.full((count, 3), np.inf), np.full((count, 3), -np.inf)
    np.minimum.at(lo, of, corners.min(axis=1))
    np.maximum.at(hi, of, corners.max(axis=1))
    inner = volume * np.sign(volume.sum()) < 0
    return sum(bool(np.any(~inner & np.all(lo <= lo[k], axis=1) & np.all(hi >= hi[k], axis=1))) for k in np.nonzero(inner)[0])


def _groups(rows, cols, n: int) -> int:
    """How many groups ``n`` items fall into when each of ``rows`` is joined to its partner in ``cols``."""
    import numpy as np
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    return int(connected_components(coo_matrix((np.ones(len(rows), dtype=np.int8), (rows, cols)), shape=(n, n)), directed=False)[0])


def mesh_counts(V, tri) -> Dict[str, int]:
    """The ``counts`` of a mesh: its solids, and its through holes where they can be told."""
    counts = {"solids": count_bodies(V, tri)}
    try:
        holes = count_through_holes(tri)
    except MemoryError:                                 # a mesh of many millions of triangles; the solids are known
        holes = None
    return {**counts, **({} if holes is None else {"through_holes": holes})}


def count_bodies(V, tri) -> int:
    """The bodies of a mesh: its connected surfaces, less those that are walls of a hollow. ``tri`` holds the
    three vertex numbers of each triangle, a corner that triangles share having one number."""
    import numpy as np
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    used, tri = np.unique(tri, return_inverse=True)     # a vertex no triangle uses is no body
    V, tri = V[used], tri.reshape(-1, 3)
    rows, cols = np.concatenate([tri[:, 0], tri[:, 1]]), np.concatenate([tri[:, 1], tri[:, 2]])
    graph = coo_matrix((np.ones(len(rows), dtype=np.int8), (rows, cols)), shape=(len(V), len(V)))
    count, label = connected_components(graph, directed=False)
    return int(count) - _cavities(V, tri, label, count)


def count_through_holes(tri) -> Optional[int]:
    """The ways through the bodies of a mesh: one for a tube, none for a cup or a hollow ball, three where two drilled
    holes cross. It is the number of surfaces less half their Euler number. None where the mesh has an edge that is not
    shared by exactly two triangles, for then nothing can be said. ``tri`` is as for ``count_bodies``."""
    import numpy as np
    tri = np.asarray(tri, dtype=np.int64)
    # one with two corners at one point (at a cone's tip, say) is only an edge
    tri = tri[(tri[:, 0] != tri[:, 1]) & (tri[:, 1] != tri[:, 2]) & (tri[:, 2] != tri[:, 0])]
    n = 3 * len(tri)
    if n == 0:
        return 0
    if n % 2:
        return None
    a = tri.ravel()
    start = np.arange(n, dtype=np.int32)                # each corner, and the next one round its triangle
    end = np.roll(start.reshape(-1, 3), -1, axis=1).ravel()
    b = a[end]
    turned = a > b
    key = np.where(turned, b, a) * (int(a.max()) + 1) + np.where(turned, a, b)
    order = np.argsort(key, kind="stable")
    key = key[order]
    if np.any(key[::2] != key[1::2]) or np.any(key[1:-1:2] == key[2::2]):
        return None
    # The two triangles at an edge share its ends. A point where two sheets touch is two points, one of each sheet.
    low, high = np.where(turned, end, start)[order], np.where(turned, start, end)[order]
    del key, order, turned
    rows, cols = np.concatenate([low[::2], high[::2]]), np.concatenate([low[1::2], high[1::2]])
    points = _groups(rows, cols, n)
    surfaces = _groups(np.concatenate([rows, start]), np.concatenate([cols, end]), n)
    twice = 2 * surfaces - (points - n // 2 + len(tri))
    return twice // 2 if twice % 2 == 0 else None       # an odd number: a surface with one side only


def measure_stl(path: Path) -> Dict[str, Any]:
    """bbox_min, bbox_size, volume, facet_count and counts (solids, through_holes) of an STL file."""
    md: Dict[str, Any] = {}
    try:
        import numpy as np
        V, F = read_stl(path)
    except ImportError as e:
        md["mesh_error"] = f"numpy unavailable: {e}"
        return md
    except (OSError, ValueError, struct.error) as e:
        md["mesh_error"] = f"unreadable STL: {e}"
        return md
    if len(V) == 0:
        md.update(mesh_error="empty mesh", counts={"solids": 0, "through_holes": 0})
        return md

    md["facet_count"] = int(len(F))
    lo, hi = V.min(axis=0), V.max(axis=0)
    md["bbox_min"] = [float(v) for v in lo]
    md["bbox_size"] = [float(v) for v in hi - lo]

    a, b, c = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    md["volume"] = float(abs(np.einsum("ij,ij->i", a, np.cross(b, c)).sum()) / 6.0)

    try:
        # Merge coincident vertices (STL repeats them per triangle) by
        # quantising to a fraction of the bounding box, then count.
        scale = max(float((hi - lo).max()), 1e-9) * 1e-7
        keys = np.round(V / scale).astype(np.int64)
        _, first, inv = np.unique(keys, axis=0, return_index=True, return_inverse=True)
        md["counts"] = mesh_counts(V[first], inv.reshape(-1, 3))
    except ImportError as e:
        md["counts_error"] = f"scipy unavailable for connectivity: {e}"
    except (ValueError, MemoryError) as e:
        md["counts_error"] = f"connectivity failed: {e}"
    return md
