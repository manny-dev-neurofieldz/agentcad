"""Compression spring: closed and ground ends, so that it stands on a flat.

The wire's height is an integral of the pitch, which is close to the wire's
diameter in the end coils and grows smoothly to the working pitch between
them. A circle is swept along that curve, and a slab cuts both ends flat, as a
spring maker grinds them. Before the grinding the volume must be the wire's
section times its length: a sweep that folds or twists misses that.

Operations: Spline through computed points, sweep of a circle with a Frenet frame, intersection with a box.
"""
from math import cos, pi, sin, tau

from build123d import *


def build(wire_d=2.0, coil_d=16.0, free_length=36.0, active=5.0, closed=1.0, blend=0.5, gap=0.1, grind=0.75, steps=24):
    turns = active + 2 * closed
    tight = wire_d + gap                        # the end coils nearly touch
    rise = free_length + (2 * grind - 1) * wire_d       # of the wire's middle, before the grinding

    def share(turn):
        """0 in an end coil, 1 between them, with a smooth step of `blend` turns."""
        t = min(max((min(turn, turns - turn) - closed) / blend, 0.0), 1.0)
        return t * t * (3 - 2 * t)

    count = round(turns * steps)
    at = [turns * i / count for i in range(count + 1)]
    middle = [share((a + b) / 2) for a, b in zip(at, at[1:])]
    step = turns / count
    # The pitch between the ends that makes the spring as long as asked
    pitch = tight + (rise - tight * turns) / (step * sum(middle))
    if pitch <= tight:
        raise ValueError(f"{turns:g} turns of {wire_d:g} mm wire don't leave a gap in {free_length:g} mm")
    z = [0.0]
    for s in middle:
        z.append(z[-1] + step * (tight + (pitch - tight) * s))

    r = coil_d / 2
    points = [(r * cos(tau * t), r * sin(tau * t), h) for t, h in zip(at, z)]
    path = Spline(*points)
    wire = sweep(Plane(origin=path @ 0, z_dir=path % 0) * Circle(wire_d / 2), path=path, is_frenet=True)

    expected = pi * (wire_d / 2) ** 2 * path.length
    if abs(wire.volume / expected - 1) > 0.002:
        raise ValueError(f"the swept wire holds {wire.volume:.1f} mm^3, not section times length, {expected:.1f}")

    # The tip is left (1 - grind) of the wire thick
    side = coil_d + 2 * wire_d
    wire = Pos(0, 0, (0.5 - grind) * wire_d) * wire
    return wire & Pos(0, 0, free_length / 2) * Box(side, side, free_length)
