"""A snap arm and the post that stops it.

The arm is a cantilever from the base block; pressed at its tip it bends down until its underside lands on the
post, which then takes the rest of the load. The arm's thickness and the gap set how far it travels before the stop
and how hard the root is strained when it lands; `maceff_agentcad probe flex` reads both from `snap_arm.flex.toml`.

Operations: Boxes placed with Pos and aligned to their minimum corner, unions into one solid.
"""
from build123d import *


def build(arm_l=22.0, arm_t=1.2, gap=0.8, depth=5.0):
    lo = (Align.MIN, Align.MIN, Align.MIN)
    base = Pos(-6, 0, 0) * Box(6, 3.0 + gap + arm_t, depth, align=lo)         # the block the arm grows from
    bar = Pos(-6, 0, 0) * Box(6 + arm_l - 2, 1.0, depth, align=lo)            # the floor that carries the post
    post = Pos(arm_l - 4, 1.0, 0) * Box(2, 2.0, depth, align=lo)              # top at y 3.0, under the arm's tip
    arm = Pos(0, 3.0 + gap, 0) * Box(arm_l, arm_t, depth, align=lo)
    return base + bar + post + arm
