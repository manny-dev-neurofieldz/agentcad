# compression_spring (build123d)

A compression spring of 2 mm wire, 16 mm across the wire's middle and 36 mm
long, with closed and ground ends: the end coils nearly touch, and both ends
are cut flat, so that the spring stands on its own.

What it exercises: a path computed point by point (the pitch grows smoothly
from the end coils to the middle ones), a circle swept along it, and an
intersection with a slab for the ground ends.

What the program checks for itself: before the grinding, the wire must hold
its section times its length. A sweep that folds is still one valid solid, and
looks right in a render. With end tangents on the spline, a first version of
this one held 10 % too much, and only this check told.

    maceff_agentcad session iterate examples/compression_spring examples/compression_spring/source/compression_spring.py -D active=8
