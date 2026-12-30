"""How far a build123d part reaches, and how much it holds.

The kernel's own bounding box is exact on planes, cylinders and cones, but not always on a free-form face, a
ball or a torus that was cut: it can then hold a piece that was cut away (a spring ground flat, 36.0 mm long, was
told as 38.4), or miss some of what is left (17.87 mm for 18.0). So where a part has such faces its box is set
beside its mesh, whose points all lie on the part, and each side the two don't agree on is the mesh's.
"""

import math
from typing import List, Tuple

#: Faces whose box the kernel gets right however they are cut, by build123d's name for the surface.
EXACT = ("PLANE", "CYLINDER", "CONE")
#: The chord error of the mesh the box is set beside, and the most by which it can fall short of a box that is
#: right, both as parts of the box's diagonal.
CHORD, SLACK = 2e-4, 1.5e-3
#: How far (radians) the mesh turns from one edge to the next: a quick look, a closer one where that leaves
#: a doubt, and the closest, slow on a long spring, only where a side seems a little too long. A round of the
#: part's own size falls short by up to 0.0021 of the diagonal in the second, a flat lens by up to 0.0047.
TURNS = (0.3, 0.15, 0.05)


def _beside(shape, low: List[float], high: List[float]) -> Tuple[List[float], List[float]]:
    """The box with each side that its mesh doesn't bear out put where the mesh ends."""
    from build123d import Compound
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
    diag = math.dist(low, high)
    lo, hi = low, high
    for turn in TURNS:
        # a copy without its mesh: a mesh left on the part itself would be taken for the export's
        apart = Compound(BRepBuilderAPI_Copy(shape.wrapped, True, False).Shape())
        try:
            points, _ = apart.tessellate(CHORD * diag, turn)
        except AttributeError:                    # build123d's, on a face the kernel makes no mesh for
            return low, high
        if not points:
            return low, high
        lo, hi, gaps = list(low), list(high), []
        for i, axis in enumerate("XYZ"):
            along = [getattr(p, axis) for p in points]
            gaps += [min(along) - low[i], high[i] - max(along)]
            # past the kernel's box by anything is out of it; short of it by the mesh's own error is not
            if not -1e-6 * diag <= min(along) - low[i] <= SLACK * diag:
                lo[i] = min(along)
            if not -1e-6 * diag <= high[i] - max(along) <= SLACK * diag:
                hi[i] = max(along)
        # a point past the box is proof, and a long gap no mesh error: only a short gap needs the closest look
        if (lo, hi) == (low, high) or (turn == TURNS[1] and not any(SLACK * diag < g <= 9 * SLACK * diag for g in gaps)):
            break
    return lo, hi


def volume_of(shape) -> float:
    """The volume of all bodies of a shape. build123d's own counts the bodies of the outermost group alone, so that an
    assembly made of sub-assemblies has none."""
    solids = shape.solids()
    return sum(float(s.volume) for s in solids) if solids else float(shape.volume)


def part_box(shape) -> Tuple[List[float], List[float], bool]:
    """(lowest corner, size, whether a side was taken from the mesh)."""
    bb = shape.bounding_box()
    low, high = [float(v) for v in (bb.min.X, bb.min.Y, bb.min.Z)], [float(v) for v in (bb.max.X, bb.max.Y, bb.max.Z)]
    lo, hi = low, high
    if any(str(f.geom_type).split(".")[-1].upper() not in EXACT for f in shape.faces()):
        lo, hi = _beside(shape, low, high)
    return lo, [b - a for a, b in zip(lo, hi)], (lo, hi) != (low, high)
