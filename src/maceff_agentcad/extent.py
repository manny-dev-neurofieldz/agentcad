"""How far a build123d part reaches.

The kernel's own bounding box is exact on planes, cylinders and the other analytic faces, but not always on a
free-form face that was cut: it can then hold a piece that was cut away (a spring ground flat, 36.0 mm long, was
told as 38.4), or miss some of what is left (17.87 mm for 18.0). So where a part has such faces its box is set
beside its mesh, whose points all lie on the part, and each side the two don't agree on is the mesh's.
"""

import math
from typing import List, Tuple

#: Faces whose box the kernel gets right however they are cut, by build123d's name for the surface.
ANALYTIC = ("PLANE", "CYLINDER", "CONE", "SPHERE", "TORUS")
#: The chord error of the mesh the box is set beside, and the most by which it can fall short of a box that is
#: right, both as parts of the box's diagonal.
CHORD, SLACK = 2e-4, 1.5e-3
#: How far (radians) the mesh turns from one edge to the next: a quick look, and a closer one where that leaves
#: a doubt. A round of the part's own size falls short by 0.0014 of the diagonal in the closer one.
TURNS = (0.3, 0.15)


def _beside(shape, low: List[float], high: List[float]) -> Tuple[List[float], List[float]]:
    """The box with each side that its mesh doesn't bear out put where the mesh ends."""
    from build123d import Compound
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
    diag = math.dist(low, high)
    lo, hi = low, high
    for turn in TURNS:
        # a copy without its mesh: a mesh left on the part itself would be taken for the export's
        apart = Compound(BRepBuilderAPI_Copy(shape.wrapped, True, False).Shape())
        points, _ = apart.tessellate(CHORD * diag, turn)
        if not points:
            return low, high
        lo, hi = list(low), list(high)
        for i, axis in enumerate("XYZ"):
            along = [getattr(p, axis) for p in points]
            # past the kernel's box by anything is out of it; short of it by the mesh's own error is not
            if not -1e-6 * diag <= min(along) - low[i] <= SLACK * diag:
                lo[i] = min(along)
            if not -1e-6 * diag <= high[i] - max(along) <= SLACK * diag:
                hi[i] = max(along)
        if (lo, hi) == (low, high):
            break
    return lo, hi


def part_box(shape) -> Tuple[List[float], List[float], bool]:
    """(lowest corner, size, whether a side was taken from the mesh)."""
    bb = shape.bounding_box()
    low, high = [float(v) for v in (bb.min.X, bb.min.Y, bb.min.Z)], [float(v) for v in (bb.max.X, bb.max.Y, bb.max.Z)]
    lo, hi = low, high
    if any(str(f.geom_type).split(".")[-1].upper() not in ANALYTIC for f in shape.faces()):
        lo, hi = _beside(shape, low, high)
    return lo, [b - a for a, b in zip(lo, hi)], (lo, hi) != (low, high)
