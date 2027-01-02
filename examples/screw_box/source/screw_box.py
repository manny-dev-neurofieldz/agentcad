"""A box and its lid, held by four M3 screws in heat-set inserts.

One source builds either part or the assembly: `-D part=lid`, `-D part=box`, or both with the lid on (`-D lift=15`
raises it for a picture). The box stands on z = 0. Where the screws go is worked out once, from the box, and both
parts use it; `own_edge=true` is the mistake of the walkthrough's first try, a lid that counts from its own edge.

Operations: Box, posts grown into the corners, blind holes, a through hole with a countersink, a Compound.
"""
from build123d import *

INSERT_HOLE = 4.0       # for an M3 insert 4.6 wide (maceff_agentcad hardware M3)
INSERT_WALL = 1.6       # the material it wants round it
CLEARANCE = 3.4         # M3, normal
SINK = 6.72             # M3 countersunk head, 90 degrees


def build(part="assembly", length=60.0, width=40.0, height=20.0, wall=2.0, floor=2.0, inset=6.0, insert_deep=6.0,
          lid_t=3.0, overhang=1.0, own_edge=False, lift=0.0):
    def places(l, w):
        return [(x * (l / 2 - inset), y * (w / 2 - inset)) for x in (-1, 1) for y in (-1, 1)]

    up = (Align.CENTER, Align.CENTER, Align.MIN)
    outside = Box(length, width, height, align=up)
    post = 2 * max(INSERT_HOLE / 2 + INSERT_WALL, inset)           # out to the walls it stands in
    box = outside - Pos(0, 0, floor) * Box(length - 2 * wall, width - 2 * wall, height, align=up)
    for x, y in places(length, width):
        box += Pos(x, y, 0) * Box(post, post, height, align=up) & outside
    for x, y in places(length, width):                             # all posts first: a later one would fill an earlier hole
        box -= Pos(x, y, height - insert_deep) * Cylinder(INSERT_HOLE / 2, insert_deep, align=up)

    size = (length + 2 * overhang, width + 2 * overhang)
    lid = Pos(0, 0, height) * Box(*size, lid_t, align=up)
    sink = (SINK - CLEARANCE) / 2
    for x, y in places(*(size if own_edge else (length, width))):
        lid -= Pos(x, y, height) * Cylinder(CLEARANCE / 2, lid_t, align=up)
        lid -= Pos(x, y, height + lid_t - sink) * Cone(CLEARANCE / 2, SINK / 2, sink, align=up)
    if part == "box":
        return box
    if part == "lid":
        return lid
    return Compound(children=[box, Pos(0, 0, lift) * lid])
