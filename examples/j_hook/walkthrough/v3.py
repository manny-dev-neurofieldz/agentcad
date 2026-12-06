"""Pegboard J-hook: a round section swept along a bent, filleted path.

The path is a polyline (down the board, out, up into the hook) whose
corners are rounded, and a circle is swept along it; a short peg at the top
plugs a 6.35 mm board hole. Every dimension is a parameter.

Operations: FilletPolyline path, sweep of a planar section, union with a
cylinder, a chamfer on the peg tip.
"""
from math import cos, radians

from build123d import *

try:
    from maceff_agentcad.annotate import print_pose
except ImportError:                       # without maceff-agentcad the pose is only a comment
    def print_pose(*args, **kwargs):
        pass


def build(wire_d=5.0, drop=25.0, reach=30.0, lip=12.0, bend_r=6.0, peg_d=6.2, peg_len=6.0, flat=None):
    pts = [(0, 0, 0), (0, 0, -drop), (reach, 0, -drop), (reach, 0, -drop + lip)]
    path = Wire(FilletPolyline(*pts, radius=bend_r).edges())
    plane = Plane(origin=path.position_at(0), z_dir=path.tangent_at(0))
    section = plane * Circle(wire_d / 2)
    hook = sweep(section, path=path)
    peg = Pos(0, 0, peg_len / 2 - 0.5) * Cylinder(peg_d / 2, peg_len + 1)
    peg = chamfer(peg.edges().group_by(Axis.Z)[-1], min(1.0, peg_d / 4))
    # The side that lies on the bed is cut flat where the round section's slope reaches 45 degrees, so nothing
    # under the part overhangs further than the printer allows: r (1 - cos 45) off a round of radius r.
    r = wire_d / 2
    flat = r * (1 - cos(radians(45))) if flat is None else flat
    part = hook + peg
    part -= Pos(0, r - flat + 50, 0) * Box(200, 100, 200)
    print_pose(up=(0, -1, 0))           # lying on its side: the hook's plane flat on the bed
    return part
