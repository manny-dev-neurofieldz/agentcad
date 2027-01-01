"""Fit: pose two parts and measure whether they mate.

A mate stated in one program is a hypothesis; only a check with both bodies
tests it. ``fit`` loads two exact shapes (STEP or build123d sources, each
with its own defines), poses the second, and reports:

* ``interference_mm3``: the volume of their intersection (zero is the only
  passing value for parts that must not touch);
* where they overlap, place by place, and how deep (``maceff_agentcad.overlaps``);
* ``clearance_mm``: the minimum distance between the bodies (line-to-line
  mates read 0.000 here while every single-part instrument passes);
* per named window, the minimum distance between the two surfaces inside
  an axis-aligned box, so a key tip and a flange are read separately, with a
  verdict against the window's nominal clearance;
* contacts: where the surfaces come within a threshold, as regions;
* an insertion sweep along an axis: the interference at each step of the
  second body sliding in, so a part that binds on the way in is seen;
* with an output directory, assembled, exploded and cutaway views and two
  sections through the mate's axis, overlapping material in red.

Either part may be an STL instead (a vendor mesh, an OpenSCAD export): the mesh must be closed,
and then interference is ESTIMATED (reported with its column spacing and an uncertainty, never as an
exact volume): exact along z, sampled on an XY grid of columns over the overlap of the two bounding boxes,
while clearance,
windows and contacts use exact point-to-triangle distances.

The pose comes from the datums each part declares for a mate
(``maceff_agentcad.mates``), from ``--map``, or from an offset and spin. A fit
record (time, both parts' parameter snapshots, verdict) goes into the print
manifests of both parts; ``session finalize`` fits every declared mate.
"""

import json
import math
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from maceff_agentcad import whole
from maceff_agentcad.textfile import said


def _b3d():
    from maceff_agentcad.engines.build123d_worker import _bootstrap
    return _bootstrap()


# --- mesh parts ---------------------------------------------------------------------------------

class _Vec:
    def __init__(self, v):
        self.X, self.Y, self.Z = (float(x) for x in v)


class _Box:
    """The part of a build123d bounding box that fit reads: ``size`` and ``center()``."""

    def __init__(self, lo, hi):
        self.lo, self.hi = lo, hi
        self.size = _Vec(hi - lo)

    def center(self):
        return _Vec((self.lo + self.hi) / 2.0)


class MeshPart:
    """A closed triangle mesh (an STL) standing where fit expects a build123d shape: it has a bounding box,
    a surface lattice, and can be moved. ``tri`` is (N, 3, 3), already in the pose it has."""
    kind = "mesh"

    def __init__(self, path, tri):
        import numpy as np
        self.path = Path(path)
        self.tri = np.ascontiguousarray(tri, dtype=float)
        pts = self.tri.reshape(-1, 3)
        self.lo, self.hi = pts.min(axis=0), pts.max(axis=0)
        edges = np.concatenate([np.linalg.norm(self.tri[:, 1] - self.tri[:, 0], axis=1),
                                np.linalg.norm(self.tri[:, 2] - self.tri[:, 1], axis=1),
                                np.linalg.norm(self.tri[:, 0] - self.tri[:, 2], axis=1)])
        self.mean_edge_mm = float(edges.mean())
        centre = (self.lo + self.hi) / 2.0
        a, b, c = self.tri[:, 0] - centre, self.tri[:, 1] - centre, self.tri[:, 2] - centre
        self.orient = -1.0 if float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum()) < 0 else 1.0

    @classmethod
    def load(cls, path: Path, require_closed: bool = True) -> "MeshPart":
        from maceff_agentcad.meshprobe import load_mesh
        mesh = load_mesh(Path(path))
        if require_closed:
            _require_closed(mesh)
        return cls(path, mesh.tri)

    def bounding_box(self) -> _Box:
        return _Box(self.lo, self.hi)

    def transformed(self, matrix: Sequence[Sequence[float]]) -> "MeshPart":
        import numpy as np
        M = np.asarray(matrix, dtype=float)
        tri = self.tri.reshape(-1, 3) @ M[:3, :3].T + M[:3, 3]
        return MeshPart(self.path, tri.reshape(-1, 3, 3))

    def lattice(self, step: float):
        """The surface lattice of :func:`_lattice` for this mesh (welded vertices, triangles covered at ``step``)."""
        from maceff_agentcad.meshprobe import Mesh
        V, T = Mesh(self.path, self.tri).welded()
        return _tri_lattice(V, T, step)

    def summary(self) -> Dict[str, Any]:
        return {"kind": "mesh", "source": str(self.path), "triangles": int(len(self.tri)),
                "mean_edge_mm": self.mean_edge_mm}


def _require_closed(mesh) -> None:
    """Refuse a mesh that is not a closed surface: interference by containment is meaningless on it.
    Names how many edges belong to one triangle (open) or to more than two (non-manifold), and where. One whose
    triangles don't all face the same way is refused too: its columns would read as empty."""
    import numpy as np
    pts, tris = mesh.welded()
    e = np.sort(np.concatenate([tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]]), axis=1)
    keys, counts = np.unique(e[:, 0].astype(np.int64) * len(pts) + e[:, 1], return_counts=True)
    open_, many = keys[counts == 1], keys[counts > 2]
    way = np.concatenate([tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]]).astype(np.int64)
    same = np.unique(way[:, 0] * len(pts) + way[:, 1], return_counts=True)[1] > 1
    if len(open_) or len(many):
        bits = []
        if len(open_):
            i, j = open_[0] // len(pts), open_[0] % len(pts)
            bits.append(f"{len(open_)} open edge(s) (each belongs to one triangle; the first runs from "
                        f"({', '.join(f'{x:.4g}' for x in pts[i])}) to ({', '.join(f'{x:.4g}' for x in pts[j])}))")
        if len(many):
            bits.append(f"{len(many)} non-manifold edge(s) (shared by more than two triangles)")
        raise ValueError(f"{mesh.path}: the mesh is not a closed surface: {'; '.join(bits)}. fit estimates interference "
                         f"by testing points for containment, which needs a closed mesh; repair the mesh or export a "
                         f"STEP from the source")
    if same.any():
        raise ValueError(f"{mesh.path}: some triangles face the wrong way ({int(same.sum())} edge(s) run the same way in both "
                         f"triangles that share them), so inside and outside can't be told; repair the mesh or export a STEP "
                         f"from the source")
    inverted = _inside_out_bodies(pts, tris)
    if inverted:
        x, y, z = inverted[0]
        raise ValueError(f"{mesh.path}: {len(inverted)} of its separate bodies face(s) the other way than the rest, the first "
                         f"around ({x:.4g}, {y:.4g}, {z:.4g}), and would be counted as empty space; repair the mesh or export a "
                         f"STEP from the source")


def _winding(point, tri, lo, hi) -> int:
    """How often the closed surfaces of ``tri`` (N, 3, 3; boxes ``lo``, ``hi``) go round a point, with their sign: the
    triangles straight above it, facing up less facing down. A point above an edge is given to one side of it only."""
    import numpy as np
    x, y, z = point
    T = tri[(lo[:, 0] <= x) & (hi[:, 0] >= x) & (lo[:, 1] <= y) & (hi[:, 1] >= y) & (hi[:, 2] > z)]
    inside = np.zeros(len(T), dtype=bool)
    for k in range(3):
        a, b = T[:, k, :2], T[:, (k + 1) % 3, :2]
        # from its smaller end, so that the two triangles that share an edge round it alike
        turn = ((a[:, 0] > b[:, 0]) | ((a[:, 0] == b[:, 0]) & (a[:, 1] > b[:, 1])))[:, None]
        (ax, ay), (bx, by) = np.where(turn, b, a).T, np.where(turn, a, b).T
        with np.errstate(divide="ignore", invalid="ignore"):
            inside ^= ((ay > y) != (by > y)) & (x < ax + (y - ay) * (bx - ax) / (by - ay))
    T = T[inside]
    n = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
    T, n = T[n[:, 2] != 0], n[n[:, 2] != 0]
    above = T[:, 0, 2] - ((x - T[:, 0, 0]) * n[:, 0] + (y - T[:, 0, 1]) * n[:, 1]) / n[:, 2] > z
    return int(np.sign(n[above, 2]).sum())


def _inside_out_bodies(pts, tris) -> List[Any]:
    """The centres of separate bodies that face against the mesh as a whole and aren't the wall of a cavity.
    A cavity's wall does face the other way, and lies inside bodies that face the right one."""
    import numpy as np
    try:
        from scipy.sparse import coo_matrix
        from scipy.sparse.csgraph import connected_components
    except ImportError as e:
        print(f"maceff_agentcad fit: whether a separate body is inside out needs scipy ({e}); not checked", file=sys.stderr)
        return []
    n = len(pts)
    ends = np.concatenate([tris[:, [0, 1]], tris[:, [1, 2]]])
    label = connected_components(coo_matrix((np.ones(len(ends), dtype=np.int8), (ends[:, 0], ends[:, 1])), shape=(n, n)),
                                 directed=False)[1][tris[:, 0]]
    names, label = np.unique(label, return_inverse=True)
    if len(names) < 2:
        return []
    order = np.argsort(label, kind="stable")
    starts = np.searchsorted(label[order], np.arange(len(names) + 1))
    tri = pts[tris[order]]
    rel = tri - (pts.min(axis=0) + pts.max(axis=0)) / 2.0
    volume = np.add.reduceat(np.einsum("ij,ij->i", rel[:, 0], np.cross(rel[:, 1], rel[:, 2])), starts[:-1]) / 6.0
    lo, hi = (f.reduceat(g(tri, axis=1), starts[:-1], axis=0) for f, g in ((np.minimum, np.min), (np.maximum, np.max)))
    sign = -1.0 if volume.sum() < 0 else 1.0
    small = 1e-9 * np.abs(volume).max()                      # a body without a volume faces no way
    against = np.flatnonzero(volume * sign < -small)
    looks = int(np.clip(3e8 / max(len(tri) * len(against), 1), 1, 24))        # points per body; fewer on a mesh with very many
    box_lo, box_hi = tri.min(axis=1), tri.max(axis=1)
    found = []
    for i in against:
        mine = slice(starts[i], starts[i + 1])
        some = tri[mine][np.linspace(0, starts[i + 1] - starts[i] - 1, looks).astype(int)]
        n = np.cross(some[:, 1] - some[:, 0], some[:, 2] - some[:, 0])
        n /= np.maximum(np.linalg.norm(n, axis=1), 1e-300)[:, None]
        # a point of each triangle, a little inside the body: a cavity may touch the wall around it
        points = np.einsum("tij,i->tj", some, (0.23, 0.36, 0.41)) + sign * 1e-4 * np.linalg.norm(hi[i] - lo[i]) * n
        # what the others, hollows with their sign, make of the place: material once or more, or the body isn't a cavity
        if any(sign * (_winding(q, tri, box_lo, box_hi) - _winding(q, tri[mine], box_lo[mine], box_hi[mine])) < 1 for q in points):
            found.append((lo[i] + hi[i]) / 2.0)
    return found


def load_part(source: Path, defines=None, require_closed: bool = True):
    """A part for fit and compare: a build123d shape (STEP or program) or a ``MeshPart`` (STL)."""
    from maceff_agentcad.probe import load_shape, require_solid
    source = Path(source)
    if source.suffix.lower() == ".stl":
        return MeshPart.load(source, require_closed=require_closed)
    shape = load_shape(source, defines)
    if require_closed:
        require_solid(shape, source.name, "interference")
    return shape


def _is_mesh(x) -> bool:
    return isinstance(x, MeshPart)


def _matrix_of(offset, spin_deg, axis):
    from maceff_agentcad.mates import map_transform
    return map_transform(axis, spin_deg, offset)


def pose(shape, offset: Sequence[float] = (0, 0, 0), spin_deg: float = 0.0, axis: str = "z"):
    """The shape moved by ``offset`` after a rotation of ``spin_deg`` about ``axis``."""
    if _is_mesh(shape):
        return shape.transformed(_matrix_of(offset, spin_deg, axis))
    b3d = _b3d()
    rot = {"x": (spin_deg, 0, 0), "y": (0, spin_deg, 0), "z": (0, 0, spin_deg)}[axis.lower()]
    return b3d.Pos(*offset) * (b3d.Rot(*rot) * shape)


def pose_matrix(shape, matrix: Sequence[Sequence[float]]):
    """The shape moved by a row-major 4x4 rigid transform (``maceff_agentcad.mates.pose_from_datums``)."""
    if _is_mesh(shape):
        return shape.transformed(matrix)
    b3d = _b3d()
    from OCP.gp import gp_Trsf
    trsf = gp_Trsf()
    trsf.SetValues(*[float(matrix[i][j]) for i in range(3) for j in range(4)])
    return b3d.Location(trsf) * shape


def interference(a, b) -> float:
    """The volume both bodies occupy: exact for two shapes, an estimate (see :func:`estimate_interference`)
    when either is a mesh, or when the kernel's own answer is not a valid body."""
    if _is_mesh(a) or _is_mesh(b):
        return estimate_interference(a, b)["mm3"]
    over, common = _shared(a, b)
    return estimate_interference(a, b)["mm3"] if over is None else over


def _shared(a, b):
    """The volume two shapes share and the material itself (None when there is none, or when the boolean raised).
    The volume is None when the kernel's answer is not a valid body: its volume is then wrong, by a factor of up to
    hundreds (two balls: the whole of the smaller one)."""
    try:
        common = a & b
        if common is None:
            return 0.0, None
        if not all(s.is_valid for s in (common if isinstance(common, list) else [common])):
            return None, None
        from maceff_agentcad.extent import volume_of
        return volume_of(common), common
    except Exception as e:  # a failed boolean is reported, never read as zero
        print(f"maceff_agentcad fit: intersection failed ({e}); interference unknown", file=sys.stderr)
        return float("nan"), None


SWEEP_REFINE_POINTS = 0           # kept for callers: the column method has no refinement budget (see estimate_interference)
REFINE_POINTS = 0
LATTICE_POINTS = 4_000_000        # columns in one estimate
SWEEP_LATTICE_POINTS = 1_000_000  # and in each position of an insertion sweep (it runs many)
MAX_COLUMNS_PER_AXIS = 4000       # a long thin overlap is not given more columns than this along its length
_JITTER = (1.234e-7, 2.718e-7)    # fraction of a cell the column positions are moved by, per axis


def _tri_of(part):
    """(N, 3, 3) triangles of a part: a mesh's own, a shape's tessellation (sag at most diagonal / 2000)."""
    import numpy as np
    if _is_mesh(part):
        return part.tri
    bb = part.bounding_box()
    tol = max(math.sqrt(bb.size.X ** 2 + bb.size.Y ** 2 + bb.size.Z ** 2) / 2000.0, 1e-6)
    verts, tris = part.tessellate(tolerance=tol, angular_tolerance=0.1)
    V = np.array([[v.X, v.Y, v.Z] for v in verts], dtype=float).reshape(-1, 3)
    return V[np.array(tris, dtype=int).reshape(-1, 3)]


def _orient_of(part) -> float:
    return part.orient if _is_mesh(part) else 1.0


def _extent(part):
    import numpy as np
    bb = part.bounding_box()
    if _is_mesh(part):
        return part.lo, part.hi
    return (np.array([bb.min.X, bb.min.Y, bb.min.Z]), np.array([bb.max.X, bb.max.Y, bb.max.Z]))


def _column_grid(lo, hi, columns: int):
    """Columns per axis (n) and cell size (h) for about ``columns`` square-ish XY cells over the box, never fewer
    than 4 along an axis (a thin overlap is still resolved) nor more than MAX_COLUMNS_PER_AXIS."""
    import numpy as np
    ext = np.maximum(np.asarray(hi[:2], dtype=float) - np.asarray(lo[:2], dtype=float), 1e-9)
    side = math.sqrt(float(ext[0] * ext[1]) / max(columns, 1))
    n = np.clip(np.ceil(ext / side), 4, MAX_COLUMNS_PER_AXIS).astype(int)
    return n, ext / n


def _crossings(tri, orient: float, origin, n, h):
    """Where the +z line through each column crosses the triangles: (column index, z, weight) arrays, the weight
    +1 where the line enters the body and -1 where it leaves. Column (i, j) is at origin + (i, j) * h and has
    index i * ny + j. ``origin`` is the cell centre moved by a hair (see _JITTER), so a line never runs along
    an edge or through a vertex of a mesh whose coordinates sit on round numbers."""
    import numpy as np
    nx, ny = int(n[0]), int(n[1])
    x0, y0 = origin
    P = tri[:, :, :2]
    ax_, ay_ = P[:, 0, 0], P[:, 0, 1]
    bx_, by_ = P[:, 1, 0], P[:, 1, 1]
    cx_, cy_ = P[:, 2, 0], P[:, 2, 1]
    area2 = (bx_ - ax_) * (cy_ - ay_) - (by_ - ay_) * (cx_ - ax_)           # > 0: normal points up
    i0 = np.clip(np.ceil((P[:, :, 0].min(axis=1) - x0) / h[0]), 0, nx).astype(np.int64)
    i1 = np.clip(np.floor((P[:, :, 0].max(axis=1) - x0) / h[0]), -1, nx - 1).astype(np.int64)
    j0 = np.clip(np.ceil((P[:, :, 1].min(axis=1) - y0) / h[1]), 0, ny).astype(np.int64)
    j1 = np.clip(np.floor((P[:, :, 1].max(axis=1) - y0) / h[1]), -1, ny - 1).astype(np.int64)
    wi, wj = np.maximum(i1 - i0 + 1, 0), np.maximum(j1 - j0 + 1, 0)
    live = np.nonzero((area2 != 0) & (wi > 0) & (wj > 0))[0]
    cols, zs_hit, wts = [], [], []
    done = 0
    while done < len(live):               # chunks bound the number of (triangle, column) pairs in memory
        size = np.cumsum((wi * wj)[live[done:]])
        take = max(1, int(np.searchsorted(size, 4_000_000)))
        k = live[done:done + take]
        done += take
        n_pairs = wi[k] * wj[k]
        t = np.repeat(k, n_pairs)
        within = np.arange(int(n_pairs.sum())) - np.repeat(np.cumsum(n_pairs) - n_pairs, n_pairs)
        ii = i0[t] + within // wj[t]
        jj = j0[t] + within % wj[t]
        px, py = x0 + ii * h[0], y0 + jj * h[1]
        w0 = ((bx_[t] - px) * (cy_[t] - py) - (by_[t] - py) * (cx_[t] - px)) / area2[t]
        w1 = ((cx_[t] - px) * (ay_[t] - py) - (cy_[t] - py) * (ax_[t] - px)) / area2[t]
        w2 = 1.0 - w0 - w1
        hit = (w0 >= 0) & (w1 >= 0) & (w2 >= 0)
        t, ii, jj, w0, w1, w2 = t[hit], ii[hit], jj[hit], w0[hit], w1[hit], w2[hit]
        cols.append(ii * ny + jj)
        zs_hit.append(w0 * tri[t, 0, 2] + w1 * tri[t, 1, 2] + w2 * tri[t, 2, 2])
        wts.append(-np.sign(area2[t]) * orient)
    if not cols:
        return np.zeros(0, np.int64), np.zeros(0), np.zeros(0)
    return np.concatenate(cols), np.concatenate(zs_hit), np.concatenate(wts)


def _intervals(col, z, w, ncol: int):
    """The z-intervals a body fills in each column, from its crossings: (column, z_in, z_out) arrays sorted by
    column and z, and a mask of the columns whose crossings do not close (they enter more often than they leave,
    which a closed surface never does except by a missed or doubled hit; their intervals are dropped)."""
    import numpy as np
    order = np.lexsort((z, col))
    col, z, w = col[order], z[order], np.rint(w[order]).astype(np.int64)
    colsum = np.bincount(col, weights=w, minlength=ncol).astype(np.int64)
    bad = colsum != 0
    keep = ~bad[col]
    col, z, w = col[keep], z[keep], w[keep]
    wind = np.cumsum(w)                    # each kept column sums to zero, so the running sum is its own winding
    prev = wind - w
    start, end = (prev <= 0) & (wind > 0), (prev > 0) & (wind <= 0)
    return col[start], z[start], z[end], bad


def _column_overlap(ia, ib, ncol: int):
    """Total length per column of the intersection of two interval sets (each: column, z_in, z_out, intervals of
    one set disjoint within a column): a sweep over both sets' endpoints, counting the bodies a point is inside."""
    import numpy as np
    ecol = np.concatenate([ia[0], ia[0], ib[0], ib[0]])
    ez = np.concatenate([ia[1], ia[2], ib[1], ib[2]])
    ed = np.concatenate([np.ones(len(ia[0]), np.int64), -np.ones(len(ia[0]), np.int64),
                         np.ones(len(ib[0]), np.int64), -np.ones(len(ib[0]), np.int64)])
    order = np.lexsort((ez, ecol))
    ecol, ez, ed = ecol[order], ez[order], ed[order]
    depth = np.cumsum(ed)                  # bodies the line is inside just after each event
    both = (depth[:-1] == 2) & (ecol[:-1] == ecol[1:])
    return np.bincount(ecol[:-1][both], weights=(ez[1:] - ez[:-1])[both], minlength=ncol)


def _outline_error(L, cell: float):
    """Bound on what reading the overlap at column centres can be wrong by: for every cell, its area times the
    larger of (largest - own) and (own - smallest) column length over the cell and its 8 neighbours, outside the
    box counting as zero. If the true mean length over a cell lies between its neighbourhood's extremes, that is
    the most the cell's own reading can be off. A cell on the overlap's outline (a neighbour at zero) contributes
    at least its own length or its neighbours' largest, whichever is more."""
    import numpy as np
    nx, ny = L.shape
    pad = np.zeros((nx + 2, ny + 2))
    pad[1:-1, 1:-1] = L
    hi = lo = L
    for di in (0, 1, 2):
        for dj in (0, 1, 2):
            view = pad[di:di + nx, dj:dj + ny]
            hi, lo = np.maximum(hi, view), np.minimum(lo, view)
    return float(np.maximum(hi - L, L - lo).sum()) * cell


def estimate_interference(a, b, points: int = LATTICE_POINTS, refine_points: int = REFINE_POINTS) -> Dict[str, Any]:
    """The overlap volume of two bodies, either of which may be a mesh: exact along z, sampled in x and y.

    A grid of about ``points`` columns (square-ish XY cells, at least 4 along each axis, over the overlap of the
    two bounding boxes) is laid out. A +z line through each column centre is crossed with the triangles of each
    body (a shape is tessellated to a sag of diagonal / 2000); between the crossings, where the running count of
    entries minus exits is positive, the line is inside, so each body fills a union of z-intervals in the column.
    The overlap in the column is the total length of the intersection of the two unions, computed exactly, and the
    volume is the sum over columns of that length times the cell area. The columns are moved by a hair
    (about 1e-7 of a cell) so no line runs along an edge or through a vertex of a mesh with round coordinates.

    What remains is the error of reading each cell at its centre. ``uncertainty_mm3`` bounds it: for every cell,
    its area times the larger of (largest - own) and (own - smallest) column length over the cell and its 8
    neighbours (outside the box counts as zero), summed; a column that did not close (see _intervals) adds its cell's area times the
    box's height. The bound holds when the length across a cell stays between its neighbours' extremes, as it does
    for a surface that bends more slowly than the cell size; it does not cover the tessellation of a shape, and an
    overlap whose outline is thinner than a cell and lies between column centres can be missed entirely (then
    nothing is counted, and ``fit`` calls an overlap the surfaces come closer than ``spacing_mm`` to unresolved).
    ``spacing_mm`` is the larger cell side; ``refined_spacing_mm`` equals it and ``refine_levels`` and
    ``refine_points`` are 0: ``points`` is a column count here and ``refine_points`` is accepted and unused."""
    import numpy as np
    out: Dict[str, Any] = {"estimated": True,
                           "method": "exact z-intervals per column of the XY grid over the overlap of the "
                                     "bounding boxes; error bounded from the column lengths of neighbouring cells"}
    lo_a, hi_a = _extent(a)
    lo_b, hi_b = _extent(b)
    lo, hi = np.maximum(lo_a, lo_b), np.minimum(hi_a, hi_b)
    if (hi <= lo).any():
        out.update(mm3=0.0, spacing_mm=None, uncertainty_mm3=0.0, points=0, note="the bounding boxes do not overlap")
        return out
    n, h = _column_grid(lo, hi, points)
    ncol = int(n[0] * n[1])
    origin = (lo[0] + h[0] * (0.5 + _JITTER[0]), lo[1] + h[1] * (0.5 + _JITTER[1]))
    sets, bad = [], np.zeros(ncol, dtype=bool)
    for part in (a, b):
        col, z, w = _crossings(_tri_of(part), _orient_of(part), origin, n, h)
        c, z0, z1, b_ = _intervals(col, z, w, ncol)
        sets.append((c, z0, z1))
        bad |= b_
    length = _column_overlap(sets[0], sets[1], ncol)
    length[bad] = 0.0
    cell = float(h[0] * h[1])
    mm3 = float(length.sum()) * cell
    unc = _outline_error(length.reshape(int(n[0]), int(n[1])), cell) + int(bad.sum()) * cell * float(hi[2] - lo[2])
    i, j = np.nonzero(length.reshape(int(n[0]), int(n[1])) > 0)      # the box of the overlap itself, not of the parts' boxes
    out["overlap_box_mm"] = [float((i.max() - i.min() + 1) * h[0]), float((j.max() - j.min() + 1) * h[1]),
                             float(hi[2] - lo[2])] if len(i) else [0.0, 0.0, 0.0]
    out.update(mm3=mm3, spacing_mm=float(h.max()), spacing_axes_mm=[float(h[0]), float(h[1])],
               refined_spacing_mm=float(h.max()), refine_levels=0, uncertainty_mm3=unc, points=ncol,
               refine_points=0, columns_unreadable=int(bad.sum()))
    return out


def _estimate_shapes(a, b, points: int = LATTICE_POINTS) -> Dict[str, Any]:
    """:func:`estimate_interference` for two exact shapes whose cut failed. A mesh is its own facets; a round shape
    lies up to a sag of diagonal / 2000 outside its facets, so the uncertainty takes that depth over the faces of
    the overlap's box as well."""
    est = estimate_interference(a, b, points, 0)
    if est["mm3"] > 0:
        x, y, z = est["overlap_box_mm"]
        est["uncertainty_mm3"] += max(_diagonal(a), _diagonal(b)) / 2000.0 * 2.0 * (x * y + y * z + z * x)
    return est


def clearance(a, b, step: Optional[float] = None) -> float:
    """The smallest distance between the bodies. Exact for two shapes; with a mesh it is the smallest exact
    point-to-triangle distance from the points of one surface lattice to the other surface, both ways (so it
    is read to the lattice spacing); 0 is not reported for overlapping meshes here, see ``fit``."""
    if _is_mesh(a) or _is_mesh(b):
        try:
            return _surface_min_distance(a, b, step)
        except ImportError as e:
            print(f"maceff_agentcad fit: distance needs scipy ({e})", file=sys.stderr)
            return float("nan")
    try:
        return float(a.distance_to(b))
    except Exception as e:
        print(f"maceff_agentcad fit: distance failed ({e})", file=sys.stderr)
        return float("nan")


def _diagonal(part) -> float:
    bb = part.bounding_box()
    return math.sqrt(bb.size.X ** 2 + bb.size.Y ** 2 + bb.size.Z ** 2)


def _surface_min_distance(a, b, step: Optional[float]) -> float:
    import numpy as np
    from scipy.spatial import cKDTree
    tol = _diagonal(a) / 2000.0
    la, lb = _lattice(a, tol, step), _lattice(b, tol, step)
    best = float("inf")
    for p, other in ((la, lb), (lb, la)):
        tree = cKDTree(other[0])
        ub = tree.query(p[0])[0]
        cand = p[0][ub <= ub.min() + other[4] + 1e-9]       # the exact minimum is within one spacing of the bound
        best = min(best, float(_surface_distances(cand, other, tree).min()))
    return best


def _lattice(shape, tol: float, step: Optional[float] = None):
    """Points ON the surface, not just its tessellation vertices, with the triangle each lies on.

    A planar face tessellates to a few large triangles whose vertices sit at its corners, so a
    window in the middle of a flat lip would see no points at all and a nearest-vertex distance
    overstates the true gap. Every triangle is covered by a barycentric lattice whose spacing is
    ``step`` (default: the tessellation tolerance times 20), so flat faces are sampled as densely
    as curved ones. A mesh part is covered the same way.

    Returns (points, triangle index per point, vertices, triangles, spacing), where ``spacing``
    bounds the distance from any point of a triangle to the nearest lattice point on it.
    """
    import numpy as np
    step = step or tol * 20.0
    if _is_mesh(shape):
        return shape.lattice(step)
    verts, tris = shape.tessellate(tolerance=tol, angular_tolerance=0.1)
    V = np.array([[v.X, v.Y, v.Z] for v in verts], dtype=float).reshape(-1, 3)
    T = np.array(tris, dtype=int).reshape(-1, 3)
    return _tri_lattice(V, T, step)


class _Spacing(float):
    """The lattice spacing (the largest cell side), as a float, carrying each triangle's own in ``per_triangle``."""

    def __new__(cls, value, per_triangle):
        self = super().__new__(cls, value)
        self.per_triangle = per_triangle
        return self


def _tri_lattice(V, T, step: float):
    """A lattice over every triangle, seen from the vertex opposite its longest edge: ``n1`` steps along one
    adjacent edge and ``n2`` along the other (each at most ``step`` long, at most 256 of them), the points
    with i/n1 + j/n2 <= 1. A sliver is then covered by about length / step points, not (length / step)^2 / 2.
    ``spacing`` bounds the distance from any point of a triangle to the nearest lattice point on it (the
    longest side of a lattice cell)."""
    import numpy as np
    if len(T) == 0:
        return V, np.zeros(len(V), dtype=int), V, T, 0.0
    A, B, C = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
    lens = np.stack([np.linalg.norm(B - A, axis=1), np.linalg.norm(C - B, axis=1), np.linalg.norm(A - C, axis=1)], axis=1)
    k = lens.argmax(axis=1)                       # the longest edge: 0 is AB, 1 is BC, 2 is CA
    rot = np.stack([np.where(k == 0, 2, np.where(k == 1, 0, 1)), np.where(k == 0, 0, np.where(k == 1, 1, 2)),
                    np.where(k == 0, 1, np.where(k == 1, 2, 0))], axis=1)       # vertex rows: apex, then the longest edge's ends
    corners = np.stack([A, B, C], axis=1)
    O = corners[np.arange(len(T)), rot[:, 0]]
    P = corners[np.arange(len(T)), rot[:, 1]]
    Q = corners[np.arange(len(T)), rot[:, 2]]
    e1, e2 = P - O, Q - O
    n1 = np.clip(np.ceil(np.linalg.norm(e1, axis=1) / step), 1, 256).astype(int)
    n2 = np.clip(np.ceil(np.linalg.norm(e2, axis=1) / step), 1, 256).astype(int)
    cell = np.maximum.reduce([np.linalg.norm(e1 / n1[:, None], axis=1), np.linalg.norm(e2 / n2[:, None], axis=1),
                              np.linalg.norm(e1 / n1[:, None] - e2 / n2[:, None], axis=1)])
    points, owners = [], []
    pairs = n1.astype(np.int64) * 1000 + n2
    for pair in np.unique(pairs):
        sel = np.nonzero(pairs == pair)[0]
        m1, m2 = int(pair // 1000), int(pair % 1000)
        i, j = np.meshgrid(np.arange(m1 + 1), np.arange(m2 + 1), indexing="ij")
        keep = (i / m1 + j / m2) <= 1.0 + 1e-12
        u, v = i[keep] / m1, j[keep] / m2
        pts = O[sel][:, None, :] + u[None, :, None] * e1[sel][:, None, :] + v[None, :, None] * e2[sel][:, None, :]
        points.append(pts.reshape(-1, 3))
        owners.append(np.repeat(sel, len(u)))
    # the lattice reaches the two edges at the apex; the longest edge is sampled on its own, so every edge
    # of the triangle carries points at ``step`` (a window on a rim or a slot edge needs them)
    m = np.clip(np.ceil(np.linalg.norm(Q - P, axis=1) / step), 1, 1024).astype(int)
    for count in np.unique(m):
        sel = np.nonzero(m == count)[0]
        f = (np.arange(count + 1) / count)[None, :, None]
        points.append((P[sel][:, None, :] + f * (Q[sel] - P[sel])[:, None, :]).reshape(-1, 3))
        owners.append(np.repeat(sel, count + 1))
    return np.concatenate(points), np.concatenate(owners), V, T, _Spacing(cell.max(), cell)


def _points(shape, tol: float, step: Optional[float] = None):
    """The surface lattice of :func:`_lattice`, points only."""
    return _lattice(shape, tol, step)[0]


def _closest_on_triangles(P, A, B, C):
    """The closest point of triangle (A[k], B[k], C[k]) to P[k], row by row (Voronoi regions of
    the triangle, as in Ericson's Real-Time Collision Detection, 5.1.5)."""
    import numpy as np
    ab, ac = B - A, C - A
    ap, bp, cp = P - A, P - B, P - C
    d1, d2 = (ab * ap).sum(1), (ac * ap).sum(1)
    d3, d4 = (ab * bp).sum(1), (ac * bp).sum(1)
    d5, d6 = (ab * cp).sum(1), (ac * cp).sum(1)
    va, vb, vc = d3 * d6 - d5 * d4, d5 * d2 - d1 * d6, d1 * d4 - d3 * d2
    with np.errstate(divide="ignore", invalid="ignore"):
        denom = va + vb + vc
        Q = A + ab * (vb / denom)[:, None] + ac * (vc / denom)[:, None]              # inside the face
        regions = (  # later entries take precedence, so the order is Ericson's tests in reverse
            ((va <= 0) & (d4 - d3 >= 0) & (d5 - d6 >= 0), B + (C - B) * ((d4 - d3) / ((d4 - d3) + (d5 - d6)))[:, None]),
            ((vb <= 0) & (d2 >= 0) & (d6 <= 0), A + ac * (d2 / (d2 - d6))[:, None]),
            ((d6 >= 0) & (d5 <= d6), C),
            ((vc <= 0) & (d1 >= 0) & (d3 <= 0), A + ab * (d1 / (d1 - d3))[:, None]),
            ((d3 >= 0) & (d4 <= d3), B),
            ((d1 <= 0) & (d2 <= 0), A),
        )
        for mask, point in regions:
            Q[mask] = point[mask]
    bad = ~np.isfinite(Q).all(axis=1)          # a degenerate triangle: its nearest corner
    if bad.any():
        corners = np.stack([A[bad], B[bad], C[bad]], axis=1)
        nearest = np.linalg.norm(corners - P[bad][:, None, :], axis=2).argmin(axis=1)
        Q[bad] = corners[np.arange(len(corners)), nearest]
    return Q


_DIST_CHUNK = 20000      # points per batch (at most): bounds the candidate pairs held at once
_FAR = 8                 # lattice spacings: from here on the boxes are quicker than the lattice's points
_DIST_PAIRS = 2_000_000  # candidate pairs per batch (at most); a batch that gathers more is split


def _lattice_classes(lattice):
    """The lattice points grouped by the size of the triangle they lie on: (KD-tree, owner triangle per
    point, spacing bound) per octave of that bound. A lattice cell is part of its triangle, so its sides are
    no longer than the triangle's longest edge, nor than the lattice's global spacing (nor, when the lattice
    reports it, the cell of that triangle): the bound of a triangle is the smallest of them. A query then needs a ball of the class's own bound, not of the
    largest cell on the part (that ball gathers thousands of tiny triangles around every point)."""
    import numpy as np
    from scipy.spatial import cKDTree
    pts, owners, V, T, spacing = lattice
    A, B, C = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
    longest = np.maximum.reduce([np.linalg.norm(B - A, axis=1), np.linalg.norm(C - B, axis=1), np.linalg.norm(A - C, axis=1)])
    bound = np.minimum(longest, spacing)
    own = getattr(spacing, "per_triangle", None)
    if own is not None:                                  # the lattice knows each triangle's own cell
        bound = np.minimum(bound, own)
    top = max(float(bound.max()), 1e-300)
    cls = np.floor(np.log2(np.maximum(bound, top * 2.0 ** -40) / top) + 1e-12).astype(int)[owners]     # 0 for the largest
    out = []
    for c in np.unique(cls):
        sel = np.nonzero(cls == c)[0]
        out.append((cKDTree(pts[sel]), owners[sel], float(bound[owners[sel]].max())))
    return out


class _Boxes:
    """Triangles in blocks that lie together, each block and each triangle with its box: for points far from a
    surface, near which thousands of its lattice points are about as far as the nearest."""

    BLOCK = 32

    def __init__(self, V, T):
        import numpy as np
        self.V, self.T = V, T
        corners = V[T]
        self.lo, self.hi = corners.min(axis=1), corners.max(axis=1)
        mid = (self.lo + self.hi) / 2
        blocks, stack = [], [np.arange(len(T))]
        while stack:
            mine = stack.pop()
            if len(mine) <= self.BLOCK:
                blocks.append(mine)
                continue
            axis = int(np.argmax(np.ptp(mid[mine], axis=0)))
            half = len(mine) // 2
            mine = mine[np.argpartition(mid[mine, axis], half)]
            stack += [mine[:half], mine[half:]]
        self.members = np.concatenate(blocks)
        self.sizes = np.array([len(b) for b in blocks])
        self.starts = np.cumsum(self.sizes) - self.sizes
        self.block_lo = np.array([self.lo[b].min(axis=0) for b in blocks])
        self.block_hi = np.array([self.hi[b].max(axis=0) for b in blocks])

    @staticmethod
    def _to_box(P, lo, hi):
        """The distance of each point to its box: no triangle in it is nearer."""
        import numpy as np
        return np.sqrt((np.maximum(np.maximum(lo - P, P - hi), 0.0) ** 2).sum(axis=-1))

    def nearest(self, P, upper):
        """The exact distance of each point to the triangles, given an upper bound on it."""
        import numpy as np
        if len(P) * len(self.sizes) > _DIST_PAIRS and len(P) > 1:
            half = len(P) // 2
            return np.concatenate([self.nearest(P[:half], upper[:half]), self.nearest(P[half:], upper[half:])])
        reach = upper + 1e-9
        i, b = np.nonzero(self._to_box(P[:, None, :], self.block_lo, self.block_hi) <= reach[:, None])
        n = self.sizes[b]
        if int(n.sum()) > _DIST_PAIRS and len(P) > 1:
            half = len(P) // 2
            return np.concatenate([self.nearest(P[:half], upper[:half]), self.nearest(P[half:], upper[half:])])
        i = np.repeat(i, n)
        t = self.members[np.repeat(self.starts[b] - (np.cumsum(n) - n), n) + np.arange(int(n.sum()))]
        near = self._to_box(P[i], self.lo[t], self.hi[t]) <= reach[i]
        i, tri = i[near], self.T[t[near]]
        best = upper.copy()
        Q = _closest_on_triangles(P[i], self.V[tri[:, 0]], self.V[tri[:, 1]], self.V[tri[:, 2]])
        np.minimum.at(best, i, np.linalg.norm(Q - P[i], axis=1))
        return best


def _surface_distances(P, lattice, tree=None):
    """Distance from each point to the tessellated surface of ``lattice`` (exact to the tessellation,
    not to the lattice's sample points). The nearest lattice point bounds each distance from above; every
    triangle with a lattice point within that bound plus its own lattice spacing is tested, which includes
    the triangle holding the closest point. Triangles are searched by size class (see
    :func:`_lattice_classes`) and points go in batches, so the candidate pairs stay few. Points far from the
    surface have too many lattice points at about the same distance, and ask the triangles' boxes instead."""
    import numpy as np
    from scipy.spatial import cKDTree
    pts, owners, V, T, spacing = lattice
    if len(P) == 0 or len(T) == 0:
        return np.full(len(P), np.inf)
    tree = tree if tree is not None else cKDTree(pts)
    classes = _lattice_classes(lattice)
    out = np.empty(len(P))
    boxes: List[_Boxes] = []

    def refine(Pc, upper):
        """The distance of each point, given an exact upper bound ``upper`` on it."""
        radii = [upper + bound + 1e-9 for _, _, bound in classes]
        far = bool(boxes) and float(np.median(upper)) > _FAR * float(spacing)
        gathered = _DIST_PAIRS + 1 if far else sum(
            int(ct.query_ball_point(Pc, r, return_length=True).sum()) for (ct, _, _), r in zip(classes, radii))
        if gathered > _DIST_PAIRS and len(Pc) > 1:             # far from the surface: too many neighbours at once
            if not boxes:
                boxes.append(_Boxes(V, T))
            return boxes[0].nearest(Pc, upper)
        best, seen = upper.copy(), []
        for (ctree, cown, _), r in zip(classes, radii):
            near = ctree.query_ball_point(Pc, r)
            counts = np.fromiter((len(n) for n in near), dtype=np.int64, count=len(near))
            if counts.any():
                seen.append((np.repeat(np.arange(len(Pc), dtype=np.int64), counts),
                             cown[np.concatenate([np.asarray(n, dtype=np.int64) for n in near if len(n)])]))
        if seen:
            key = np.unique(np.concatenate([pp * len(T) + pt for pp, pt in seen]))
            pair_point, pair_tri = key // len(T), key % len(T)
            tri = T[pair_tri]
            Q = _closest_on_triangles(Pc[pair_point], V[tri[:, 0]], V[tri[:, 1]], V[tri[:, 2]])
            np.minimum.at(best, pair_point, np.linalg.norm(Q - Pc[pair_point], axis=1))
        return best

    for s in range(0, len(P), _DIST_CHUNK):
        Pc = P[s:s + _DIST_CHUNK]
        lattice_gap, nearest = tree.query(Pc)
        tri0 = T[owners[nearest]]            # the triangle of the nearest lattice point: an exact upper bound
        upper = np.minimum(lattice_gap, np.linalg.norm(
            _closest_on_triangles(Pc, V[tri0[:, 0]], V[tri0[:, 1]], V[tri0[:, 2]]) - Pc, axis=1))
        active = np.nonzero(upper > 1e-12)[0]          # a point on a triangle has distance zero: nothing is nearer
        if len(active):
            upper[active] = refine(Pc[active], upper[active])
        out[s:s + len(Pc)] = upper
    return out


def surface_deviation(original, candidate, step: Optional[float] = None) -> Dict[str, Any]:
    """Deviation point to triangle, both ways: the points of a lattice on one surface (spacing ``step``,
    default: the larger bounding-box diagonal / 150) to the other surface's triangles, each distance the
    exact distance to the nearest triangle. Unlike nearest-vertex, a flat face with distant vertices does not
    read as its vertex spacing. The floor is the tessellation of an exact source (its sag, a thousandth of the
    diagonal here) and a mesh's own faceting. Parts are shapes or ``MeshPart``s."""
    from maceff_agentcad.probe import deviation_stats
    step = step or max(_diagonal(original), _diagonal(candidate)) / 150.0
    tol = step / 20.0
    lo, lc = _lattice(original, tol, step), _lattice(candidate, tol, step)
    out: Dict[str, Any] = {"method": "point to triangle: lattice points of one surface to the other's triangles",
                           "step_mm": step}
    for name, (src, dst) in (("candidate_to_original", (lc, lo)), ("original_to_candidate", (lo, lc))):
        out[name] = deviation_stats(src[0], _surface_distances(src[0], dst))
    return out


def _triangles_of(lattice, chosen):
    """The lattice cut down to the triangles that own the ``chosen`` points, each with all of its points."""
    import numpy as np
    pts, owners, V, T, spacing = lattice
    kept = np.unique(owners[chosen])
    mine = np.isin(owners, kept)
    own = getattr(spacing, "per_triangle", None)
    return (pts[mine], np.searchsorted(kept, owners[mine]), V, T[kept],
            spacing if own is None else _Spacing(float(spacing), own[kept]))


def window_clearances(a, b, windows: Dict[str, Sequence[float]], tol: Optional[float] = None,
                      step: Optional[float] = None) -> Dict[str, Any]:
    """Minimum surface-to-surface distance inside each window box (x0,y0,z0,x1,y1,z1), both ways.

    ``tol`` is the tessellation tolerance (default: A's diagonal / 2000) and ``step`` the lattice
    spacing (default: 20 times ``tol``)."""
    import numpy as np

    bb = a.bounding_box()
    diag = math.sqrt(bb.size.X ** 2 + bb.size.Y ** 2 + bb.size.Z ** 2)
    tol = tol or diag / 2000.0
    la, lb = _lattice(a, tol, step), _lattice(b, tol, step)   # surface lattices, both bodies
    A, B = la[0], lb[0]
    out: Dict[str, Any] = {}
    for name, box in windows.items():
        lo, hi = np.array(box[:3], dtype=float), np.array(box[3:], dtype=float)
        in_a, in_b = np.all((A >= lo) & (A <= hi), axis=1), np.all((B >= lo) & (B <= hi), axis=1)
        ia, ib = A[in_a], B[in_b]
        if len(ia) == 0 or len(ib) == 0:
            out[name] = {"note": "one side has no surface in this window", "n_a": int(len(ia)), "n_b": int(len(ib))}
            continue
        # to the other side's triangles that reach into the window, not to their sample points
        d_ab, d_ba = _surface_distances(ia, _triangles_of(lb, in_b)), _surface_distances(ib, _triangles_of(la, in_a))
        out[name] = {"min_mm": float(min(d_ab.min(), d_ba.min())), "p05_mm": float(np.percentile(np.concatenate([d_ab, d_ba]), 5)),
                     "n_a": int(len(ia)), "n_b": int(len(ib))}
    return out


def contacts(a, b, threshold: float = 0.05, tol: Optional[float] = None, step: Optional[float] = None,
             link_mm: Optional[float] = None) -> List[Dict[str, Any]]:
    """Where the two bodies come within ``threshold`` of each other.

    The points of A's surface lattice whose distance to B's surface (exact to B's tessellation) is
    at most ``threshold``, and B's that come that close to A where none of A's points does (a small B
    lies between the points of a large A), joined into regions: points closer than ``link_mm`` (default:
    twice A's lattice spacing) belong to one region. Each region gives its centroid, bounding box,
    smallest distance and point count, largest first. Overlapping volume is ``interference``'s question;
    this one answers where the surfaces meet."""
    import numpy as np
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree

    bb = a.bounding_box()
    diag = math.sqrt(bb.size.X ** 2 + bb.size.Y ** 2 + bb.size.Z ** 2)
    tol = tol or diag / 2000.0
    lat_a, lat_b = _lattice(a, tol, step), _lattice(b, tol, step)

    def closest(points, other):
        reach = threshold + other[4]
        points = points[np.all((points >= other[0].min(axis=0) - reach) & (points <= other[0].max(axis=0) + reach), axis=1)]
        tree = cKDTree(other[0])
        # the nearest lattice point of the other is at most `spacing` farther than its surface: prune with it
        candidates = points[tree.query(points)[0] <= reach] if len(points) else points
        dist = _surface_distances(candidates, other, tree) if len(candidates) else np.empty(0)
        near = dist <= threshold + 1e-6         # a gap of the threshold itself is within it, whichever way it rounds
        return candidates[near], dist[near]
    link = link_mm or 2.0 * max(lat_a[4], 1e-6)
    close, dist = closest(lat_a[0], lat_b)
    from_b, dist_b = closest(lat_b[0], lat_a)
    if len(close) and len(from_b):
        unseen = cKDTree(close).query(from_b)[0] > link
        from_b, dist_b = from_b[unseen], dist_b[unseen]
    close, dist = np.concatenate([close, from_b]), np.concatenate([dist, dist_b])
    if len(close) == 0:
        return []
    pairs = cKDTree(close).query_pairs(link, output_type="ndarray")
    graph = coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(len(close), len(close)))
    n_regions, label = connected_components(graph, directed=False)
    out = []
    for k in range(n_regions):
        pts, d = close[label == k], dist[label == k]
        out.append({"centroid": [float(v) for v in pts.mean(axis=0)], "min": [float(v) for v in pts.min(axis=0)],
                    "max": [float(v) for v in pts.max(axis=0)], "min_mm": float(d.min()), "points": int(len(pts))})
    return sorted(out, key=lambda r: -r["points"])


DEFAULT_TOL_MM = 0.05


def judge_windows(results: Dict[str, Any], nominals: Dict[str, Sequence[Optional[float]]]) -> Dict[str, Dict[str, Any]]:
    """A verdict per declared window: ``fail`` when the measured clearance is below the nominal by
    more than the tolerance, ``pass`` otherwise, ``unmeasured`` when the window could not be measured
    (never a silent pass). ``nominals`` maps a window to (nominal_mm, tol_mm or None)."""
    verdicts: Dict[str, Dict[str, Any]] = {}
    for name, (nominal, tol) in nominals.items():
        if nominal is None:
            continue
        tol = DEFAULT_TOL_MM if tol is None else float(tol)
        measured = (results.get(name) or {}).get("min_mm")
        if measured is None:
            verdicts[name] = {"verdict": "unmeasured", "nominal_mm": nominal, "tol_mm": tol}
            continue
        ok = measured >= float(nominal) - tol
        verdicts[name] = {"verdict": "pass" if ok else "fail", "nominal_mm": float(nominal), "tol_mm": tol,
                          "min_mm": measured}
    return verdicts


def as_printed(res: Dict[str, Any], change: Mapping[str, Any]) -> Dict[str, Any]:
    """What is left of each window's smallest gap when both parts come out as measured prints did (``change`` from
    ``records.printed_change``). It holds for a gap all round or on both sides, a peg in a hole or a tab in a slot. Where the
    parts touch or overlap as drawn, the gap's own size isn't known, and the window is left out with a note."""
    windows: Dict[str, Any] = {}
    for name, w in (res.get("windows") or {}).items():
        if "min_mm" not in w:
            continue
        drawn = float(w["min_mm"])
        if drawn < 1e-6 or (res.get("interference_mm3") or 0.0) > 1e-6:       # None: they touch, perhaps where a part is seated
            windows[name] = {"note": "the parts touch or overlap as drawn, so there is no gap to take from"}
            continue
        windows[name] = {"drawn_mm": drawn, **{k: drawn + change[f"{c}_mm"] for k, c in
                                                (("mean_mm", "change"), ("least_mm", "least"), ("greatest_mm", "greatest"))}}
    return {**change, "windows": windows}


def printed_words(printed: Mapping[str, Any]) -> List[str]:
    """``as_printed`` as lines of text."""
    def way(kind: str) -> str:
        off = round(printed[f"{kind}_mm"], 2)
        return (f"no {kind} measured, taken as drawn" if kind in printed["missing"] else
                f"{kind}s as drawn" if off == 0 else f"{kind}s {abs(off):.2f} mm {'large' if off > 0 else 'small'}")
    from maceff_agentcad.records import told_left_out, whose

    lines = [f"as printed ({whose(printed)}: "
             f"{way('hole')}, {way('outside')}; {printed['sizes']} size(s) measured):"]
    lines += told_left_out(printed)
    if printed["disagree"]:
        lines.append(f"  the {'s and the '.join(printed['disagree'])}s measured disagree: go by the sizes near this one "
                     "(maceff_agentcad records measured)")
    if not printed["windows"]:
        lines.append("  no window was measured: name one with --mate or --window")
    for name, w in printed["windows"].items():
        if "note" in w:
            lines.append(f"  window {name}: {w['note']}")
            continue
        left = round(w["mean_mm"], 3) + 0.0                       # no "-0.000"
        spread = "" if w["greatest_mm"] - w["least_mm"] < 0.0005 else f", from {round(w['least_mm'], 3) + 0.0:.3f} to {round(w['greatest_mm'], 3) + 0.0:.3f}"
        lines.append(f"  window {name}: about {left:.3f} mm left of {w['drawn_mm']:.3f} on each side{spread}"
                     + (": they would bind" if left <= 0 else ": the tightest would bind" if w["least_mm"] <= 0 else ""))
    return lines


def _moved(part, vec):
    if _is_mesh(part):
        return part.transformed([[1, 0, 0, vec[0]], [0, 1, 0, vec[1]], [0, 0, 1, vec[2]], [0, 0, 0, 1]])
    b3d = _b3d()
    return b3d.Pos(*vec) * part


def insertion_sweep(a, b, axis: str = "z", travel: float = 10.0, steps: int = 10) -> List[Dict[str, Any]]:
    """Interference of ``b`` at each step as it slides ``travel`` along ``axis`` into place (from out to in).
    With a mesh on either side, or where the exact cut fails, a row is an estimate (``estimated`` true, with its ``spacing_mm``)."""
    unit = {"x": (1, 0, 0), "y": (0, 1, 0), "z": (0, 0, 1)}[axis.lower()]
    estimated = _is_mesh(a) or _is_mesh(b)
    rows: List[Dict[str, Any]] = []
    for i in range(steps, -1, -1):
        s = travel * i / steps
        moved = _moved(b, [unit[0] * s, unit[1] * s, unit[2] * s])
        over = None if estimated else _shared(a, moved)[0]
        if over is None:
            e = (estimate_interference(a, moved, SWEEP_LATTICE_POINTS, SWEEP_REFINE_POINTS) if estimated
                 else _estimate_shapes(a, moved, SWEEP_LATTICE_POINTS))
            row = {"offset_mm": s, "interference_mm3": e["mm3"], "estimated": True, "spacing_mm": e["spacing_mm"],
                   "uncertainty_mm3": e["uncertainty_mm3"]}
            finest = e.get("refined_spacing_mm") or e.get("spacing_mm")
            # as at a single pose: no point inside both, but the surfaces closer than the lattice can see, is not zero
            if e["mm3"] <= 0 and finest and clearance(a, moved) < finest:
                row.update(interference_mm3=None, unresolved=True, estimate_mm3=e["mm3"])
            rows.append(row)
        else:
            rows.append({"offset_mm": s, "interference_mm3": over})
    return rows


def sweep_words(rows: Sequence[Mapping[str, Any]]) -> str:
    """What an insertion sweep comes to, in a sentence: free, binding on the way, or overlapping in place."""
    if len(rows) < 2 or any(r["interference_mm3"] is None or not math.isfinite(r["interference_mm3"]) for r in rows):
        return ""
    held = [r for r in rows if r["interference_mm3"] > 0]
    if not held:
        return (f"free at all {len(rows)} positions tried, {abs(rows[0]['offset_mm'] - rows[1]['offset_mm']):.3g} mm apart "
                f"(what binds only between two of them is not seen)")
    where = f"{held[0]['offset_mm']:.3g} mm out" if len(held) == 1 else \
        f"{held[0]['offset_mm']:.3g} to {held[-1]['offset_mm']:.3g} mm out"
    worst = max(r["interference_mm3"] for r in held)
    seated = rows[-1]["interference_mm3"] > 0
    return f"overlaps at {where}, {worst:.4g} mm^3 at most, " + \
        ("and in place" if seated else "though it is free in place: a snap has to give that much, anything else won't go in")


def _assembly_frame(source: Path, defines):
    """A build123d program whose build() takes print_orient gets it False unless the caller set it:
    parts are compared in the assembly frame, not oriented for a print bed."""
    import inspect
    defines = dict(defines or {})
    if Path(source).suffix.lower() == ".py" and "print_orient" not in defines:
        try:
            from maceff_agentcad.engines.build123d_worker import _execute
            build = _execute(str(Path(source).resolve())).get("build")
            if callable(build) and "print_orient" in inspect.signature(build).parameters:
                defines["print_orient"] = "false"
        except Exception as e:  # a source that will not import fails later, with its own message
            print(f"maceff_agentcad fit: could not inspect {source} for print_orient ({e})", file=sys.stderr)
    return defines


def fit(a_source: Path, b_source: Path, *, a_defines=None, b_defines=None,
        offset=(0, 0, 0), spin_deg=0.0, spin_axis="z", transform: Optional[Sequence[Sequence[float]]] = None,
        windows: Optional[Dict[str, Sequence[float]]] = None,
        sweep_axis: Optional[str] = None, sweep_travel: float = 10.0, sweep_steps: int = 10,
        sample_step: Optional[float] = None, contact_mm: Optional[float] = 0.05,
        out_dir: Optional[Path] = None, frame: Optional[Sequence[Sequence[float]]] = None,
        screw: Optional[str] = None, screw_count: Optional[int] = None, hole_mm: float = 0.0,
        mate_screws: Optional[Mapping[str, Tuple[str, int]]] = None) -> Dict[str, Any]:
    for source in (a_source, b_source):
        if not Path(source).is_file():
            raise FileNotFoundError(f"{source} is not a file: a part is a build123d program, a STEP file or an STL")
    a_defines, b_defines = _assembly_frame(a_source, a_defines), _assembly_frame(b_source, b_defines)
    a = load_part(Path(a_source), a_defines)
    b_shape = load_part(Path(b_source), b_defines)
    b = pose_matrix(b_shape, transform) if transform is not None else pose(b_shape, offset, spin_deg, spin_axis)
    result: Dict[str, Any] = {
        "a": str(a_source), "b": str(b_source),
        "a_defines": dict(a_defines or {}), "b_defines": dict(b_defines or {}),
        "pose": ({"transform": [list(map(float, r)) for r in transform]} if transform is not None
                 else {"offset": list(offset), "spin_deg": spin_deg, "spin_axis": spin_axis}),
    }
    meshes = {side: part.summary() for side, part in (("a", a), ("b", b)) if _is_mesh(part)}
    if screw is not None:
        from maceff_agentcad.screws import judge, screws
        if meshes:
            raise ValueError(f"--screw {screw}{f' --screws {screw_count}' if screw_count is not None else ''}: {_no_holes(meshes)}; give its STEP file or program")
        result["screws"] = screws(a, b, screw, hole_mm)
        if screw_count is not None:
            judge(result["screws"], screw_count)
    if mate_screws:
        result["mate_screws"] = {name: _declared_screws(a, b, size, many, hole_mm, meshes) for name, (size, many) in mate_screws.items()}
    from maceff_agentcad.probe import loose_faces
    loose = {side: n for side, part in (("a", a), ("b", b_shape)) if not _is_mesh(part) and (n := loose_faces(part))}
    if loose:
        result["loose_faces"] = loose           # in no solid, so in no volume below
    if meshes:
        result["mesh_sides"] = meshes
    over, common = (None, None) if meshes else _shared(a, b)
    if over is None:
        est = estimate_interference(a, b) if meshes else _estimate_shapes(a, b)
        if not meshes:
            result["interference_cut_failed"] = True
        result.update(interference_mm3=est["mm3"], interference_estimated=True, interference_method=est["method"],
                      interference_spacing_mm=est["spacing_mm"], interference_uncertainty_mm3=est["uncertainty_mm3"])
        if est.get("note"):
            result["interference_note"] = est["note"]
        c = clearance(a, b, sample_step)
        result["clearance_mm"] = 0.0 if est["mm3"] > 0 else c
        if meshes:                                   # between two shapes the clearance is exact
            result["clearance_spacing_mm"] = sample_step or _diagonal(a) / 100.0
        finest = est.get("refined_spacing_mm") or est.get("spacing_mm")
        if est["mm3"] <= 0 and finest and c < finest:
            # no lattice point fell inside both, yet the surfaces come closer than the lattice can see: an overlap
            # thinner than its spacing would read the same, so the interference is unresolved, not zero
            result.update(interference_mm3=None, interference_unresolved=True, interference_estimate_mm3=est["mm3"],
                          interference_note=f"no overlap resolved, but the surfaces come within {c:.3g} mm, closer "
                                            f"than the finest lattice spacing {finest:.3g} mm: an overlap thinner than "
                                            f"that cannot be told from a gap")
    else:
        # the kernel measures between surfaces: a body deep inside the other's material is far from its surface
        result.update(interference_mm3=over, interference_estimated=False,
                      clearance_mm=0.0 if over > 0 else clearance(a, b))
        if over > 0:
            from maceff_agentcad.overlaps import overlaps, swallowed
            try:
                result["overlaps"] = overlaps(a, b, common)
                result["all_inside"] = swallowed(a, b, over)
            except ImportError as e:
                result["overlaps_error"] = f"scipy unavailable: {e}"
    if windows:
        try:
            result["windows"] = window_clearances(a, b, windows, step=sample_step)
        except ImportError as e:
            result["windows_error"] = f"scipy unavailable: {e}"
    if contact_mm is not None:
        try:
            result["contact_mm"] = float(contact_mm)
            result["contacts"] = contacts(a, b, threshold=contact_mm, step=sample_step)
        except ImportError as e:
            result["contacts_error"] = f"scipy unavailable: {e}"
    if sweep_axis:
        result["insertion"] = insertion_sweep(a, b, sweep_axis, sweep_travel, steps=sweep_steps)
    if out_dir is not None:
        result["renders"] = _render_pair(a, b, Path(out_dir), frame)
        result["renders"].update(render_cut(a, b, Path(out_dir), frame))
    return result


PENETRATION_RGB = (224, 0, 0)       # the colour that marks overlapping material in every cut view
_A_RGB, _B_RGB = (190, 198, 210), (74, 123, 208)       # part A grey, part B blue, in every view


def _no_holes(meshes) -> str:
    which = [side.upper() for side in meshes]
    return (f"part {which[0]} is a mesh, which has" if len(which) == 1 else f"parts {' and '.join(which)} are meshes, which have") + " no holes that can be measured exactly"


def _declared_screws(a, b, size: str, many: int, hole_mm: float, meshes) -> Dict[str, Any]:
    """What the screws a mate declares do in the pair, judged; ``unmeasured`` with the reason where the holes can't be read."""
    from maceff_agentcad import hardware
    from maceff_agentcad.screws import judge, screws
    try:
        if meshes:
            raise ValueError(_no_holes(meshes))
        return judge(screws(a, b, size, hole_mm), many)
    except ValueError as e:
        long = hardware.length(size)
        return {"size": hardware.find(size), **({"length_mm": long} if long else {}), "wanted": many, "verdict": "unmeasured", "note": str(e)}


def screw_verdicts(res: Mapping[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Every count of screws a fit was judged by, under the mate that declares it, or ``--screw``."""
    asked = {"--screw": res["screws"]} if "verdict" in (res.get("screws") or {}) else {}
    return {**asked, **(res.get("mate_screws") or {})}


def cut_frame(b, frame: Optional[Sequence[Sequence[float]]] = None):
    """(origin, x, axis) unit vectors for the cut views: the mate's own frame when one is known
    (A's axis point and direction, and its key line), else B's bounding-box centre with z as the
    axis and x across it."""
    import numpy as np
    if frame is not None:
        o, x, z = (np.array(v, dtype=float) for v in frame)
    else:
        c = b.bounding_box().center()
        o, x, z = np.array([c.X, c.Y, c.Z]), np.array([1.0, 0, 0]), np.array([0, 0, 1.0])
    z = z / np.linalg.norm(z)
    x = x - np.dot(x, z) * z
    if np.linalg.norm(x) < 1e-9:
        x = np.cross([0.0, 1.0, 0.0] if abs(z[0]) > 0.9 else [1.0, 0.0, 0.0], z)
    x = x / np.linalg.norm(x)
    return o, x, z


def _outlines(triangles: Sequence[Sequence[int]]) -> List[List[int]]:
    """The closed outlines of a triangulated face, as vertex numbers: around it, and the other way around each hole. An
    edge inside the face belongs to two triangles, once in each direction."""
    edges = {(t[i], t[(i + 1) % 3]) for t in triangles for i in range(3)}
    onward: Dict[int, List[int]] = {}
    for p, q in edges:
        if (q, p) not in edges:
            onward.setdefault(p, []).append(q)
    loops = []
    while onward:
        start = at = next(iter(onward))
        loop = []
        while at in onward:
            loop.append(at)
            ahead = onward[at]
            step = ahead.pop()
            if not ahead:
                del onward[at]
            at = step
            if at == start:
                break
        loops.append(loop)
    return loops


def _section_paths(shape, b3d, origin, normal, across, along, tol):
    """The faces where a plane cuts ``shape``, each as a path of its outlines in the plane's own two directions, measured
    from ``origin`` (none when it misses). Outlines, not triangles: those show their seams, or hide a thin gap under the
    line that closes them."""
    import numpy as np
    from matplotlib.path import Path as Outline
    plane = b3d.Plane(origin=tuple(origin), x_dir=tuple(across), z_dir=tuple(normal))
    try:
        cut = b3d.section(shape, section_by=plane)
        faces = list(cut.faces()) if cut is not None else []
    except Exception:
        faces = []
    paths = []
    for f in faces:
        verts, idx = f.tessellate(tolerance=tol, angular_tolerance=0.2)
        V = np.array([[v.X, v.Y, v.Z] for v in verts], dtype=float) - origin
        uv = np.stack([V @ across, V @ along], axis=1)
        rings = [Outline(np.r_[uv[loop], uv[loop[:1]]], closed=True) for loop in _outlines(idx)]
        if rings:
            paths.append(Outline.make_compound_path(*rings))
    return paths


def render_cut(a, b, out_dir: Path, frame: Optional[Sequence[Sequence[float]]] = None) -> Dict[str, str]:
    """A cutaway of the pair through the mate's axis and two section overlays in the planes that
    contain the axis; overlapping material is filled in PENETRATION_RGB in all three."""
    if _is_mesh(a) or _is_mesh(b):
        print("maceff_agentcad fit: cut views skipped (they cut exact shapes; a mesh side has only the assembled and exploded views)",
              file=sys.stderr)
        return {}
    try:
        import numpy as np
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.collections import PathCollection
    except ImportError as e:
        print(f"maceff_agentcad fit: cut views skipped ({e})", file=sys.stderr)
        return {}
    b3d = _b3d()
    out_dir.mkdir(parents=True, exist_ok=True)
    o, x, z = cut_frame(b, frame)
    y = np.cross(z, x)
    (alo, ahi), (blo, bhi) = _extent(a), _extent(b)
    diag = float(np.linalg.norm(np.maximum(ahi, bhi) - np.minimum(alo, blo)))
    tol = max(diag / 1500.0, 1e-4)
    try:
        common = a & b
        from maceff_agentcad.extent import volume_of
        overlap = common if common is not None and volume_of(common) > 1e-9 else None
    except Exception:
        overlap = None
    renders: Dict[str, str] = {}
    hex_of = lambda rgb: "#%02x%02x%02x" % rgb
    for name, normal, across in (("section_1", y, x), ("section_2", x, y)):
        # without a mate the planes are the model's own, and so are the numbers on the axes: where part A was built
        zero = o if frame is not None else normal * (o @ normal)
        fig, ax = plt.subplots(figsize=(6, 6))
        for shape, rgb, alpha in ((a, _A_RGB, 1.0), (b, _B_RGB, 0.75), (overlap, PENETRATION_RGB, 1.0)):
            if shape is None:
                continue
            paths = _section_paths(shape, b3d, zero, normal, across, z, tol)
            if paths:
                ax.add_collection(PathCollection(paths, facecolors=hex_of(rgb), alpha=alpha, linewidths=0.8,
                                                 # a line around the overlap alone: one of a hundredth is seen too
                                                 edgecolors=hex_of(rgb) if shape is overlap else "none"))
        ax.autoscale(); ax.set_aspect("equal")
        said = f"{name}: part A grey, part B blue, overlap red"
        if frame is None:
            ax.set_xlabel("xy"[name == "section_2"] + " (mm)"); ax.set_ylabel("z (mm)")
            said += f"\nat {'yx'[name == 'section_2']} = {round(float(o @ normal), 6) + 0:.4g} mm"
        else:
            ax.set_xlabel("across the axis (mm)"); ax.set_ylabel("along the axis (mm)")
            said += "\nmeasured from the mate's axis point"
        ax.set_title(said)
        path = out_dir / f"fit_{name}.png"
        with whole.writing(path) as part:
            fig.savefig(part, dpi=110, bbox_inches="tight")
        plt.close(fig)
        renders[name] = str(path)
    try:
        import pyvista as pv
    except ImportError as e:
        print(f"maceff_agentcad fit: cutaway skipped (pyvista unavailable: {e})", file=sys.stderr)
        return renders
    pv.OFF_SCREEN = True
    size = 4.0 * diag
    keep = b3d.Location(b3d.Plane(origin=tuple(o), x_dir=tuple(x), z_dir=tuple(y))) * b3d.Pos(0, 0, -size / 2) \
        * b3d.Box(size, size, size)      # the half-space behind the cut plane: what stays

    def mesh_of(shape):
        verts, idx = shape.tessellate(tolerance=tol, angular_tolerance=0.1)
        V = np.array([[v.X, v.Y, v.Z] for v in verts]); F = np.array(idx)
        return pv.PolyData(V, np.hstack([np.full((len(F), 1), 3), F]).ravel()) if len(F) else None

    plotter = pv.Plotter(off_screen=True, window_size=[900, 900])
    plotter.set_background("white")
    for shape, rgb, opacity in ((a, _A_RGB, 1.0), (b, _B_RGB, 0.9), (overlap, PENETRATION_RGB, 1.0)):
        if shape is None:
            continue
        try:
            half = shape & keep
            mesh = mesh_of(half) if half is not None else None
        except Exception:
            mesh = None
        if mesh is not None:
            if rgb == PENETRATION_RGB:
                # its cut face is coplanar with both parts' cut faces: nudge it toward the camera so
                # the depth test shows it instead of hiding it behind them
                mesh = mesh.translate(tuple(y * diag * 0.003), inplace=False)
            plotter.add_mesh(mesh, color=hex_of(rgb), opacity=opacity, smooth_shading=False,
                             lighting=rgb != PENETRATION_RGB)      # the mark is flat colour, never shaded
    middle = (np.maximum(ahi, bhi) + np.minimum(alo, blo)) / 2       # the pair's, not the mate's: that may be at an edge of it
    middle = middle - ((middle - o) @ y) * y
    plotter.camera_position = [tuple(middle + y * diag * 1.6 + z * diag * 0.35 + x * diag * 0.35), tuple(middle), tuple(z)]
    plotter.reset_camera()                       # the same way of looking, as far off as it takes to see all of it
    path = out_dir / "fit_cutaway.png"
    with whole.writing(path) as part:
        plotter.screenshot(str(part))
    plotter.close()
    renders["cutaway"] = str(path)
    return renders


def _render_pair(a, b, out_dir: Path, frame: Optional[Sequence[Sequence[float]]] = None) -> Dict[str, str]:
    """Assembled and exploded views of the pair through PyVista (best effort). The exploded one draws B away from A along
    the mate's axis (z without a mate), to the side it is on, and both are seen from that side."""
    try:
        import numpy as np
        import pyvista as pv
    except ImportError as e:
        print(f"maceff_agentcad fit: renders skipped (pyvista unavailable: {e})", file=sys.stderr)
        return {}
    out_dir.mkdir(parents=True, exist_ok=True)
    pv.OFF_SCREEN = True

    def mesh_of(shape):
        if _is_mesh(shape):
            V = shape.tri.reshape(-1, 3); F = np.arange(len(V)).reshape(-1, 3)
            return pv.PolyData(V, np.hstack([np.full((len(F), 1), 3), F]).ravel())
        bb = shape.bounding_box()
        tol = max(math.sqrt(bb.size.X ** 2 + bb.size.Y ** 2 + bb.size.Z ** 2) / 1000.0, 1e-4)
        verts, tris = shape.tessellate(tolerance=tol, angular_tolerance=0.1)
        V = np.array([[v.X, v.Y, v.Z] for v in verts]); F = np.array(tris)
        return pv.PolyData(V, np.hstack([np.full((len(F), 1), 3), F]).ravel())

    renders = {}
    (alo, ahi), (blo, bhi) = _extent(a), _extent(b)
    explode = float((np.maximum(ahi, bhi) - np.minimum(alo, blo)).max()) * 0.6
    axis = np.array(frame[2], dtype=float) if frame is not None else np.array([0, 0, 1.0])
    axis = axis / np.linalg.norm(axis)
    away = axis * explode * (-1 if (blo + bhi - alo - ahi) @ axis < -1e-6 else 1)
    # Seen from the corner on the side B leaves to, so that A doesn't hide it, and not along its way, where it would seem
    # to stay.
    corner = np.where(away < -1e-6, -1.0, 1.0)
    if abs(corner @ away) > 0.9 * np.linalg.norm(away) * 3 ** 0.5:
        corner[int(np.argmin(np.abs(away)))] *= -1
    a_colour, b_colour = ("#%02x%02x%02x" % rgb for rgb in (_A_RGB, _B_RGB))
    for name, shift in (("assembled", away * 0), ("exploded", away)):
        plotter = pv.Plotter(off_screen=True, window_size=[900, 900])
        plotter.set_background("white")
        plotter.add_mesh(mesh_of(a), color=a_colour, smooth_shading=True, specular=0.15)
        plotter.add_mesh(mesh_of(_moved(b, [float(v) for v in shift])), color=b_colour, smooth_shading=True, specular=0.15)
        plotter.view_vector(tuple(corner), viewup=(0, 0, 1))
        plotter.reset_camera()
        path = out_dir / f"fit_{name}.png"
        with whole.writing(path) as part:
            plotter.screenshot(str(part))
        plotter.close()
        renders[name] = str(path)
    return renders


def _digest_of(measured: Path, users: Path) -> str:
    """The SHA-256 the user's file has while it still says what was measured: a session's copy has no mark at its
    start and one kind of line end, so the same text can be other bytes there. Else the measured file's own."""
    import hashlib
    from maceff_agentcad.textfile import read_utf8
    kept, theirs = Path(measured).read_bytes(), Path(users).read_bytes()
    if kept != theirs:
        try:
            if read_utf8(measured) == read_utf8(users):
                kept = theirs
        except ValueError:
            pass
    return hashlib.sha256(kept).hexdigest()


def parameter_snapshot(source: Path, defines=None, origins: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """What a fit was measured against: the source file's SHA-256, that of each module it imports from its own
    folder and, for a program with ``build()``, every parameter's value (its defaults with the defines applied).
    A later fit record, or a duty that asks whether a mate changed since its last fit, compares these.

    ``origins`` maps a session's copies to the files they were read from. The snapshot names those, when they
    are there: they are what someone edits next, and the copy never changes."""
    import inspect
    from maceff_agentcad import carried
    from maceff_agentcad.textfile import read_utf8
    source = Path(source)
    theirs = {os.path.realpath(copy): Path(file) for copy, file in (origins or {}).items()}

    def users(measured: Path) -> Path:
        file = theirs.get(os.path.realpath(measured), measured)
        return file if file.is_file() else measured

    snap: Dict[str, Any] = {"source": str(users(source))}
    try:
        snap["sha256"] = _digest_of(source, users(source))
    except OSError as e:
        snap["sha256_error"] = str(e)
    if source.suffix.lower() == ".py" and source.is_file():
        try:
            modules = [Path(f) for f in carried.modules_of(read_utf8(source), source)[1].values()]
            if modules:
                snap["modules"] = [{"source": str(users(m)), "sha256": _digest_of(m, users(m))} for m in modules]
        except (OSError, ValueError) as e:
            snap["modules_error"] = said(e)
    if source.suffix.lower() == ".py":
        try:
            from maceff_agentcad.engines.build123d_worker import _execute
            from maceff_agentcad.params import coerce_defines
            build = _execute(str(source.resolve())).get("build")
            if callable(build):
                params = {k: p.default for k, p in inspect.signature(build).parameters.items()
                          if p.default is not inspect.Parameter.empty}
                params.update(coerce_defines(defines, build))
                snap["params"] = {k: v for k, v in params.items() if isinstance(v, (bool, int, float, str)) or v is None}
        except Exception as e:  # a snapshot that cannot read the program says so; the fit still stands
            snap["params_error"] = said(e)
    return snap


def overall_verdict(res: Dict[str, Any], allow_mm3: float = 0.0) -> str:
    """One word for a fit: ``fail`` (overlap beyond ``allow_mm3``, a window below nominal, or fewer screws that hold than declared),
    ``unmeasured`` (the overlap, a declared window or a declared screw could not be measured), ``pass`` (every
    declared nominal and count of screws met) or
    ``measured`` (numbers recorded, no nominal declared to judge them by)."""
    interference = res.get("interference_mm3")
    unknown = interference is None or interference != interference      # a failed boolean is NaN
    if not unknown and interference > allow_mm3:
        return "fail"
    verdicts = [v["verdict"] for v in (*(res.get("verdicts") or {}).values(), *screw_verdicts(res).values())]
    if "fail" in verdicts:
        return "fail"
    if unknown or "unmeasured" in verdicts:
        return "unmeasured"
    return "pass" if verdicts else "measured"


def fit_record(res: Dict[str, Any], mate: Optional[str] = None, allow_mm3: float = 0.0,
               origins: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """The record a fit leaves in each part's manifest: when, what was measured (both sources'
    parameter snapshots), the pose, the numbers, and the verdict. Its files are named in full;
    ``record_fit`` names them from the project they are written into. ``origins``: see ``parameter_snapshot``."""
    from datetime import datetime
    keep = ("a", "b", "a_defines", "b_defines", "pose", "interference_mm3", "clearance_mm",
            "windows", "verdicts", "contact_mm", "mesh_sides", "interference_estimated", "interference_spacing_mm",
            "interference_uncertainty_mm3", "clearance_spacing_mm", "interference_unresolved",
            "interference_estimate_mm3", "interference_note", "interference_cut_failed")
    record: Dict[str, Any] = {"recorded": datetime.now().astimezone().isoformat(timespec="seconds"),
                              "mate": mate or res.get("pose", {}).get("mate")}
    record.update({k: res[k] for k in keep if k in res})
    if "overlaps" in res:
        record["overlaps"] = res["overlaps"][:20]
        record["overlap_places"] = len(res["overlaps"])
    if "contacts" in res:
        record["contacts"] = res["contacts"][:20]
        record["contact_regions"] = len(res["contacts"])
    if screw_verdicts(res):
        record["screws"] = {name: {k: v[k] for k in ("size", "length_mm", "wanted", "taken", "verdict", "lines_up", "note") if k in v}
                            for name, v in screw_verdicts(res).items()}
    for side in ("a", "b"):
        record[side] = os.path.abspath(res[side])
        record[f"{side}_snapshot"] = parameter_snapshot(Path(record[side]), res.get(f"{side}_defines"), origins)
    record["verdict"] = overall_verdict(res, allow_mm3)
    return record


def _record_key(f: Dict[str, Any], project_dir: Path):
    """What makes two records the same fit: the mate, and each side's file and defines, whichever side was
    named first and from wherever the files were named."""
    sides = []
    for side in ("a", "b"):
        snap = f.get(f"{side}_snapshot")
        file = (snap.get("source") if isinstance(snap, dict) else None) or f.get(side) or ""
        sides.append((os.path.realpath(Path(project_dir) / file),
                      json.dumps(f.get(f"{side}_defines") or {}, sort_keys=True)))
    return f.get("mate"), sorted(sides)


def _of_a_session(f: Dict[str, Any]) -> bool:
    """Whether a fit measured a session's copies, as finalize does. A project has one latest iteration, so its
    next finalize replaces that fit even when the file or the defines are others by then."""
    return bool(f.get("mate")) and all(Path(str(f.get(side) or "")).parent.name == "_work" for side in ("a", "b"))


def _same_fit(f: Dict[str, Any], record: Dict[str, Any], project_dir: Path) -> bool:
    return (_record_key(f, project_dir) == _record_key(record, project_dir)
            or (f.get("mate") == record.get("mate") and _of_a_session(f) and _of_a_session(record)))


def _from_project(path: str, project_dir: Path) -> str:
    """``path`` as a record in this project names it: from the project's folder, so that it holds when the whole
    library is moved or read on another machine; in full when the two have no folder in common."""
    full, home = os.path.realpath(path), os.path.realpath(project_dir)
    try:
        shared = os.path.commonpath([full, home])
    except ValueError:                                  # two drives
        return full
    return full if shared == os.path.dirname(shared) else Path(os.path.relpath(full, home)).as_posix()


def _named_from(record: Dict[str, Any], project_dir: Path) -> Dict[str, Any]:
    """A copy of a record whose files are named from ``project_dir``."""
    out = dict(record)
    for side in ("a", "b"):
        out[side] = _from_project(record[side], project_dir)
        snap = dict(record[f"{side}_snapshot"])
        snap["source"] = _from_project(snap["source"], project_dir)
        if "modules" in snap:
            snap["modules"] = [dict(m, source=_from_project(m["source"], project_dir)) for m in snap["modules"]]
        out[f"{side}_snapshot"] = snap
    declared = {k: _from_project(v, project_dir) for k, v in (record.get("pose") or {}).items()
                if k in ("a_declared_in", "b_declared_in") and v}
    if declared:
        out["pose"] = dict(record["pose"], **declared)
    return out


def record_fit(project_dir: Path, record: Dict[str, Any]) -> Optional[Path]:
    """Write ``record`` into a project's print manifest fit table, its files named from the project's folder,
    replacing an earlier record of the same mate, parts and defines (after a finalize: of the same mate).
    None when the project has no manifest yet (finalize it)."""
    from maceff_agentcad.manifest import PrintManifest
    project_dir = Path(project_dir)
    manifests = sorted(project_dir.glob("exports/*.print.json"))
    own = project_dir / "exports" / f"{project_dir.name}.print.json"
    path = own if own in manifests else (manifests[0] if manifests else None)
    if path is None:
        return None
    m = PrintManifest.load(path)
    m.fit = [f for f in m.fit if not (isinstance(f, dict) and _same_fit(f, record, project_dir))]
    m.fit.append(_named_from(record, project_dir))
    m.save(path)
    return path


def forget_fits(project_dir: Path, declared: Set[str], folders: Sequence[Path]) -> Dict[str, int]:
    """Drop the fits an earlier finalize recorded for a mate nobody declares any more (renamed, or taken out), from the
    manifests of a project and its parts; how many held each. Nothing would ever measure such a fit again, and it
    would be owed for good. A fit somebody ran by hand stays, and so does one between files of another project."""
    from maceff_agentcad import mates
    from maceff_agentcad.manifest import PrintManifest
    gone: Dict[str, int] = {}
    root = Path(project_dir).resolve()
    known = set(declared)
    # an assembly above, or one between this project and a part, may declare the mate of the same two parts
    near = {place for folder in [root, *(Path(f).resolve() for f in folders)] for place in [folder, *list(folder.parents)[:4]]}
    for place in near:
        try:
            known |= set(mates.load_all(place))
        except mates.MateError:
            return {}                               # what it declares can't be told: nothing is dropped
    for folder in [project_dir, *folders]:
        for path in sorted(Path(folder).glob("exports/*.print.json")):
            try:
                m = PrintManifest.load(path)
            except (OSError, ValueError, KeyError, TypeError):
                continue
            old = [f for f in m.fit if isinstance(f, dict) and f.get("mate") not in known and _of_a_session(f)
                   and all((Path(folder) / str(f[side])).resolve().is_relative_to(root) for side in ("a", "b"))]
            if old:
                for name in {f["mate"] for f in old}:
                    gone[name] = gone.get(name, 0) + 1
                m.fit = [f for f in m.fit if f not in old]
                m.save(path)
    return gone


def project_of(source: Path, max_up: int = 4) -> Optional[Path]:
    """The project folder a source belongs to: the nearest folder at or above it with an maceff-agentcad.toml."""
    folder = Path(source).resolve()
    folder = folder if folder.is_dir() else folder.parent
    for _ in range(max_up + 1):
        if (folder / "maceff-agentcad.toml").is_file():
            return folder
        if folder.parent == folder:
            break
        folder = folder.parent
    return None


def _build_takes(source: Path, param: str) -> bool:
    """Whether a build123d program's build() has a parameter named ``param``."""
    import inspect
    if Path(source).suffix.lower() != ".py":
        return False
    try:
        from maceff_agentcad.engines.build123d_worker import _execute
        build = _execute(str(Path(source).resolve())).get("build")
        return callable(build) and param in inspect.signature(build).parameters
    except Exception:
        return False


def declared_fits(project_dir: Path, own: str, sources: Dict[str, Any], assembly: bool = False,
                  contact_mm: Optional[float] = 0.05, out_dir: Optional[Path] = None,
                  origins: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    """Fit every mate a project declares between two parts it can name, and record each fit in
    both parts' manifests and the project's (``session finalize`` runs this).

    ``sources`` maps a part name to (source, defines, project folder): the project itself under
    ``own`` and each part subproject under its folder name. A mate names its pair with
    ``parts = [a, b]``, or, in a project that is not an assembly, with ``counterpart`` (the
    project being the other part). A name that is not in ``sources`` is taken as a value of the
    project source's ``part`` parameter when its build() has one. The pose comes from both parts'
    own declarations of the mate when both declare datums; otherwise the parts are fitted as
    modelled (one assembly frame) and the pose notes say so."""
    from maceff_agentcad import mates as mates_mod
    results: List[Dict[str, Any]] = []
    own_src, own_defs, _ = sources[own]
    takes_part = _build_takes(own_src, "part")
    for name, m in mates_mod.load_all(project_dir).items():
        if m.parts and len(m.parts) == 2:
            pair = [str(x) for x in m.parts]
        elif m.counterpart and not assembly:
            pair = [own, str(m.counterpart)]
        else:
            results.append({"mate": name, "skipped": "an assembly's mate lists its parts = [a, b]" if m.counterpart
                            else "the mate names no parts"})
            continue
        sides, missing = [], None
        for part in pair:
            if part in sources and not (assembly and part == own):
                sides.append(sources[part])
            elif takes_part:
                sides.append((own_src, {**own_defs, "part": part}, project_dir))
            else:
                missing = part
                break
        if missing is not None:
            results.append({"mate": name, "skipped": f"part {missing} is neither a part subproject nor a value "
                                                     f"of the source's part parameter"})
            continue
        (a_src, a_defs, a_dir), (b_src, b_defs, b_dir) = sides
        transform, frame, pose_info, said_screws = None, None, {"mate": name}, [(project_dir, m.screw)]
        try:
            posed = mates_mod.pose_for(name, Path(a_src), Path(b_src))
            transform = posed["matrix"]
            side = posed["a"]
            frame = (side.axis.point, side.key_line.direction if side.key_line else (1.0, 0.0, 0.0),
                     side.axis.direction)
            pose_info.update(a_declared_in=str(posed["a_path"]), b_declared_in=str(posed["b_path"]),
                             notes=posed["notes"])
            said_screws += [(posed["a_path"], posed["a"].screw), (posed["b_path"], posed["b"].screw)]
        except mates_mod.MateError as e:
            pose_info["notes"] = [f"posed as modelled ({e})"]
        try:
            held = mates_mod.agreed_screw(name, said_screws)
        except mates_mod.MateError as e:
            results.append({"mate": name, "pair": pair, "skipped": str(e)})
            continue
        try:
            res = fit(Path(a_src), Path(b_src), a_defines=a_defs or None, b_defines=b_defs or None,
                      transform=transform, windows={name: m.window} if m.window else None, contact_mm=contact_mm,
                      out_dir=Path(out_dir) / name if out_dir is not None else None, frame=frame,
                      mate_screws={name: held} if held else None)
        except Exception as e:  # one mate that cannot be fitted never stops the others or the finalize
            results.append({"mate": name, "pair": pair, "skipped": f"fit failed: {said(e)}"})
            continue
        res["pose"].update(pose_info)
        if m.window and m.nominal_mm is not None and res.get("windows"):
            res["verdicts"] = judge_windows(res["windows"], {name: (m.nominal_mm, m.tol_mm)})
        record = fit_record(res, mate=name, origins=origins)
        folders = dict.fromkeys(Path(d).resolve() for d in (a_dir, b_dir, project_dir))
        written = [str(w) for w in (record_fit(d, record) for d in folders) if w]
        results.append({"mate": name, "pair": pair, "record": record, "written": written})
    return results


def load_mates(project_dir: Path) -> Dict[str, Any]:
    """The raw [mates] table of a project's maceff-agentcad.toml, job.toml or part.toml (or a file path):
    name -> {window: [x0,y0,z0,x1,y1,z1], nominal_mm, parts: [a, b] or counterpart, and any datums}.

    ``parts`` names both bodies of the mate (a job toml lists every pair of an assembly);
    ``counterpart`` alone is enough in a part.toml, where the owner is the part itself.
    ``maceff_agentcad.mates`` holds the one definition; this keeps the raw form for callers that need it."""
    from maceff_agentcad.mates import read_table
    return read_table(project_dir)


def write_json(data: Dict[str, Any], path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return whole.write_text(path, json.dumps(data, indent=1, default=float))
