"""Where two posed parts overlap, and how deep.

``fit`` says how much material two parts share. To act on it one needs the places: a lid that is too
long at one end and a peg that is too thick all round can overlap by the same volume. The common
material of two exact shapes falls into separate bodies, and each is one place, with its volume, its
box and its depth.

The depth is how far the faces of one part have to give way there for the overlap to be gone: the
largest distance from a point of the common material to the surface of that part. It is asked of both
parts, and the smaller answer is given, with the point it was measured at. So a peg 0.05 mm too large
in radius is 0.05 mm deep. A part whose own middle lies in the common material cannot give way and
still be there, so its answer counts only when the same is true of the other: a lid 1.2 mm into a wall
2 mm thick is 1.2 mm deep, not the 1 mm to the middle of the wall, and a peg driven through solid
material is as deep as its own radius, to its middle.
"""

import math
from typing import Any, Dict, List, Mapping, Sequence

from maceff_agentcad.extent import volume_of

DEPTHS = 6           # places whose depth is measured, the largest first; the rest have volume and box
_LOOKS = 1500        # points of the common body asked for their distance
_COLUMNS = 900       # lines through it, for the points between its surfaces
_ROUNDS = 24         # steps from the deepest point found towards a deeper one


def _corners(shape):
    bb = shape.bounding_box()
    return [bb.min.X, bb.min.Y, bb.min.Z], [bb.max.X, bb.max.Y, bb.max.Z]


def _points_of(body, tol: float):
    """Points on the surface of a body and between its surfaces."""
    import numpy as np
    from maceff_agentcad import fit
    verts, tris = body.tessellate(tolerance=tol, angular_tolerance=0.1)
    V = np.array([[v.X, v.Y, v.Z] for v in verts], dtype=float).reshape(-1, 3)
    T = np.array(tris, dtype=int).reshape(-1, 3)
    if len(T) == 0:
        return V
    on = fit._tri_lattice(V, T, max(float(np.linalg.norm(V.max(axis=0) - V.min(axis=0))) / 40.0, 1e-6))[0]
    lo, hi = V.min(axis=0), V.max(axis=0)
    n, h = fit._column_grid(lo, hi, _COLUMNS)
    origin = (lo[0] + h[0] * (0.5 + fit._JITTER[0]), lo[1] + h[1] * (0.5 + fit._JITTER[1]))
    col, z0, z1, _ = fit._intervals(*fit._crossings(V[T], 1.0, origin, n, h), int(n[0] * n[1]))
    x, y = origin[0] + (col // int(n[1])) * h[0], origin[1] + (col % int(n[1])) * h[1]
    within = [np.stack([x, y, z0 + f * (z1 - z0)], axis=1) for f in (0.25, 0.5, 0.75)]
    points = np.concatenate([on, *within])
    return points[np.unique(np.linspace(0, len(points) - 1, _LOOKS).astype(int))] if len(points) > _LOOKS else points


class _Surface:
    """The surface of a part, asked for distances again and again: roughly from its tessellation, or exactly."""

    def __init__(self, part):
        import numpy as np
        from scipy.spatial import cKDTree
        from maceff_agentcad import fit
        self.size = fit._diagonal(part)
        self.lattice = fit._lattice(part, self.size / 2000.0, self.size / 100.0)
        self.tree = cKDTree(self.lattice[0])
        self.faces = list(part.faces())
        boxes = np.array([_corners(f) for f in self.faces])
        self.lo, self.hi = boxes[:, 0], boxes[:, 1]

    def rough(self, points):
        from maceff_agentcad import fit
        return fit._surface_distances(points, self.lattice, self.tree)

    def exact(self, at, reach: float):
        """The exact distance of a point to the faces that come within ``reach`` of ``at``. To the faces: a point
        inside a solid is at no distance from the solid itself."""
        import numpy as np
        from maceff_agentcad import fit
        b3d = fit._b3d()
        off = np.linalg.norm(np.maximum(np.maximum(self.lo - at, at - self.hi), 0.0), axis=1)
        faces = b3d.Compound([self.faces[i] for i in np.flatnonzero(off <= reach)] or self.faces)
        return lambda p: float(faces.distance_to(b3d.Vertex(*(float(v) for v in p))))


def _deepest(body, points, surface):
    """The largest distance from a point of ``body`` to the ``surface`` of a part, where, and whether that is
    the middle of the part: no way from there leads farther from its surface."""
    import numpy as np
    from maceff_agentcad import fit
    d = surface.rough(points)
    at, rough = points[int(d.argmax())], float(d.max())
    b3d = fit._b3d()

    def onto(p):
        """The point, or the nearest of the body when it lies off it: a step along a round surface leaves it."""
        if body.is_inside(tuple(p), 1e-6):
            return np.array(p)
        return np.array(list(body.distance_to_with_closest_points(b3d.Vertex(*(float(v) for v in p)))[1]), dtype=float)
    at = onto(at)
    stride = fit._diagonal(body) / 40.0
    exact = surface.exact(at, 1.5 * rough + 4.0 * stride + surface.size / 500.0)
    depth = exact(at)
    turns = np.array([(i, j, k) for i in (-1, 0, 1) for j in (-1, 0, 1) for k in (-1, 0, 1) if i or j or k], dtype=float)
    turns /= np.linalg.norm(turns, axis=1)[:, None]
    for _ in range(_ROUNDS):                          # the deepest point may lie between those tried
        ways = at + stride * turns
        if stride > surface.size / 500.0:             # a long step: the tessellation can say which ways are worth asking
            ways = ways[np.argsort(-surface.rough(ways))[:4]]
        ways = sorted(((exact(p), tuple(p)) for p in ways), reverse=True)[:3]
        tried = [(exact(q), tuple(q)) for q in (onto(p) for d, p in ways if d > depth + 1e-5)]
        if tried and max(tried)[0] > depth + 1e-5:
            depth, at = max(tried)[0], np.array(max(tried)[1])
        else:
            stride /= 2.0
        if stride < max(5e-3 * depth, 1e-5):
            break
    step = 0.1 * depth
    ring = at + step * turns
    farther = float(surface.rough(ring).max()) if step > surface.size / 500.0 else max(exact(p) for p in ring)
    middle = farther < depth + 0.3 * step
    return depth, [float(v) for v in at], middle


def overlaps(a, b, common) -> List[Dict[str, Any]]:
    """The places where two exact shapes overlap, largest first, from their ``common`` material: ``mm3``, ``min``
    and ``max`` of the box and, for the first :data:`DEPTHS`, ``depth_mm``, the point ``deepest``, the ``part`` whose faces have to give way
    by that much, and ``to_middle`` when that is the middle of it."""
    from maceff_agentcad import fit
    bodies = [(s, *_corners(s)) for s in (common.solids() if common is not None else [])]
    out: List[Dict[str, Any]] = []
    surfaces = [(name, _Surface(part)) for name, part in (("b", b), ("a", a))] if bodies else []
    # equal places in the order of where they are, whatever order the kernel gives them in
    for body, lo, hi in sorted(bodies, key=lambda b: (-round(b[0].volume, 3), [round(v, 3) for v in b[1]])):
        out.append({"mm3": float(body.volume), "min": lo, "max": hi})
        if len(out) > DEPTHS:
            continue
        try:
            points = _points_of(body, max(fit._diagonal(body) / 2000.0, 1e-5))
        except (AttributeError, RuntimeError):        # a body the kernel cannot mesh keeps its volume and its box
            continue
        if len(points) == 0:
            continue
        found = [(*_deepest(body, points, surface), name) for name, surface in surfaces]
        depth, at, middle, name = min(found, key=lambda f: (f[2], round(f[0], 3)))
        out[-1].update(depth_mm=depth, deepest=at, part=name, to_middle=middle)
    return out


def swallowed(a, b, total_mm3: float) -> str:
    """``a`` or ``b`` when all of that part lies inside the other, else an empty string."""
    for name, part in (("b", b), ("a", a)):
        if math.isclose(total_mm3, volume_of(part), rel_tol=1e-6):
            return name
    return ""


def _at(p: Sequence[float]) -> str:
    return "(" + ", ".join(f"{v + 0.0:.2f}" if abs(v) >= 0.005 else "0.00" for v in p) + ")"


def overlap_words(rows: Sequence[Mapping[str, Any]], inside: str = "") -> List[str]:
    """The lines ``fit`` prints: how many places, then each with its volume, depth and box."""
    if not rows:
        return []
    lines = [f"overlap in {len(rows)} place{'s' * (len(rows) > 1)}"
             + (f"; all of part {inside.upper()} is inside part {'A' if inside == 'b' else 'B'}" if inside else "") + ":"]
    for r in rows[:DEPTHS]:
        deep = ""
        if "depth_mm" in r:
            deep = (f", {round(r['depth_mm'], 3) if r['depth_mm'] >= 0.01 else r['depth_mm']:.3g} mm deep"
                    + (f" (to the middle of part {r['part'].upper()})" if r["to_middle"] else "") + f" at {_at(r['deepest'])}")
        lines.append(f"  {r['mm3']:.4g} mm^3{deep}, box {_at(r['min'])} to {_at(r['max'])}")
    if len(rows) > DEPTHS:
        lines.append(f"  and {len(rows) - DEPTHS} smaller, {sum(r['mm3'] for r in rows[DEPTHS:]):.4g} mm^3 together")
    return lines
