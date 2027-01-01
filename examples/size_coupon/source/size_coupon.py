"""A size coupon: a small plate with a row of holes and a row of posts of the same diameters.

Print it, measure it with calipers, and write the readings into record/job.toml. They say by how
much this printer, in this material, prints a hole too small and a post too large, before a
clearance is chosen for a real part.

The sizes are round numbers, so that a reading shows its miss at once. Every hole has room around
it for the calipers' jaws, and its lower edge is chamfered: the first layer bulges, and a jaw that
rests on the bulge reads the bulge and not the hole.

Operations: a box, cylinders added and removed in a loop over one list of sizes, one chamfer on the
plate's lower edges and one on each post's top.
"""
from build123d import *


def build(sizes=(4.0, 6.0, 10.0, 16.0), plate_t=3.0, post_h=10.0, gap=5.0, edge=0.5):
    length = sum(sizes) + gap * (len(sizes) + 1)
    row = max(sizes)
    width = 2 * row + 3 * gap
    low = (Align.MIN, Align.MIN, Align.MIN)
    up = (Align.CENTER, Align.CENTER, Align.MIN)

    plate = Box(length, width, plate_t, align=low)
    posts = []
    x = gap
    for d in sizes:
        centre = x + d / 2
        plate -= Pos(centre, gap + row / 2, 0) * Cylinder(d / 2, plate_t, align=up)
        post = Cylinder(d / 2, post_h, align=up)
        post = chamfer(post.edges().group_by(Axis.Z)[-1], edge)
        posts.append(Pos(centre, 2 * gap + 1.5 * row, plate_t) * post)
        x += d + gap
    plate = chamfer(plate.edges().group_by(Axis.Z)[0], edge)    # the outline and every hole, where the first layer bulges
    return plate + posts
