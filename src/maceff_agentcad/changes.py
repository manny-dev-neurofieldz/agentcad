"""What changed between two exact parts, in words.

A distance says that two parts differ somewhere by some amount. The faces say what was done: a hole is larger, a
wall's side moved, a boss is gone. Faces that lie on the same plane, or on the same cylinder, are taken together;
those both parts have are left out, and each of the rest is set beside the one nearest to it in the other part. A
part that is only moved, turned or mirrored is told as that, since every one of its faces would differ.
"""

import math
from itertools import permutations, product
from typing import Any, Dict, List, Optional, Sequence, Tuple

#: Lengths (mm) and directions (the sine of an angle) closer than this are the same; a STEP file keeps more.
SAME_MM, SAME_DIR = 1e-3, 1e-4
#: A part of more faces than this is measured, but its faces are not set beside each other one by one.
MAX_FACES = 2000
#: How many different marks beside an axis are asked for the angle about it: a bore's seam can stay where it was.
MARKS = 8


def _v(p) -> Tuple[float, float, float]:
    return (float(p.X), float(p.Y), float(p.Z))


def _dot(a, b) -> float:
    return sum(x * y for x, y in zip(a, b))


def _along(origin, direction, t: float) -> Tuple[float, ...]:
    return tuple(o + t * d for o, d in zip(origin, direction))


def _parallel(a, b) -> bool:
    return math.dist(a, b) < SAME_DIR


def _one_way(d) -> Tuple[float, ...]:
    """An axis has no front: the direction whose first coordinate that isn't nothing is positive."""
    for x in d:
        if abs(x) > 1e-6:
            return tuple(-c for c in d) if x < 0 else tuple(d)
    return tuple(d)


def radius_of(face) -> float:
    """A cylinder's radius, asked of the kernel: build123d's ``Face.radius`` is None where a cut left the face on a
    trimmed surface."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    return float(BRepAdaptor_Surface(face.wrapped).Cylinder().Radius())


def _turn_of(face) -> float:
    """How far a cylinder's face goes round, in radians."""
    from OCP.BRepTools import BRepTools
    u0, u1, _, _ = BRepTools.UVBounds_s(face.wrapped)
    return abs(u1 - u0)


def _spread(face) -> List[List[float]]:
    """The face's moments of inertia about its own centre: with its area and its centre, what tells one way for it to
    lie from another (a ring on its edge from one lying flat, a left-hand twist from a right-hand one)."""
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    from OCP.gp import gp_Pnt
    here = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face.wrapped, here)
    c = here.CentreOfMass()
    about = GProp_GProps(gp_Pnt(c.X(), c.Y(), c.Z()))
    BRepGProp.SurfaceProperties_s(face.wrapped, about)
    m = about.MatrixOfInertia()
    return [[m.Value(i, j) for j in (1, 2, 3)] for i in (1, 2, 3)]


def read_faces(shape) -> List[Dict[str, Any]]:
    """Each face: its kind, area and centre, a plane's normal, a cylinder's axis, radius and which side is solid."""
    from build123d import CenterOf
    out = []
    for f in shape.faces():
        kind = str(f.geom_type).split(".")[-1].lower()
        box = f.bounding_box()
        rec: Dict[str, Any] = {"kind": kind, "area": float(f.area), "at": _v(f.center(CenterOf.MASS)),
                               "low": _v(box.min), "high": _v(box.max), "spread": _spread(f), "face": f}
        try:
            if kind == "plane":
                rec["normal"] = _v(f.normal_at())
                rec["level"] = _dot(rec["normal"], rec["at"])
            elif kind == "cylinder":
                axis = f.axis_of_rotation
                d = _one_way(_v(axis.direction))
                o = _v(axis.position)
                rec["axis"], rec["foot"] = d, _along(o, d, -_dot(o, d))       # the axis' point nearest the origin
                rec["radius"], rec["turn"] = radius_of(f), _turn_of(f)
                p = f.position_at(0.5, 0.5)
                out_of_axis = [a - b for a, b in zip(_v(p), _along(rec["foot"], d, _dot(_v(p), d)))]
                rec["hollow"] = _dot(_v(f.normal_at(p)), out_of_axis) < 0
        except Exception:  # noqa: BLE001 - a face the kernel can't describe is counted with its kind alone
            rec = {k: rec[k] for k in ("kind", "area", "at", "low", "high", "spread", "face")}
        out.append(rec)
    return out


def _joined(faces: Sequence[Dict[str, Any]], same) -> List[Dict[str, Any]]:
    """Faces that lie on the same surface as one: their areas together, the centre by area."""
    groups: List[Dict[str, Any]] = []
    for f in faces:
        for g in groups:
            if same(g, f):
                area = g["area"] + f["area"]
                g["at"] = tuple((a * g["area"] + b * f["area"]) / area for a, b in zip(g["at"], f["at"])) if area else g["at"]
                g["low"], g["high"] = tuple(map(min, g["low"], f["low"])), tuple(map(max, g["high"], f["high"]))
                g["area"], g["turn"] = area, min(2 * math.pi, g.get("turn", 0.0) + f.get("turn", 0.0))
                break
        else:
            groups.append(dict(f))
    return groups


def _same_flat(a, b) -> bool:
    return _parallel(a["normal"], b["normal"]) and abs(a["level"] - b["level"]) < SAME_MM


def _same_axis(a, b) -> bool:
    return _parallel(a["axis"], b["axis"]) and math.dist(a["foot"], b["foot"]) < SAME_MM


def _same_round(a, b) -> bool:
    return a["hollow"] == b["hollow"] and abs(a["radius"] - b["radius"]) < SAME_MM and _same_axis(a, b)


def _leftover(old, new, same) -> Tuple[List, List]:
    """What each side has that the other hasn't."""
    return ([f for f in old if not any(same(f, g) for g in new)],
            [g for g in new if not any(same(f, g) for f in old)])


def _over(f, g) -> bool:
    """Whether the boxes of two faces share more than an edge."""
    for lo, hi, lo2, hi2 in zip(f["low"], f["high"], g["low"], g["high"]):
        thin = min(hi - lo, hi2 - lo2) <= SAME_MM
        if min(hi, hi2) - max(lo, lo2) <= (-SAME_MM if thin else SAME_MM):
            return False
    if f["kind"] == "plane":
        return _shared_area(f, g) > SAME_MM ** 2
    if f["kind"] == "cylinder" and "axis" in f:                     # how far each reaches along the axis they share
        (a, b), (c, d) = _reach(f, f["axis"]), _reach(g, f["axis"])
        return min(b, d) - max(a, c) > SAME_MM
    return True


def _shared_area(f, g) -> float:
    """How much of one flat side lies on another of the same plane. Their boxes tell it only while the part lies straight."""
    if abs(f["area"] - g["area"]) < SAME_MM and math.dist(f["at"], g["at"]) < SAME_MM:
        return f["area"]
    if math.dist(f["normal"], g["normal"]) > 1e-7:
        return f["area"]            # the kernel finds nothing where two planes cross; the boxes have said that they do
    from build123d import Vector
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    beside = g["face"].translate(Vector(*(x * (f["level"] - g["level"]) for x in f["normal"])))
    common, held = BRepAlgoAPI_Common(f["face"].wrapped, beside.wrapped), GProp_GProps()
    if not common.IsDone():
        return f["area"]
    BRepGProp.SurfaceProperties_s(common.Shape(), held)
    return held.Mass()


def _reach(f, axis) -> Tuple[float, float]:
    """From where to where a round side goes along its axis."""
    along = [_dot(_v(e.position_at(t)), axis) for e in f["face"].edges() for t in (0.0, 0.25, 0.5, 0.75)]
    return (min(along), max(along)) if along else (-math.inf, math.inf)


def _elsewhere(faces, others, same) -> List[Dict[str, Any]]:
    """The faces whose plane or cylinder the other part has too, with nothing of it where the face is: a post gone
    from a grid of posts, whose sides others still share."""
    out = []
    for f in faces:
        on = [g for g in others if same(f, g)]
        if on and not any(_over(f, g) for g in on):
            out.append(f)
    return out


def _paired(old, new, cost) -> Tuple[List[Tuple[Dict, Dict]], List, List]:
    """The nearest of ``old`` and ``new`` two by two, by ``cost`` (None: never the same thing), and the rest."""
    offers = sorted(((c, i, j) for i, f in enumerate(old) for j, g in enumerate(new)
                     if (c := cost(f, g)) is not None), key=lambda o: o[0])
    pairs, seen_i, seen_j = [], set(), set()
    for _, i, j in offers:
        if i not in seen_i and j not in seen_j:
            seen_i.add(i)
            seen_j.add(j)
            pairs.append((old[i], new[j]))
    return pairs, [f for i, f in enumerate(old) if i not in seen_i], [g for j, g in enumerate(new) if j not in seen_j]


def _size(f) -> Tuple:
    """What a side keeps when it is moved, however far: the way it faces, and its measures."""
    if f["kind"] == "plane":
        return "plane", tuple(round(x, 3) + 0.0 for x in f["normal"]), float(f"{f['area']:.4g}")
    return "round", f["hollow"], _whole(f), tuple(round(x, 3) + 0.0 for x in _one_way(f["axis"])), round(f["radius"], 3), float(f"{f['area']:.4g}")


def _as_a_group(old: List[Tuple], new: List[Tuple]) -> List[Tuple[int, int]]:
    """Which of as many places each went to: the pairs with the least sum of squared distances. How far the whole group
    went makes no difference to it, and a group that moved, spread, stretched or shrank keeps its order without a cross."""
    import numpy as np
    from scipy.optimize import linear_sum_assignment
    a, b = np.array(old, dtype=float), np.array(new, dtype=float)
    return [(int(i), int(j)) for i, j in zip(*linear_sum_assignment(((a[:, None] - b[None]) ** 2).sum(axis=-1)))]


def _far(gone, came) -> Tuple[List[Tuple[Dict, Dict]], List, List]:
    """The sides that went a long way: as many of one size are gone as are new. They are matched as a group,
    so a row that moved on by more than its pitch moves as a row. The flat sides of a pocket or a post, three or
    more that touch, are left to be told together."""
    def by_size(faces):
        whole = {id(f) for g in _together([f for f in faces if f["kind"] == "plane"]) if len(g) >= 3 for f in g}
        kinds: Dict[Tuple, List[int]] = {}
        for i, f in enumerate(faces):
            if id(f) not in whole:
                kinds.setdefault(_size(f), []).append(i)
        return kinds

    def place(f):
        return tuple(round(x, 3) + 0.0 for x in (f["foot"] if "foot" in f else f["at"]))

    pairs, left, right = [], set(range(len(gone))), set(range(len(came)))
    new = by_size(came)
    for size, i in by_size(gone).items():
        j = new.get(size, [])
        if len(i) == len(j):
            i, j = sorted(i, key=lambda k: place(gone[k])), sorted(j, key=lambda k: place(came[k]))
            pairs += [(gone[i[m]], came[j[n]]) for m, n in _as_a_group([place(gone[k]) for k in i], [place(came[k]) for k in j])]
            left, right = left - set(i), right - set(j)
    return pairs, [gone[k] for k in sorted(left)], [came[k] for k in sorted(right)]


def _flat_cost(f, g) -> Optional[float]:
    if not _parallel(f["normal"], g["normal"]):
        return None
    step = abs(f["level"] - g["level"])
    beside = math.sqrt(max(0.0, math.dist(f["at"], g["at"]) ** 2 - step ** 2))
    small, large = sorted((f["area"], g["area"]))
    # a side that moved is about as large as it was, and still mostly over its old place
    if small < 0.25 * large or beside > 0.5 * math.sqrt(large) or step > math.sqrt(large):
        return None
    return step + beside


def _round_cost(f, g) -> Optional[float]:
    if f["hollow"] != g["hollow"] or not _parallel(f["axis"], g["axis"]):
        return None
    if _whole(f) != _whole(g):                  # on its own axis it is the same post, free of its wall now or grown into it
        return abs(f["radius"] - g["radius"]) if _same_axis(f, g) and _over(f, g) else None
    shift, grown = math.dist(f["foot"], g["foot"]), abs(f["radius"] - g["radius"])
    if shift > 4 * max(f["radius"], g["radius"]) or (shift >= SAME_MM and grown >= 0.5 * f["radius"]):
        return None
    along = abs(_dot(f["at"], f["axis"]) - _dot(g["at"], f["axis"]))
    return shift + grown + 1e-3 * along


def _whole(f) -> bool:
    return f["turn"] > 2 * math.pi - 0.02


def _n(x: float) -> str:
    x = round(x, 3) + 0.0
    return f"{x:.6g}"


def _named(p, but: Optional[int] = None) -> str:
    return ", ".join(f"{a} {_n(x)}" for i, (a, x) in enumerate(zip("xyz", p)) if i != but)


def _way(d) -> Tuple[str, Optional[int]]:
    """A direction in words, and the index of the axis it lies along."""
    for i, a in enumerate("xyz"):
        if abs(abs(d[i]) - 1) < 1e-6:
            return ("+" if d[i] > 0 else "-") + a, i
    return "(" + ", ".join(f"{x:.3g}" for x in (round(c, 3) + 0.0 for c in d)) + ")", None


def _round_words(f) -> str:
    if _whole(f):
        return f"{'hole' if f['hollow'] else 'round'} d {_n(2 * f['radius'])}"
    return f"{'hollow' if f['hollow'] else 'rounded'} side r {_n(f['radius'])}"


def _axis_words(f) -> str:
    way, i = _way(f["axis"])
    if i is None:
        return f"along {way} through {_named(_along(f['foot'], f['axis'], _dot(f['at'], f['axis'])))}"
    return f"along {way[1]} at {_named(f['foot'], i)}"


def _flat_words(f) -> str:
    return f"flat side towards {_way(f['normal'])[0]}"


def _flat_place(f) -> str:
    _, i = _way(f["normal"])
    return f"{'xyz'[i]} {_n(f['at'][i])}" if i is not None else f"{_named(f['at'])}"


def _alike(f, g=None, word: str = "") -> Dict[str, str]:
    """A round side's sentence in two halves, what happened and where, to tell those alike together."""
    _, i = _way(f["axis"])
    if i is None:
        return {}
    what, end = f"{_round_words(f)} along {'xyz'[i]}", f": {word}" if word else ""
    if g is not None and _whole(f) != _whole(g):
        end = f": now {_round_words(g)}, {'all the way round' if _whole(g) else 'no longer all the way round'}"
    elif g is not None:
        if abs(f["radius"] - g["radius"]) >= SAME_MM:
            what = f"{_round_words(f)} -> {_n(2 * g['radius'] if _whole(g) else g['radius'])} along {'xyz'[i]}"
        if _moved(f, g):
            end = f": moved {_n(math.dist(f['foot'], g['foot']))} mm"
    said = {"alike": what, "place": _named(f["foot"], i), "end": end}
    if g is not None and _whole(f) == _whole(g) and _moved(f, g):
        far = math.dist(f["foot"], g["foot"])
        said["way"] = _way([(y - x) / far for x, y in zip(f["foot"], g["foot"])])[0]
    return said


def _moved(f, g) -> bool:
    # a rounded edge of another radius has its axis elsewhere, and nobody moved it
    return math.dist(f["foot"], g["foot"]) >= SAME_MM and (_whole(f) or abs(f["radius"] - g["radius"]) < SAME_MM)


def _pair_words(f, g) -> str:
    if f["kind"] == "plane":
        _, i = _way(f["normal"])
        step = g["level"] - f["level"]
        if abs(step) < SAME_MM:
            aside = [b - a for a, b in zip(f["at"], g["at"])]
            far = math.dist(f["at"], g["at"])
            return f"{_flat_words(f)} at {_flat_place(f)}: moved {_n(far)} mm towards {_way([x / far for x in aside])[0]}"
        if i is None:
            return f"{_flat_words(f)} at {_flat_place(f)}: {_n(abs(step))} mm {'out' if step > 0 else 'in'}"
        return f"{_flat_words(f)}: {_flat_place(f)} -> {_n(g['at'][i])}"
    what = _round_words(f)
    if _whole(f) != _whole(g):
        return f"{what} {_axis_words(f)}: now {_round_words(g)}, {'all the way round' if _whole(g) else 'no longer all the way round'}"
    if abs(f["radius"] - g["radius"]) >= SAME_MM:
        what += f" -> {_n(2 * g['radius'] if _whole(g) else g['radius'])}"
    shift = math.dist(f["foot"], g["foot"])
    _, i = _way(f["axis"])
    moved = f": moved {_n(shift)} mm to {_named(_along(g['foot'], g['axis'], _dot(f['at'], f['axis'])), i)}" if _moved(f, g) else ""
    return f"{what} {_axis_words(f)}{moved}"


def _together(faces) -> List[List[Dict[str, Any]]]:
    """Faces that touch, as one group: the sides of a pocket or of a boss."""
    def touch(f, h):        # their boxes first, which is quick; of a part that lies askew they touch where the faces don't
        return all(f["low"][k] <= h["high"][k] + SAME_MM and h["low"][k] <= f["high"][k] + SAME_MM for k in range(3)) \
            and f["face"].distance_to(h["face"]) < SAME_MM

    groups: List[List[Dict[str, Any]]] = []
    for f in faces:
        near = [g for g in groups if any(touch(f, h) for h in g)]
        groups = [g for g in groups if not any(g is n for n in near)] + [[f] + [h for g in near for h in g]]
    return groups


def _rest_words(kind: str, faces, word: str) -> List[Dict[str, Any]]:
    """The faces only one part has: a sentence each, or one for three flat sides or more that touch."""
    out = []
    for group in (_together(faces) if kind == "plane" else [[f] for f in faces]):
        area = sum(f["area"] for f in group)
        if len(group) >= 3:
            spans = ", ".join(f"{a} {_n(min(f['low'][k] for f in group))} to {_n(max(f['high'][k] for f in group))}"
                              for k, a in enumerate("xyz"))
            out.append({"kind": kind, "what": word, "area": area, "sentence": f"{len(group)} flat sides within {spans}: {word}"})
            continue
        for f in group:
            text = f"{_round_words(f)} {_axis_words(f)}" if kind == "cylinder" else f"{_flat_words(f)} at {_flat_place(f)}"
            out.append({"kind": kind, "what": word, "area": f["area"], "sentence": f"{text}: {word}",
                        **(_alike(f, word=word) if kind == "cylinder" else {})})
    return out


#: What the other surfaces are called.
_OTHER = {"cone": "conical", "sphere": "ball", "torus": "ring-shaped"}


#: Where along an edge its points are taken, and at most how many of a part's curves, and of its lines and
#: circles, are asked for.
_ALONG, _ASKED = (0.0, 0.13, 0.31, 0.57, 0.83), 300


def _sides(shape) -> List[Tuple]:
    """Each side of a part with its box."""
    return [(f, _v(b.min), _v(b.max)) for f in shape.faces() for b in (f.bounding_box(),)]


def _edges_lie_on(shape, sides, R=None, t=None) -> bool:
    """Whether points along the edges of ``shape``, moved, lie on ``sides`` (``_sides`` of the other part): a lobed side turned about its
    own middle keeps its area, its centre and its moments. On the sides and not the edges, for the seam of a round one
    can be anywhere."""
    import numpy as np
    from build123d import Vertex
    plain: Tuple[List, List] = ([], [])                    # the curves, then the lines and circles, which the moments settle
    for e in shape.edges():
        plain[str(e.geom_type).split(".")[-1] in ("LINE", "CIRCLE")].append(e)
    points = []
    for edges in plain:                                    # whole edges are left out, not places along them
        some = edges[::max(1, math.ceil(len(edges) * len(_ALONG) / _ASKED))]
        points += [_v(e.position_at(s)) for e in some for s in _ALONG]
    room = 10 * SAME_MM
    for p in points:
        q = np.array(p) if R is None else np.array(R) @ np.array(p) + np.array(t)
        at = Vertex(*(float(x) for x in q))
        # no side has the point on it but one whose box holds it, or nearly
        near = (f for f, lo, hi in sides if all(a - room <= x <= b + room for a, x, b in zip(lo, q, hi)))
        if all(f.distance_to(at) >= 5 * SAME_MM for f in near):
            return False
    return True


def _other_words(old, new) -> List[Dict[str, Any]]:
    """Sides that are neither flat nor cylindrical, by kind: how many came, went, or are not what they were. One
    that a neighbour trims otherwise counts as changed, since these faces are not set beside each other in detail."""
    import numpy as np

    def alike(f, g):
        return (abs(f["area"] - g["area"]) <= 1e-4 * f["area"] + 1e-3 and math.dist(f["at"], g["at"]) < 5 * SAME_MM
                and np.abs(np.subtract(f["spread"], g["spread"])).max() <= 1e-3 * np.trace(f["spread"]) + 1e-6
                and _edges_lie_on(f["face"], _sides(g["face"])))
    named = [[dict(f, name=_OTHER.get(f["kind"], "free-form")) for f in faces if "axis" not in f and "normal" not in f]
             for faces in (old, new)]
    out = []
    for name in sorted({f["name"] for faces in named for f in faces}):
        a, b = ([f for f in faces if f["name"] == name] for faces in named)
        gone, came = _leftover(a, b, alike)
        both = min(len(gone), len(came))
        for word, n, rest in (("changed", both, came), ("gone", len(gone) - both, gone), ("new", len(came) - both, came)):
            if n:
                at = max(rest, key=lambda f: f["area"])["at"]
                where = f"at {_named(at)}" if n == 1 and len(rest) == 1 else f"the largest near {_named(at)}"
                out.append({"kind": name, "what": word, "area": sum(f["area"] for f in rest),
                            "sentence": f"{n} {name} side{'s' if n > 1 else ''}, {where}: {word}"})
    return out


# --- a part that only moved -----------------------------------------------------------------------------

def _arrays(faces):
    import numpy as np
    return (np.array([f["area"] for f in faces]), np.array([f["at"] for f in faces]),
            np.array([f["spread"] for f in faces]))


def _lies_on(old, new, R, t) -> bool:
    """Whether each face of ``old``, moved, is one of ``new``: as large, in its place, and lying the same way."""
    import numpy as np
    (area, at, spread), (area2, at2, spread2) = old, new
    left = np.ones(len(area2), dtype=bool)
    at, spread = at @ R.T + t, R @ spread @ R.T
    for i in range(len(area)):
        size = float(np.trace(spread[i]))
        hit = np.nonzero(left & (np.abs(area2 - area[i]) <= 1e-4 * area[i] + 1e-3)
                         & (np.linalg.norm(at2 - at[i], axis=1) < 5 * SAME_MM)
                         & (np.abs(spread2 - spread[i]).max(axis=(1, 2)) <= 1e-3 * size + 1e-6))[0]
        if not len(hit):
            return False
        left[hit[0]] = False
    return True


def _frame(u, v):
    """Two directions made into a right-handed frame, its axes in the columns; None where they are nearly one."""
    import numpy as np
    x = u / np.linalg.norm(u)
    z = np.cross(x, v)
    if np.linalg.norm(z) < 1e-3 * max(np.linalg.norm(v), 1e-12):
        return None
    z = z / np.linalg.norm(z)
    return np.stack([x, np.cross(z, x), z], axis=1)


def _corners(faces):
    """The corners of a part's sides, each once; a round side has one on its seam."""
    import numpy as np
    points = [_v(v) for f in faces for v in f["face"].vertices()]
    return np.unique(np.round(np.array(points), 6), axis=0) if points else np.zeros((0, 3))


def _beside(axis, mid, whole, spreads, areas, corners):
    """What a part has beside an axis through its middle, for the angle about it: directions, each with numbers that
    a turn leaves as they are. The corners, and the longest way across of the part and of its uneven sides."""
    import numpy as np
    out = []
    for p in corners:
        d = p - mid
        up = d @ axis
        side = d - up * axis
        far = np.linalg.norm(side)
        if far > 20 * SAME_MM:
            out.append(((0.0, far, up), side / far, False))
    across = np.eye(3) - np.outer(axis, axis)
    for n, m in enumerate([whole, *spreads]):
        size, way = np.linalg.eigh(across @ m @ across + 2 * np.trace(m) * np.outer(axis, axis))
        if size[1] - size[0] > 1e-2 * np.trace(m):              # the axis itself comes last
            out.append(((1.0 if n else 2.0, areas[n - 1] ** 0.5 if n else 0.0, 0.0), way[:, 0], True))
    return out


def _angles(u, w, beside, beside2):
    """The turns that lay axis ``u`` on ``w`` and something beside the one on its like beside the other, as they are and
    mirrored: from ``MARKS`` different things at most, those with the fewest likes first."""
    import numpy as np

    def alike(sign, other):
        return max(abs(x - y) for x, y in zip(sign, other)) < 10 * SAME_MM

    def likes(b):
        return sum(alike(b[0], other) for other, _, _ in beside2) * (2 if b[2] else 1) or math.inf
    asked: List[Tuple] = []
    for sign, side, both_ways in sorted(beside, key=likes):
        if len(asked) == MARKS:
            return
        if any(alike(sign, other) for other in asked):
            continue
        asked.append(sign)
        F = np.stack([u, side, np.cross(u, side)], axis=1)
        for sign2, side2, _ in beside2:
            if alike(sign, sign2):
                for way in ((side2, -side2) if both_ways else (side2,)):
                    G = np.stack([w, way, np.cross(w, way)], axis=1)
                    yield G @ F.T, G @ np.diag([1.0, 1.0, -1.0]) @ F.T


def _tries(old, new, a, b, corners=lambda: ((), ())):
    """The turns worth a try, likeliest first: none, the quarter turns, those that lay two faces of ``old`` and the
    middle on two faces of ``new`` as large and as far apart, and for a part with every centre on one line the turn of
    that line and the angles about it that ``corners`` and uneven sides give."""
    import numpy as np
    quarter = []
    for perm in permutations(range(3)):
        for signs in product((1.0, -1.0), repeat=3):
            R = np.zeros((3, 3))
            for row, (col, s) in enumerate(zip(perm, signs)):
                R[row, col] = s
            quarter.append(R)
    turns = sorted(quarter, key=lambda R: (np.linalg.det(R) < 0, -np.trace(R)))
    yield from (R for R in turns if np.linalg.det(R) > 0)
    (area, at, spread), (area2, at2, spread2) = old, new
    arms, arms2 = at - a, at2 - b
    far, far2 = np.linalg.norm(arms, axis=1), np.linalg.norm(arms2, axis=1)
    diag = max(float(far.max()), 1e-9)

    def like(i):
        return np.nonzero((np.abs(area2 - area[i]) <= 1e-4 * area[i] + 1e-3) & (np.abs(far2 - far[i]) < 5 * SAME_MM))[0]

    out = [i for i in range(len(area)) if far[i] > 0.05 * diag]
    matches = {i: like(i) for i in out}
    out.sort(key=lambda i: len(matches[i]))
    pair = next(((i, j) for i in out[:40] for j in out[:40]
                 if i != j and np.linalg.norm(np.cross(arms[i], arms[j])) > 0.05 * far[i] * far[j]), None)
    mirrored = []
    if pair is not None:
        i, j = pair
        F, apart = _frame(arms[i], arms[j]), np.linalg.norm(at[i] - at[j])
        for k in matches[i][:200]:
            for m in matches[j][:200]:
                if abs(np.linalg.norm(at2[k] - at2[m]) - apart) < 10 * SAME_MM:
                    G = _frame(arms2[k], arms2[m])
                    if G is not None:
                        yield G @ F.T
                        mirrored.append(G @ np.diag([1.0, 1.0, -1.0]) @ F.T)
    else:                                                  # every centre on one line, or in one point
        def about(at, spread, area, mid):
            d = at - mid
            whole = spread.sum(axis=0) + sum(w * (v @ v * np.eye(3) - np.outer(v, v)) for w, v in zip(area, d))
            size, way = np.linalg.eigh(whole)
            return whole, way[:, 0] if size[1] - size[0] > size[2] - size[1] else way[:, 2]
        (whole, u), (whole2, w) = about(at, spread, area, a), about(at2, spread2, area2, b)
        found = []
        for w1 in (w, -w):
            v = np.eye(3)[int(np.argmin(np.abs(u) + np.abs(w1)))]
            F, G = _frame(u, v), _frame(w1, v)
            if F is not None and G is not None:
                found.append(G @ F.T)
        corners, corners2 = corners()
        beside = _beside(u, a, whole, spread, area, corners)
        for w1 in (w, -w):
            for turn, mirror in _angles(u, w1, beside, _beside(w1, b, whole2, spread2, area2, corners2)):
                found.append(turn)
                mirrored.append(mirror)
        yield from sorted(found, key=lambda R: -np.trace(R))         # of several that are right, the smallest turn
    yield from (R for R in turns if np.linalg.det(R) < 0)
    yield from mirrored


def rigid_motion(old, new, borne_out=lambda R, t: True):
    """The turn (a 3 x 3 matrix, a mirroring one only where no turn does) and the shift that lay the faces ``old``
    on the faces ``new``, or None when none does. ``borne_out`` has the last word on each."""
    import numpy as np
    if len(old) != len(new) or not old:
        return None
    A, B = _arrays(old), _arrays(new)
    if abs(A[0].sum() - B[0].sum()) > 1e-4 * A[0].sum() or np.abs(np.sort(A[0]) - np.sort(B[0])).max() > 1e-4 * A[0].max() + 1e-3:
        return None
    a, b = (x[0] @ x[1] / x[0].sum() for x in (A, B))
    for R in _tries(A, B, a, b, lambda: (_corners(old), _corners(new))):
        t = b - R @ a
        if _lies_on(A, B, R, t) and borne_out(R, t):
            return R, t
    return None


#: A mirroring is told only where no turn does it (``rigid_motion``): a left for a right.
OTHER_HAND = "it is the other hand: no turning makes one of the other"


def motion_words(R, t) -> str:
    """A turn and a shift in words; "" for none."""
    import numpy as np
    R = np.array(R)
    parts = []
    if np.linalg.det(R) < 0:
        w, v = np.linalg.eigh((R + R.T) / 2)
        n = v[:, 0]                                          # R = I - 2 n n^T turns this one round
        if np.allclose(R, np.eye(3) - 2 * np.outer(n, n), atol=1e-6):
            parts.append(f"mirrored along {_way(_one_way(n))[0].lstrip('+')}")
            R = np.eye(3)
        else:
            parts.append("mirrored along x")
            R = R @ np.diag([-1.0, 1.0, 1.0])
    angle = math.degrees(math.acos(max(-1.0, min(1.0, (np.trace(R) - 1) / 2))))
    if angle > 1e-3:
        if angle > 179.999:
            axis = _one_way(np.linalg.eigh((R + R.T) / 2)[1][:, 2])
        else:
            axis = np.array([R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]]) / (2 * math.sin(math.radians(angle)))
            if tuple(_one_way(axis)) != tuple(axis):
                axis, angle = -axis, -angle
        parts.append(f"turned {_n(angle)} deg about {_way(axis)[0].lstrip('+')}")
    if math.dist(t, (0, 0, 0)) >= SAME_MM:
        parts.append(f"moved by ({', '.join(_n(x) for x in t)})")
    return ", then ".join(parts)


# --- the whole ------------------------------------------------------------------------------------------

def face_changes(original, candidate) -> Dict[str, Any]:
    """What of ``original``'s faces moved, grew, went or came in ``candidate`` (both build123d shapes): ``same_part``
    with the ``motion`` when it is the same part laid otherwise, else ``changes``, a sentence for each."""
    old, new = read_faces(original), read_faces(candidate)
    if max(len(old), len(new)) > MAX_FACES:
        return {"note": f"{max(len(old), len(new))} faces: not set beside each other one by one"}
    from maceff_agentcad.extent import volume_of
    was, now = volume_of(original), volume_of(candidate)
    # a hollow and a body of its shape have the same faces: the number of bodies tells them apart. The kernel's volume
    # of one free-form part, turned, differs by as much as a small hollow, so it is asked roughly
    alike = len(original.solids()) == len(candidate.solids()) and abs(now - was) <= 1e-2 * max(abs(was), abs(now)) + 1e-3
    sides = _sides(candidate) if alike else []
    moved = rigid_motion(old, new, lambda R, t: _edges_lie_on(original, sides, R, t)) if alike else None
    if moved is not None:
        import numpy as np
        return {"same_part": True, "motion": motion_words(*moved), "other_hand": bool(np.linalg.det(moved[0]) < 0), "changes": []}
    said: List[Dict[str, Any]] = []
    for kind, need, same, cost in (("cylinder", "axis", _same_round, _round_cost), ("plane", "normal", _same_flat, _flat_cost)):
        each, each2 = [f for f in old if need in f], [f for f in new if need in f]
        gone, came = _leftover(_joined(each, same), _joined(each2, same), same)
        gone, came = gone + _elsewhere(each, each2, same), came + _elsewhere(each2, each, same)
        pairs, gone, came = _paired(gone, came, lambda f, g: None if same(f, g) else cost(f, g))
        far, gone, came = _far(gone, came)
        pairs += far
        for f, g in pairs:
            said.append({"kind": kind, "what": "changed", "area": max(f["area"], g["area"]), "sentence": _pair_words(f, g),
                         **(_alike(f, g) if kind == "cylinder" else {})})
        for word, rest in (("gone", gone), ("new", came)):
            said += _rest_words(kind, rest, word)
    said += _other_words(old, new)
    if not said:                                # a gap filled between two posts: every plane is still there
        said.append({"kind": "plane", "what": "changed", "area": 0.0,
                     "sentence": "no side moved, came or went, but some are larger, smaller or joined"})
    return {"same_part": False, "changes": said}


def _shared_way(group) -> str:
    """Which way sides that moved alike went: a pattern shifted, or one that spread."""
    ways = {c.get("way") for c in group}
    return "" if None in ways else f" towards {ways.pop()}" if len(ways) == 1 else ", not all one way"


def short_lines(found: Dict[str, Any], shown: int = 8) -> List[str]:
    """The sentences of ``face_changes`` for a report, round sides that changed alike as one: the first ``shown``, and
    how many more there are."""
    if found.get("note"):
        return [found["note"]]
    if found.get("same_part"):
        return [f"the same part, {found['motion']}" + (f"; {OTHER_HAND}" if found.get("other_hand") else "")] if found["motion"] else []
    groups: Dict[Any, List[Dict[str, Any]]] = {}
    for n, c in enumerate(found.get("changes", [])):
        groups.setdefault((c["alike"], c["end"]) if "alike" in c else n, []).append(c)
    said = [g[0]["sentence"] if len(g) == 1 else
            f"{len(g)} x {g[0]['alike']}{g[0]['end']}{_shared_way(g)}, at " + "; ".join(sorted(c["place"] for c in g)[:4])
            + (f"; and {len(g) - 4} more" if len(g) > 4 else "") for g in groups.values()]
    return said[:shown] + ([f"and {len(said) - shown} more"] if len(said) > shown else [])


#: The measures set beside each other, with the unit each is told in.
_COUNTS = (("solids", "solids"), ("through_holes", "through holes"), ("faces", "faces"))


def facts(part) -> Dict[str, Any]:
    """Volume, box and counts of a part: a build123d shape, or the path of an STL."""
    if not hasattr(part, "wrapped"):
        from maceff_agentcad.meshmeasure import measure_stl
        md = measure_stl(part)
        return {k: md[k] for k in ("volume", "bbox_min", "bbox_size", "counts") if k in md}
    from maceff_agentcad.engines.build123d_worker import _through_holes
    from maceff_agentcad.extent import part_box, volume_of
    low, size, _ = part_box(part)
    return {"volume": volume_of(part), "bbox_min": list(low), "bbox_size": list(size),
            "counts": {"solids": len(part.solids()), "faces": len(part.faces()), "through_holes": _through_holes(part)}}


#: What one length is of another when a unit was lost on the way.
_UNITS = {1000.0: "metres and millimetres", 25.4: "inches and millimetres", 10.0: "centimetres and millimetres"}


def _unit_words(a: Dict[str, Any], b: Dict[str, Any]) -> str:
    """``; every side 1/1000 of what it was: ...`` when all three sides grew or shrank by the ratio of two units."""
    pairs = list(zip(a["bbox_size"], b["bbox_size"]))
    if not all(x > 0 and y > 0 for x, y in pairs):
        return ""
    ratios = [y / x for x, y in pairs]
    for unit, names in _UNITS.items():
        for factor, said in ((unit, f"{unit:g} times"), (1 / unit, f"1/{unit:g} of")):
            if all(abs(r / factor - 1) < 1e-3 for r in ratios):
                return f"; every side is {said} what it was: were {names} mixed up?"
    return ""


def fact_lines(a: Dict[str, Any], b: Dict[str, Any], exact: bool = True) -> List[str]:
    """The measures that differ, original first. Between meshes the faces are triangles, and not counted."""
    out = []
    if "volume" in a and "volume" in b:
        was, now = a["volume"], b["volume"]
        if abs(now - was) > 1e-6 * max(abs(was), abs(now)):
            by = f" ({100 * (now - was) / was:+.3g} %)" if was else ""
            out.append(f"volume {was:.7g} -> {now:.7g} mm^3{by}")
    if "bbox_size" in a and "bbox_size" in b:
        size = [" x ".join(_n(x) for x in m["bbox_size"]) for m in (a, b)]
        low = ["(" + ", ".join(_n(x) for x in m["bbox_min"]) + ")" for m in (a, b)]
        if max(abs(x - y) for x, y in zip(a["bbox_size"], b["bbox_size"])) >= SAME_MM:
            out.append(f"box {size[0]} -> {size[1]} mm" + _unit_words(a, b))
        elif max(abs(x - y) for x, y in zip(a["bbox_min"], b["bbox_min"])) >= SAME_MM:
            out.append(f"box {size[0]} mm, its low corner {low[0]} -> {low[1]}")
    for key, name in _COUNTS:
        was, now = ((m.get("counts") or {}).get(key) for m in (a, b))
        if was is not None and now is not None and was != now and (exact or key != "faces"):
            out.append(f"{name} {was} -> {now}")
    return out
