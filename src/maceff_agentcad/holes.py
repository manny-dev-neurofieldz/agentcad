"""The holes of an exact part, in words: how wide, through or blind, how deep, and in what steps.

A list of cylinders gives radii and axes, and leaves the reader to find out which of them are holes and which of
those go through. Here the hollow round faces on one axis that meet end to end are taken as one hole, with its
steps in order (a counterbore, a countersink, a drill's point); points just past each end say whether that end is
open, closed, or open in part; two half-round ends that face each other are a slot. Holes that differ in their place alone are told together.
"""

import math
from functools import cache, partial
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from maceff_agentcad.changes import MAX_FACES, SAME_DIR, SAME_MM, _along, _dot, _n, _named, _one_way, _parallel, _way

#: How far past the end of a hole (mm) material is asked for: more than the kernel's tolerance, less than a wall.
PAST_END = 0.01
#: Places along each direction of a face where its reach along the axis and its distance from the axis are read.
_GRID = 9
#: The part of a full turn from which a hollow cylinder is a hole with its side open: more than a slot's round end.
MOSTLY = 0.55
#: The thickest layer (mm) between a hole and its pocket that is taken for one printed as a bridge, to be drilled through.
BRIDGE_MM = 0.6
#: The part of its length from corner to corner that a six-sided pocket's side has at least, its corners rounded.
SIDE_LEAST = 0.4
#: How far over a face (mm) material beside a hole is looked for: at a wall's foot, and just under the tops of the heads and
#: nuts of M2 to M8, which are 1.6 to 8 high.
WALL_AT_MM = (0.1, 1.5, 1.9, 2.3, 2.9, 3.9, 4.6, 4.9, 5.9, 6.7, 7.9)
#: At how many depths of a hole the material round it is measured.
_SHELL_AT = 15
#: A face this square to a hole lies across it, as the slope round its mouth does (the cosine of 46 degrees, so that a chamfer
#: of 45 is one for certain); a flat one squarer than the second number is level, a step and not a slope.
_SLOPES, _LEVEL = math.cos(math.radians(46)), 0.9998
#: In how many directions round a hole a wall is looked for.
_ROUND_ABOUT = 96
#: How many lines across a hole are sent through it where something stands in it.
_LINES = 41
#: How far apart (mm) the places are at which a pocket is asked for something standing in it: less than the thinnest wall a
#: nozzle of 0.4 prints. In a step wider than a head of M8 they are a part of its radius apart.
_APART_MM, _APART = 0.25, 1 / 40
#: The surfaces a round hole is made of.
_ROUND = ("cylinder", "cone", "sphere", "torus")


def _axis_of(kind: str, surface) -> Tuple[Tuple[float, ...], Optional[Tuple[float, ...]]]:
    """A round surface's place and direction; a ball has no direction of its own."""
    if kind == "sphere":
        p = surface.Sphere().Location()
        return (p.X(), p.Y(), p.Z()), None
    axis = {"cylinder": surface.Cylinder, "cone": surface.Cone, "torus": surface.Torus}[kind]().Axis()
    p, d = axis.Location(), axis.Direction()
    return (p.X(), p.Y(), p.Z()), _one_way((d.X(), d.Y(), d.Z()))


def _round_faces(solid) -> List[Dict[str, Any]]:
    """The cylinders, cones, balls and roundings of a solid, with the points they are read from."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepTools import BRepTools
    out = []
    for f in solid.faces():
        kind = str(f.geom_type).split(".")[-1].lower()
        if kind not in _ROUND:
            continue
        surface = BRepAdaptor_Surface(f.wrapped)
        place, d = _axis_of(kind, surface)
        u0, u1, v0, v1 = BRepTools.UVBounds_s(f.wrapped)
        points = []
        for i in range(_GRID):
            for j in range(_GRID):
                p = surface.Value(u0 + (u1 - u0) * i / (_GRID - 1), v0 + (v1 - v0) * j / (_GRID - 1))
                points.append((p.X(), p.Y(), p.Z()))
        middle = f.position_at(0.5, 0.5)
        normal = f.normal_at(middle)
        out.append({"kind": kind, "place": place, "axis": d, "points": points, "turn": abs(u1 - u0),
                    "middle": (middle.X, middle.Y, middle.Z), "normal": (normal.X, normal.Y, normal.Z)})
    return out


def _off_axis(p, foot, d) -> Tuple[float, ...]:
    return tuple(a - b for a, b in zip(p, _along(foot, d, _dot(p, d))))


def _on_axis(f: Dict[str, Any], foot, d) -> Optional[Dict[str, Any]]:
    """A round face as a piece of the hole on this axis: from where to where, how wide at each end, how far round."""
    if f["axis"] is not None and not _parallel(f["axis"], d):
        return None
    if math.hypot(*_off_axis(f["place"], foot, d)) >= SAME_MM:
        return None
    along = [(_dot(p, d), math.hypot(*_off_axis(p, foot, d))) for p in f["points"]]
    low, high = min(t for t, _ in along), max(t for t, _ in along)
    if high - low < SAME_MM:
        return None
    return {"kind": f["kind"], "low": low, "high": high, "turn": f["turn"],
            "r_low": max(r for t, r in along if t - low < SAME_MM), "r_high": max(r for t, r in along if high - t < SAME_MM),
            "hollow": _dot(f["normal"], _off_axis(f["middle"], foot, d)) < 0, "bulge": _off_axis(f["middle"], foot, d)}


def _axes(faces) -> List[Tuple[Tuple[float, ...], Tuple[float, ...]]]:
    """Each axis a cylinder or a cone turns about, once: the point of it nearest the origin, and its direction."""
    out: List[Tuple[Tuple[float, ...], Tuple[float, ...]]] = []
    for f in faces:
        if f["kind"] in ("cylinder", "cone"):
            d = f["axis"]
            foot = _off_axis(f["place"], (0.0, 0.0, 0.0), d)
            if not any(_parallel(d, e) and math.dist(foot, g) < SAME_MM for g, e in out):
                out.append((foot, d))
    return out


def _whole_pieces(pieces: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Faces of one surface as one piece, where together they go all the way round, or a cylinder's most of it."""
    groups: List[List[Dict[str, Any]]] = []
    for p in sorted(pieces, key=lambda p: p["low"]):
        for g in groups:
            if g[0]["kind"] == p["kind"] and p["low"] <= max(q["high"] for q in g) + SAME_MM and (
                    all(abs(p[k] - g[0][k]) < SAME_MM for k in ("low", "high", "r_low", "r_high"))
                    or p["kind"] == "cylinder" and abs(p["r_low"] - g[0]["r_low"]) < SAME_MM):
                g.append(p)
                break
        else:
            groups.append([p])
    out = []
    for g in groups:
        low, high = min(p["low"] for p in g), max(p["high"] for p in g)
        turn = sum(p["turn"] * (p["high"] - p["low"]) for p in g) / (high - low)
        whole = turn >= 2 * math.pi - 0.02
        if whole or g[0]["kind"] == "cylinder" and g[0]["hollow"] and turn >= MOSTLY * 2 * math.pi:
            first, last = min(g, key=lambda p: p["low"]), max(g, key=lambda p: p["high"])
            out.append({"kind": g[0]["kind"], "low": low, "high": high, "r_low": first["r_low"], "r_high": last["r_high"],
                        "turn": 2 * math.pi if whole else turn})
    return sorted(out, key=lambda p: (p["low"], p["high"]))


def _chains(pieces: Sequence[Dict[str, Any]]) -> List[List[Dict[str, Any]]]:
    """Pieces that meet end to end. Where more than one could follow, those whose widths are nearest belong together, the
    same from either side. Another piece that lies over the same stretch of the axis, a ball in a ring of roundings, parts
    none."""
    after: Dict[int, int] = {}
    for _, i, k in sorted((round(abs(p["r_high"] - q["r_low"]), 6), i, k) for i, p in enumerate(pieces) for k, q in enumerate(pieces)
                          if i != k and abs(p["high"] - q["low"]) < SAME_MM):
        if i not in after and k not in after.values():
            after[i] = k
    out = []
    for i in sorted(set(range(len(pieces))) - set(after.values()), key=lambda i: pieces[i]["low"]):
        chain = [pieces[i]]
        while i in after:
            i = after[i]
            chain.append(pieces[i])
        out.append(chain)
    return out


class _Material:
    """A solid asked many times whether a place lies in it: made ready once, which is most of the work of asking."""

    def __init__(self, solid):
        from OCP.BRepClass3d import BRepClass3d_SolidClassifier
        from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
        self._ask = BRepClass3d_SolidClassifier(solid.wrapped)
        self._line = IntCurvesFace_ShapeIntersector()
        self._line.Load(solid.wrapped, 1e-6)

    def is_inside(self, p, tolerance: float) -> bool:
        from OCP.gp import gp_Pnt
        from OCP.TopAbs import TopAbs_State
        self._ask.Perform(gp_Pnt(*p), tolerance)
        return self._ask.State() == TopAbs_State.TopAbs_IN or self._ask.IsOnAFace()

    def is_open(self, p, way) -> bool:
        """Whether nothing of the solid lies in a direction from a place outside it."""
        return self.reach(p, way) is None

    def reach(self, p, way) -> Optional[float]:
        """How far it is in a direction from a place outside the solid to the first of it; None where nothing is."""
        from OCP.gp import gp_Dir, gp_Lin, gp_Pnt
        self._line.Perform(gp_Lin(gp_Pnt(*p), gp_Dir(*way)), 0.0, 1e6)
        return min((self._line.WParameter(i) for i in range(1, self._line.NbPnt() + 1)), default=None)

    def meets(self, p, way, d) -> Tuple[float, float, bool]:
        """How far it is in a direction to the first of the solid, infinite where nothing is, how square the surface there
        stands to the direction ``d``, 1 for a floor and 0 for a wall along it, and whether it is flat."""
        from OCP.BRepAdaptor import BRepAdaptor_Surface
        from OCP.GeomAbs import GeomAbs_SurfaceType
        from OCP.gp import gp_Pnt, gp_Vec
        if (far := self.reach(p, way)) is None:
            return math.inf, 0.0, False
        i = min(range(1, self._line.NbPnt() + 1), key=self._line.WParameter)
        at, along_u, along_v = gp_Pnt(), gp_Vec(), gp_Vec()
        face = BRepAdaptor_Surface(self._line.Face(i))
        face.D1(self._line.UParameter(i), self._line.VParameter(i), at, along_u, along_v)
        n = along_u.Crossed(along_v)
        square = abs(_dot((n.X(), n.Y(), n.Z()), d)) / n.Magnitude() if n.Magnitude() > 1e-12 else 0.0
        return far, square, face.GetType() == GeomAbs_SurfaceType.GeomAbs_Plane


def _inside(solid, p) -> bool:
    return bool(solid.is_inside(tuple(float(x) for x in p), 1e-5))


def _ends(solid, d, low: Sequence, high: Sequence) -> List[Optional[bool]]:
    """Whether the lower and the upper end of a hole are open, asked just past the places given on each; None for an
    end that is open in part (a floor that breaks into a cavity, a step beside its hole)."""
    out: List[Optional[bool]] = []
    for places, past in ((low, -PAST_END), (high, PAST_END)):
        shut = [_inside(solid, _along(p, d, past)) for p in places]
        out.append(None if any(shut) and not all(shut) else not shut[0])
    return out


def _over_the_end(foot, d, t: float, radius: float, places: int = 8) -> List[Tuple[float, ...]]:
    """The middle of a hole's end and eight places near its rim, or as many as asked for."""
    middle = _along(foot, d, t)
    side = min(((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)), key=lambda a: abs(_dot(a, d)))
    u = _off_axis(side, (0.0, 0.0, 0.0), d)
    u = tuple(x / math.hypot(*u) for x in u)
    v = (d[1] * u[2] - d[2] * u[1], d[2] * u[0] - d[0] * u[2], d[0] * u[1] - d[1] * u[0])
    return [middle] + [tuple(m + 0.8 * radius * (math.cos(a) * x + math.sin(a) * y) for m, x, y in zip(middle, u, v))
                       for a in (2 * math.pi * k / places for k in range(places))]


def _slots(solid, d, halves) -> List[Dict[str, Any]]:
    """Two half-round hollow ends of one radius that face each other, with nothing between them and straight sides beside
    them: two lobes of a star-shaped opening face each other too, but widen from their ends on."""
    offers = []
    for i, a in enumerate(halves):
        for j in range(i + 1, len(halves)):
            b = halves[j]
            across = [y - x for x, y in zip(a["foot"], b["foot"])]
            apart = math.hypot(*across)
            if apart < SAME_MM or any(abs(a[k] - b[k]) >= SAME_MM for k in ("low", "high", "r_low")):
                continue
            way = [x / apart for x in across]
            # each end bulges away from the other
            if _dot(a["bulge"], way) > -a["r_low"] * (1 - SAME_DIR) or _dot(b["bulge"], way) < b["r_low"] * (1 - SAME_DIR):
                continue
            offers.append((apart, i, j, way))
    out, used = [], set()
    for apart, i, j, way in sorted(offers):
        a, b = halves[i], halves[j]
        foot = tuple((x + y) / 2 for x, y in zip(a["foot"], b["foot"]))
        half = (a["low"] + a["high"]) / 2
        if used & {i, j} or any(_inside(solid, [x + s * apart * w for x, w in zip(_along(foot, d, half), way)])
                                for s in (-0.4, -0.2, 0.0, 0.2, 0.4)):
            continue
        side, wide = (d[1] * way[2] - d[2] * way[1], d[2] * way[0] - d[0] * way[2], d[0] * way[1] - d[1] * way[0]), a["r_low"] + 2 * SAME_MM
        if not all(any(_inside(solid, [x + e * s * apart * w + k * wide * n for x, w, n in zip(_along(foot, d, half), way, side)]) for s in (0.4, 0.3, 0.2))
                   for e in (1, -1) for k in (1, -1)):       # somewhere near each end: another cut may cross it
            continue
        used |= {i, j}
        out.append({"what": "slot", "foot": foot, "axis": d, "low": a["low"], "high": a["high"], "width": 2 * a["r_low"],
                    "length": apart + 2 * a["r_low"], "way": _one_way(way),
                    "open": _ends(solid, d, *([_along(_along(foot, way, s * apart), d, t) for s in (0.0, -0.5, -0.25, 0.25, 0.5)]
                                              for t in (a["low"], a["high"]))),
                    "steps": []})
    return out


def _flat_faces(solid) -> List[Dict[str, Any]]:
    """The plane faces of a solid: a point, the way out of the material, and the corners."""
    out = []
    for f in solid.faces():
        if str(f.geom_type).split(".")[-1].lower() == "plane":
            p, n = f.center(), f.normal_at()
            out.append({"place": (p.X, p.Y, p.Z), "normal": (n.X, n.Y, n.Z), "corners": [(v.X, v.Y, v.Z) for v in f.vertices()]})
    return out


def hexagons(flat: Sequence[Mapping[str, Any]], foot, d) -> List[Dict[str, Any]]:
    """The six-sided pockets round an axis, a nut's: six faces along it that look at it from one distance, 60 degrees apart.
    Each with where it begins and ends along the axis, a broken edge at its mouth included, and its width across the flats."""
    groups: List[List[Dict[str, Any]]] = []
    for f in flat:
        away = -_dot([a - b for a, b in zip(f["place"], foot)], f["normal"])
        if away < SAME_MM or abs(_dot(f["normal"], d)) > 1e-4 or not f["corners"]:
            continue
        if math.hypot(*_off_axis(f["place"], foot, d)) > 1.1 * away:
            continue                               # a neighbour's side, in line with this one's
        n = f["normal"]
        w = (d[1] * n[2] - d[2] * n[1], d[2] * n[0] - d[0] * n[2], d[0] * n[1] - d[1] * n[0])
        beside = [_dot(c, w) for c in f["corners"]]
        if max(beside) - min(beside) < SIDE_LEAST * 2 * away / math.sqrt(3):
            continue                               # too short: the far side of a neighbour, one of six round this axis
        along = [_dot(c, d) for c in f["corners"]]
        at = _dot(foot, w)
        side = {"away": away, "low": min(along), "high": max(along), "normal": f["normal"], "half": min(max(beside) - at, at - min(beside))}
        for g in groups:
            if all(abs(side[k] - g[0][k]) < SAME_MM for k in ("away", "low", "high")):
                g.append(side)
                break
        else:
            groups.append([side])
    want = [-1.0, -0.5, -0.5, 0.5, 0.5, 1.0]                     # the cosines of 0, 60, ... 300 degrees
    out = []
    for g in groups:
        if len(g) != 6 or any(abs(x - y) >= 1e-3 for x, y in zip(sorted(_dot(g[0]["normal"], s["normal"]) for s in g), want)):
            continue
        low, high, away = g[0]["low"], g[0]["high"], g[0]["away"]
        for f in flat:                             # the slope from a side to the face around
            if not 0.05 < abs(_dot(f["normal"], d)) < 0.99 or any(math.hypot(*_off_axis(c, foot, d)) > 2 * away for c in f["corners"]):
                continue
            along = [_dot(c, d) for c in f["corners"]]
            if abs(min(along) - g[0]["high"]) < SAME_MM:
                high = max(high, *along)
            elif abs(max(along) - g[0]["low"]) < SAME_MM:
                low = min(low, *along)
        out.append({"low": low, "high": high, "flats": 2 * away, "normal": g[0]["normal"], "reach": math.hypot(away, min(s["half"] for s in g))})
    return out


def _clear_six(solid: _Material, foot, d, n, low: float, high: float, flats: float, reach: float) -> Optional[float]:
    """Half the width across the flats of the widest nut, standing as its pocket does (``n``, the way out of one of its sides),
    that nothing in the pocket is in the way of; None where nothing stands in it. Lines along the axis are sent through it
    at places ``_APART_MM`` apart. Further out than ``reach`` the pocket's corners may be rounded, and nothing is asked there."""
    low, high, most = low + PAST_END, high - PAST_END, flats / 2
    if high <= low:
        return None
    w = (d[1] * n[2] - d[2] * n[1], d[2] * n[0] - d[0] * n[2], d[0] * n[1] - d[1] * n[0])
    middle, slope = _along(foot, d, low), 1 / math.sqrt(3)

    def met(half: float, places: Sequence[Tuple[float, float]]) -> List[Tuple[float, float]]:
        """Those of some places, given on a six-sided ring of half width 1, at which something stands."""
        at = ((q, tuple(m + half * (q[0] * x + q[1] * y) for m, x, y in zip(middle, n, w))) for q in places if half * math.hypot(*q) < 0.97 * reach)
        return [q for q, p in at if _inside(solid, p) or (far := solid.reach(p, d)) is not None and far < high - low]
    before = 0.0
    for half in _rings(0.97 * most, max(_APART_MM, _APART * most))[1:]:
        many = max(1, math.ceil(2 * slope * half / max(_APART_MM, _APART * most)))
        side = [(1.0, slope * (2 * k / many - 1)) for k in range(many)]
        turns = [(math.cos(math.radians(60 * k)), math.sin(math.radians(60 * k))) for k in range(6)]
        if places := met(half, [(x * c - y * s, x * s + y * c) for c, s in turns for x, y in side]):
            free, full = before, half
            for _ in range(6):
                mid = (free + full) / 2
                free, full = (free, mid) if met(mid, places) else (mid, full)
            return free
        before = half
    return None


def _in_line(a, b) -> bool:
    """Whether two six-sided steps of one axis stand corner behind corner, by a side's direction of each."""
    turned = math.degrees(math.acos(max(-1.0, min(1.0, _dot(a, b))))) % 60
    return min(turned, 60 - turned) < 1.0


def _way_out(solid, foot, d, pocket: Mapping[str, Any], above: bool, rounds, others) -> Dict[str, Any]:
    """A six-sided pocket with what lies between it and the outside, away from its hole: ``mouth``, where that ends along
    the axis, and ``way``, the narrowest width on it for the corners of what goes in (a six-sided step in line with the
    pocket has room for them in its own corners; 0 where material closes it, None where nothing is in the way)."""
    t, half, widths = pocket["high"] if above else pocket["low"], pocket["flats"] / 2, []
    steps = [(p["low"], p["high"], min(p["r_low"], p["r_high"]), 1.0) for p in rounds]
    steps += [(x["low"], x["high"], x["flats"] / 2, 1 / math.cos(math.pi / 6) if _in_line(x["normal"], pocket["normal"]) else 1.0)
              for x in others if x is not pocket]
    while True:
        nxt = next((s for s in steps if abs((s[0] if above else s[1]) - t) < SAME_MM), None)
        if nxt is None:
            break
        steps.remove(nxt)
        t, half = nxt[1] if above else nxt[0], nxt[2]
        widths.append(2 * half * nxt[3])
    rim = _over_the_end(foot, d, t + (PAST_END if above else -PAST_END), half)[1:]
    if all(_inside(solid, p) for p in rim):
        widths.append(0.0)
    way, floor, far = min(widths, default=None), pocket["low"] if above else pocket["high"], pocket["high"] if above else pocket["low"]
    if way is None or way > pocket["flats"] / math.cos(math.pi / 6) - SAME_MM:
        far = t                                    # as wide as the pocket all the way out: what stands there is in the way too
    clear = _clear_six(solid, foot, d, pocket["normal"], min(floor, far), max(floor, far), pocket["flats"], pocket["reach"])
    return {**pocket, "mouth": t, "floor": floor, "way": way, "clear": clear}


def _parted(solid, foot, d, hole: Tuple[float, float], pocket: Tuple[float, float]) -> Optional[Tuple[bool, float]]:
    """Whether a pocket begins where a hole ends, or behind a thin layer: on which side (True: further along the axis)
    and how much material lies between on the axis (0 where they meet, or where the layer leaves the axis open)."""
    for above, gap, middle in ((True, pocket[0] - hole[1], (pocket[0] + hole[1]) / 2), (False, hole[0] - pocket[1], (hole[0] + pocket[1]) / 2)):
        if abs(gap) < SAME_MM:
            return above, 0.0
        if 0 < gap <= BRIDGE_MM + 1e-6:
            return above, gap if _inside(solid, _along(foot, d, middle)) else 0.0
    return None


def nut_slots(solid: _Material, flat: Sequence[Mapping[str, Any]], foot, d, hole: Tuple[float, float], six) -> List[Dict[str, Any]]:
    """The slots at a hole's ends that a nut is pushed into from the side: two walls along the axis that face each other
    at one distance from it, open to the outside at one end or both. ``width`` between the walls, ``low`` and ``high``
    along the axis, ``room``, the widest nut (across its flats) that sits on the axis with two flats along the walls,
    ``from``, the open ends, and ``roof``, whether material lies over it, away from the hole."""
    walls = []
    for f in flat:
        away = -_dot([a - b for a, b in zip(f["place"], foot)], f["normal"])
        if away < SAME_MM or abs(_dot(f["normal"], d)) > 1e-4 or not f["corners"]:
            continue
        n = f["normal"]
        w = (d[1] * n[2] - d[2] * n[1], d[2] * n[0] - d[0] * n[2], d[0] * n[1] - d[1] * n[0])
        beside = [_dot([a - b for a, b in zip(c, foot)], w) for c in f["corners"]]
        if min(beside) < SAME_MM and max(beside) > -SAME_MM:       # one that begins at the axis, at a round end, counts
            along = [_dot(c, d) for c in f["corners"]]
            walls.append({"away": away, "low": min(along), "high": max(along), "normal": n, "way": w, "from": min(beside), "to": max(beside)})
    out = []
    for i, a in enumerate(walls):
        b = next((b for b in walls[i + 1:] if _dot(a["normal"], b["normal"]) < -1 + 1e-6
                  and all(abs(a[k] - b[k]) < SAME_MM for k in ("away", "low", "high"))), None)
        met = b and _parted(solid, foot, d, hole, (a["low"], a["high"]))
        if not met or any(abs(x["low"] - a["low"]) < SAME_MM for x in six):
            continue
        above, skin = met
        low, high, half, n, w = a["low"], a["high"], a["away"], a["normal"], a["way"]

        def at(t, s, e):
            return tuple(p + s * x + e * y for p, x, y in zip(_along(foot, d, t), w, n))

        def sits(flats):
            r, e = flats / math.sqrt(3), flats / 2
            ring = [(r, 0.0), (r / 2, e), (-r / 2, e), (-r, 0.0), (-r / 2, -e), (r / 2, -e)]
            ring += [((p[0] + q[0]) / 2, (p[1] + q[1]) / 2) for p, q in zip(ring, ring[1:] + ring[:1])]
            return not any(_inside(solid, at((low + high) / 2, 0.999 * s, 0.999 * u)) for s, u in ring)

        over = high + PAST_END if above else low - PAST_END
        roof = all(_inside(solid, at(over, 0.0, e)) for e in (-0.95 * half, 0.95 * half))
        # how far the slot goes each way from the axis: to where the last of its walls ends; the other wall runs the other way
        long = {1.0: max(a["to"], -b["from"]), -1.0: max(-a["from"], b["to"])}
        cells = max(2, math.ceil(1.94 * half / _APART_MM))
        many = max(2, math.ceil((high - low - 2 * PAST_END) / _APART_MM))
        rows = [low + PAST_END + (high - low - 2 * PAST_END) * k / many for k in range(many + 1)]

        def blocked(s, t, k) -> bool:
            """Whether something stands before the nut at one place of the slot's width and height: in the slot, or so near
            before its mouth that the nut can't be put there."""
            p = at(t, s * PAST_END, 0.97 * half * (2 * k / cells - 1))
            return _inside(solid, p) or (far := solid.reach(p, [s * x for x in w])) is not None and far < long[s] + 2 * half

        def opens(s) -> bool:
            """Whether the slot is open on this side. What stands in a slot under a roof leaves a part of it open, and ``free``
            tells it; what closes all of it is the part's own wall. Without a roof the nut comes from there, and the
            end has to be open whole."""
            if roof:
                return any(not blocked(s, t, k) for t in rows for k in range(cells + 1))
            return all(not _inside(solid, p := at(t, s * (long[s] + PAST_END), e)) and solid.is_open(p, [s * x for x in w])
                       for t in (low + 0.02 * (high - low), high - 0.02 * (high - low)) for e in (-0.98 * half, 0.0, 0.98 * half))
        sides = [s for s in (1.0, -1.0) if opens(s)]
        if not sides:
            continue
        least, most = 0.0, 2 * half
        if not sits(most):
            while most - least > 1e-3:
                mid = (least + most) / 2
                least, most = (mid, most) if sits(mid) else (least, mid)

        def free(s) -> float:
            """The height that is left for what is pushed in from this side, over the whole width of the slot."""
            def shut(t):
                return any(blocked(s, t, k) for k in range(cells + 1))
            closed = [shut(t) for t in rows]
            if not any(closed):
                return high - low
            best, k = 0.0, 0
            while k < len(rows):
                if closed[k]:
                    k += 1
                    continue
                last = k
                while last + 1 < len(rows) and not closed[last + 1]:
                    last += 1
                ends = []
                for row, past, edge in ((k, k - 1, low), (last, last + 1, high)):
                    if not 0 <= past < len(rows):
                        ends.append(edge)
                        continue
                    good, bad = rows[row], rows[past]
                    for _ in range(10):
                        mid = (good + bad) / 2
                        good, bad = (good, mid) if shut(mid) else (mid, bad)
                    ends.append(good)
                best, k = max(best, ends[1] - ends[0]), last + 1
            return best
        left = {s: free(s) if roof else high - low for s in sides}
        sides = [s for s in sides if left[s] > 0.0] or sides         # closed on one side, it is a slot from the other
        out.append({"width": 2 * half, "low": low, "high": high, "room": most, "from": [tuple(s * x for x in w) for s in sides], "skin": skin, "roof": roof,
                    "clear": _clear_six(solid, foot, d, n, low, high, most, math.inf), "free": max(left.values())})
    return out


def _behind(solid, foot, d, holes: Sequence[Dict[str, Any]]) -> None:
    """To each hole of an axis, the wider ones that begin behind a thin layer: a head's pocket over a printed bridge."""
    def widths(h):
        r = [min(p["r_low"], p["r_high"]) for p in h["steps"] if p["kind"] == "cylinder"]
        return min(r), max(r)
    for h in holes:
        for k in holes:
            met = h is not k and _parted(solid, foot, d, (h["low"], h["high"]), (k["low"], k["high"]))
            if met and widths(k)[0] > widths(h)[0] - SAME_MM and widths(k)[1] > widths(h)[1] + SAME_MM:
                h["behind"].append({"above": met[0], "skin": met[1], "hole": k})


def _rings(out_to: float, apart: float) -> List[float]:
    """Radii from the middle of a hole to the last, no further apart than asked."""
    many = max(1, math.ceil(out_to / apart))
    return [out_to * k / many for k in range(many + 1)]


def _ring(radius: float, apart: float) -> List[Tuple[float, float]]:
    """Places round a ring, no further apart than asked."""
    many = max(1, math.ceil(2 * math.pi * radius / apart))
    return [(radius * math.cos(2 * math.pi * k / many), radius * math.sin(2 * math.pi * k / many)) for k in range(many)]


def _rod(solid: _Material, hole: Mapping[str, Any]) -> Optional[float]:
    """The widest straight rod that goes through a hole with something standing in it, a bar, a pin or a neighbour's post;
    None where nothing does. The wall tells how wide a hole was drilled, and a later feature may fill it again. Lines along
    the axis are sent through: close together to see whether anything is there, and then ``_LINES`` across, so that the width
    is good to about a fortieth of the hole's. The last of a blind hole is left out, where a floor may slope. A countersink at its end
    belongs to the way through, a drill's point doesn't; where the hole's own steps are narrower than its straight ones,
    that width is the rod's (``neck``)."""
    import numpy as np
    round_ones = [p for p in hole["steps"] if p["kind"] == "cylinder"]
    r, d = min(p["r_low"] for p in round_ones), hole["axis"]
    wide = [p for p in hole["steps"] if p["kind"] != "sphere" and min(p["r_low"], p["r_high"]) > r - SAME_MM]
    low, high = wide[0]["low"] + PAST_END, wide[-1]["high"] - PAST_END
    floor = min(2 * r, (high - low) / 2)
    low, high = low + (floor if hole["open"][0] is False else 0.0), high - (floor if hole["open"][1] is False else 0.0)
    if high <= low:
        return None
    middle, *ring = _over_the_end(hole["foot"], d, low, 1.0 / 0.8, 64)
    u, v = (np.subtract(ring[k], middle) for k in (0, 16))

    def filled(x: float, y: float) -> bool:
        p = tuple(float(c) for c in np.asarray(middle) + x * u + y * v)
        return _inside(solid, p) or (far := solid.reach(p, d)) is not None and far < high - low
    apart = max(_APART_MM, _APART * r)
    seen = [(x, y) for radius in _rings(0.97 * r, apart) for x, y in _ring(radius, apart) if filled(x, y)]
    if not seen:
        return None
    step = 2 * r / _LINES
    places = np.array([(x, y) for x in (np.arange(_LINES) - _LINES // 2) * step for y in (np.arange(_LINES) - _LINES // 2) * step
                       if math.hypot(x, y) < r - 0.15 * step])
    full = np.array([filled(x, y) for x, y in places])
    met = np.concatenate([places[full], np.array(seen)])              # what is thinner than a step lies between the places
    room = r - np.hypot(*places.T)
    near = np.sqrt(((places[:, None] - met[None]) ** 2).sum(-1)).min(1) - step / 2
    rod = max(0.0, 2 * float(np.minimum(room, near).max()))
    neck = 2 * min(min(p["r_low"], p["r_high"]) for p in hole["steps"] if round_ones[0]["low"] <= p["low"] <= round_ones[-1]["low"])
    if neck < 2 * r - SAME_MM and rod > neck - 2 * step:
        hole["neck"] = neck
        return neck
    return rod


def _clear(solid: _Material, hole: Mapping[str, Any], step: Mapping[str, Any]) -> Optional[float]:
    """How far from a hole's axis the first of something lies that stands in one of its wider steps, a head's pocket or a
    countersink; None where nothing does. Lines along the axis are sent through the step, from its wall where that slopes."""
    d, a, b = hole["axis"], step["r_low"], step["r_high"]
    tall, most = step["high"] - step["low"], max(a, b)

    def met(radius: float, places: Sequence[Tuple[float, float]]) -> List[Tuple[float, float]]:
        """Those of some places round the axis, given on a ring of 1, at which something stands this far from it."""
        part = (radius - min(a, b)) / abs(b - a) if radius > min(a, b) and a != b else 0.0      # the cone's own wall is below that
        low = step["low"] + (part * tall if b > a else 0.0) + PAST_END
        high = step["high"] - (part * tall if a > b else 0.0) - PAST_END
        if high <= low:
            return []
        middle, *ring = _over_the_end(hole["foot"], d, low, radius / 0.8, 4)
        u, v = ([x - y for x, y in zip(ring[k], middle)] for k in (0, 1))
        at = ((place, tuple(m + place[0] * x + place[1] * y for m, x, y in zip(middle, u, v))) for place in places)
        return [place for place, p in at if _inside(solid, p) or (far := solid.reach(p, d)) is not None and far < high - low]
    apart, before = max(_APART_MM, _APART * most), 0.0
    for radius in _rings(0.97 * most, apart)[1:]:
        if places := met(radius, _ring(1.0, apart / radius)):
            free, full = before, radius
            for _ in range(6):
                middle = (free + full) / 2
                free, full = (free, middle) if met(middle, places) else (middle, full)
            return free
        before = radius
    return None


def _stops(solid: _Material, hole: Mapping[str, Any]) -> List[Optional[float]]:
    """Where along its axis the first material lies past each end of a hole, None where nothing does; a thin layer
    before a pocket is taken for drilled through."""
    out: List[Optional[float]] = []
    for end, side in ((hole["low"], -1.0), (hole["high"], 1.0)):
        above = side > 0
        skins = [b["skin"] for b in hole["behind"] if b["above"] is above]
        skins += [x["skin"] for x in (*hole["hexagons"], *hole["nut_slots"]) if (x["low"] >= hole["high"] - SAME_MM) is above]
        start = end + side * (max(skins, default=0.0) + PAST_END)
        p = _along(hole["foot"], hole["axis"], start)
        far = 0.0 if _inside(solid, p) else solid.reach(p, tuple(side * x for x in hole["axis"]))
        out.append(None if far is None else start + side * far if far else end)
    return out


def _in_the_mouth(solid: _Material, p, d, t: float, low: float, high: float) -> bool:
    """Whether a place beside a hole is out of the material because the face the hole opens in slopes: nothing lies between
    it and the hole's end, and a slope is met the other way. A step beside the hole, or a side left open, is no slope."""
    for way, end in ((1.0, high - t), (-1.0, t - low)):
        if solid.meets(p, [way * c for c in d], d)[0] > end - SAME_MM:
            _, square, flat = solid.meets(p, [-way * c for c in d], d)
            if square > _SLOPES and not (flat and square > _LEVEL):
                return True
    return False


def _shell(solid: _Material, foot, d, low: float, high: float, radius: float) -> float:
    """The least material round a hole of this radius between two places on its axis, square to it; infinite where it goes on
    for good, 0 where the hole's side is open. What ends at a face that lies more across the hole than along it isn't
    counted: that is the slope or the chamfer round the hole's mouth, not a wall beside it."""
    least = math.inf
    for k in range(_SHELL_AT):
        t = low + (high - low) * (k + 0.5) / _SHELL_AT
        middle, *rim = _over_the_end(foot, d, t, (radius + PAST_END) / 0.8, _ROUND_ABOUT)
        for p in rim:
            if _inside(solid, p):
                far = solid.reach(p, way := [a - b for a, b in zip(p, middle)])
                if far is not None and far + PAST_END < least and solid.meets(p, way, d)[1] <= _SLOPES:
                    least = far + PAST_END
            elif least > 0 and not _in_the_mouth(solid, p, d, t, low, high):
                least = 0.0
    return least


def _walls(solid: _Material, hole: Mapping[str, Any]) -> List[Optional[Dict[str, Any]]]:
    """The nearest material that stands over the face round each end of a hole: ``away``, how far from the axis at each
    height over the face (``WALL_AT_MM``, those where some is), and
    ``roof``, how far before the face something lies over the room between, None where nothing does. None where no
    material stands there, or where the end isn't open."""
    d, out = hole["axis"], []
    for i, (at, side) in enumerate(((hole["low"], -1.0), (hole["high"], 1.0))):
        away: Dict[float, float] = {}
        for over in WALL_AT_MM if hole["open"][i] is not False else ():
            middle, *rim = _over_the_end(hole["foot"], d, at + side * over, 1.0, _ROUND_ABOUT)
            if not _inside(solid, middle):
                far = [x for p in rim if (x := solid.reach(middle, [a - b for a, b in zip(p, middle)])) is not None]
                away.update({over: min(far)} if far else {})
        if not away:
            out.append(None)
            continue
        mouth = hole["steps"][-1]["r_high"] if i else hole["steps"][0]["r_low"]
        beside = _over_the_end(hole["foot"], d, at + side * PAST_END, (min(away.values()) + mouth) / 2 / 0.8)[1:]
        over_it = [x for p in beside if not _inside(solid, p) and (x := solid.reach(p, [side * c for c in d])) is not None]
        out.append({"away": away, "roof": min(over_it, default=None)})
    return out


def _leans(solid: _Material, hole: Mapping[str, Any]) -> List[Optional[float]]:
    """How many degrees the face round each end of a hole leans from square to it; None where the end isn't open, or where
    what lies round it is no one flat face: a step, an edge near by, a round body."""
    import numpy as np
    d, out = hole["axis"], []
    for i, (at, side) in enumerate(((hole["low"], -1.0), (hole["high"], 1.0))):
        mouth = hole["steps"][-1]["r_high"] if i else hole["steps"][0]["r_low"]
        radius = 1.3 * mouth + 0.2
        ring = _over_the_end(hole["foot"], d, at + side * 2 * radius, radius / 0.8, 16)[1:]
        far = [None if _inside(solid, p) else solid.reach(p, [-side * c for c in d]) for p in ring] if hole["open"][i] is not False else [None]
        if None in far:
            out.append(None)
            continue
        turn = 2 * np.pi * np.arange(16) / 16
        flat = np.column_stack([np.cos(turn), np.sin(turn), np.ones(16)])
        plane = np.linalg.lstsq(flat, np.array(far), rcond=None)[0]
        level = np.abs(flat @ plane - far).max() < 0.02
        out.append(math.degrees(math.atan(math.hypot(plane[0], plane[1]) / radius)) if level else None)
    return out


def _of_solid(solid) -> List[Dict[str, Any]]:
    faces, flat = _round_faces(solid), _flat_faces(solid)
    solid = _Material(solid)
    found, halves = [], []
    for foot, d in _axes(faces):
        pieces = [p for f in faces if (p := _on_axis(f, foot, d))]
        six, rounds, first = hexagons(flat, foot, d), _whole_pieces([p for p in pieces if p["hollow"]]), len(found)
        for hollow in (True, False):
            for chain in _chains(_whole_pieces([p for p in pieces if p["hollow"] is hollow])):
                straight = [p for p in chain if p["kind"] in ("cylinder", "cone")]
                if not straight or not hollow and not any(p["kind"] == "cylinder" for p in chain):
                    continue                       # a dimple or a ball, or a cone standing by itself
                low, high = chain[0]["low"], chain[-1]["high"]
                what = "hole" if hollow else "round"
                if hollow and all(_inside(solid, _along(foot, d, p["low"] + (p["high"] - p["low"]) * k)) for p in straight for k in (0.1, 0.3, 0.5, 0.7, 0.9)):
                    what = "groove"                # it goes round a core; a domed floor or a pin across fills a part of it
                found.append({"what": what, "foot": foot, "axis": d, "low": low, "high": high, "steps": chain,
                              "open": _ends(solid, d, _over_the_end(foot, d, low, chain[0]["r_low"]),
                                            _over_the_end(foot, d, high, chain[-1]["r_high"])) if what == "hole" else None,
                              "hexagons": [{**_way_out(solid, foot, d, x, met[0], rounds, six), "skin": met[1]} for x in six
                                           if (met := _parted(solid, foot, d, (low, high), (x["low"], x["high"])))] if what == "hole" else [],
                              "nut_slots": nut_slots(solid, flat, foot, d, (low, high), six) if what == "hole" else [], "behind": []})
        here = [h for h in found[first:] if h["what"] == "hole" and any(p["kind"] == "cylinder" for p in h["steps"])]
        _behind(solid, foot, d, here)
        for h in here:
            h["stops"] = _stops(solid, h)
            h["rod"] = _rod(solid, h)
            least = min(p["r_low"] for p in h["steps"] if p["kind"] == "cylinder")
            for p in h["steps"]:
                if p["kind"] in ("cylinder", "cone") and min(p["r_low"], p["r_high"]) > least - SAME_MM and max(p["r_low"], p["r_high"]) > least + SAME_MM:
                    p["clear"] = _clear(solid, h, p)
            h["shell"] = cache(partial(_shell, solid, foot, d))
            h["leans"] = cache(partial(_leans, solid, h))
            h["walls"] = cache(partial(_walls, solid, h))          # slow to measure, and asked for a few holes only
        round_ones = [p for p in rounds if p["kind"] == "cylinder"]
        halves += [(d, dict(p, foot=foot)) for p in pieces
                   if p["hollow"] and p["kind"] == "cylinder" and abs(p["turn"] - math.pi) < 0.01
                   # a hole can come as two half faces, and its half is no slot's end
                   and not any(abs(q["r_low"] - p["r_low"]) < SAME_MM and q["low"] < p["high"] and p["low"] < q["high"]
                               for q in round_ones)]
    ways: List[Tuple[float, ...]] = []
    for d, _ in halves:
        if not any(_parallel(d, e) for e in ways):
            ways.append(d)
    for d in ways:
        found += _slots(solid, d, [h for e, h in halves if _parallel(d, e)])
    return found


def read_holes(shape) -> Optional[List[Dict[str, Any]]]:
    """The holes, slots, grooves round a core and round bodies of every solid; None for a part of too many faces."""
    if len(shape.faces()) > MAX_FACES:
        return None
    return [h for solid in shape.solids() for h in _of_solid(solid)]


# --- in words -------------------------------------------------------------------------------------------

def _open_side(p) -> str:
    return "" if p["turn"] >= 2 * math.pi else f" (open at its side, {_n(round(math.degrees(p['turn']), 1))} degrees round)"


def _filled_words(h) -> str:
    rod = h.get("rod")
    in_steps = [p for p in h["steps"] if p.get("clear") is not None]
    if rod is None and in_steps:
        p = min(in_steps, key=lambda p: p["clear"])
        return f", with something standing in its {_n(2 * max(p['r_low'], p['r_high']))} step, {p['clear']:.2f} from its axis"
    return "" if rod is None or h.get("neck") is not None else f", with something standing in it that leaves room for a straight rod of {rod:.2g}" if rod > 0.05 * \
        min(p["r_low"] for p in h["steps"] if p["kind"] == "cylinder") else ", with something standing in it that closes it"


def _step_words(p, upward: bool, filled: bool = False) -> str:
    a, b = (p["r_low"], p["r_high"]) if upward else (p["r_high"], p["r_low"])
    deep = _n(p["high"] - p["low"])
    if p["kind"] == "cylinder":
        return f"d {_n(2 * a)} for {deep}{'' if filled else _open_side(p)}"
    if p["kind"] == "cone":
        return f"a point {deep} deep" if b < SAME_MM else f"d {_n(2 * a)} narrowing to {_n(2 * b)} in {deep}" if b < a else \
            f"d {_n(2 * a)} widening to {_n(2 * b)} in {deep}"
    if p["kind"] == "torus":
        return f"d {_n(2 * a)} rounding to {_n(2 * b)} in {deep}"
    return f"a ball for {deep}"


def _shape_words(h) -> str:
    """What holes alike have in common: the size, the steps, through or blind."""
    deep, way, i = _n(h["high"] - h["low"]), *_way(h["axis"])
    along = f"along {way[1] if i is not None else way}"
    if h["what"] == "slot":
        across, j = _way(h["way"])
        head = f"slot {_n(h['width'])} wide, {_n(h['length'])} long towards {across[1] if j is not None else across}, {along}"
    else:
        # told from the open end, or from the top
        upward = bool(h["open"]) and h["open"][0] is True and h["open"][1] is not True
        filled = h.get("rod") is not None and h.get("neck") is None                # then a gap in its wall is no opening, or not for certain
        steps = [_step_words(p, upward, filled) for p in (h["steps"] if upward else h["steps"][::-1])]
        one = h["steps"][0] if len(steps) == 1 and h["steps"][0]["kind"] == "cylinder" else None
        head = f"{h['what']} d {_n(2 * one['r_low'])} {along}{'' if filled else _open_side(one)}" if one else f"{h['what']} {along}, {', then '.join(steps)}"
        head += _filled_words(h)
        if h["what"] == "groove":
            head += " round a core"
    if h["open"] is None:
        return f"{head}, {deep} long"
    if None in h["open"]:
        ends = [f"its {_way(side)[0]} end {({True: 'open', False: 'closed', None: 'open in part'})[is_open]}"
                for side, is_open in ((h["axis"], h["open"][1]), (tuple(-x for x in h["axis"]), h["open"][0]))]
        return f"{head}, {deep} long, {' and '.join(ends)}"
    if all(h["open"]):
        return f"{head}, through, {deep} long"
    if not any(h["open"]):
        return f"{head}, closed at both ends, {deep} long"
    side = tuple(-x for x in h["axis"]) if h["open"][0] else h["axis"]
    return f"{head}, blind, {deep} deep from {_way(side)[0]}"


def _place_words(h) -> str:
    _, i = _way(h["axis"])
    if i is None:
        return _named(_along(h["foot"], h["axis"], (h["low"] + h["high"]) / 2))
    return f"{_named(h['foot'], i)}, {'xyz'[i]} {_n(h['low'])} to {_n(h['high'])}"


def alike(holes: Sequence[Dict[str, Any]], shown: int = 6, apart=lambda h: "") -> List[Tuple[str, List[Dict[str, Any]]]]:
    """The holes that differ in their place alone, each kind with the line that tells it, the most first. ``apart``
    gives a word for what the line doesn't tell: holes with different words are kept apart."""
    groups: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for h in holes:
        groups.setdefault((_shape_words(h), apart(h)), []).append(h)
    order = {"hole": 0, "slot": 1, "groove": 2, "round": 3}
    out = []
    for (words, _), same in sorted(groups.items(), key=lambda g: (order[g[1][0]["what"]], -len(g[1]), g[0])):
        same = sorted(same, key=lambda h: [round(x, 3) for x in _along(h["foot"], h["axis"], h["low"])])
        places = "; ".join(_place_words(h) for h in same[:shown])
        more = f"; and {len(same) - shown} more" if len(same) > shown else ""
        out.append(((f"{len(same)} x " if len(same) > 1 else "") + f"{words}: at {places}{more}", same))
    return out


def hole_lines(holes: Sequence[Dict[str, Any]], shown: int = 6) -> List[str]:
    """One line for the holes that differ in their place alone, the most first."""
    return [line for line, _ in alike(holes, shown)]


def record(holes: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The same as numbers, for a record: ends as points on the axis, ``open`` at the first and the second of them."""
    out = []
    for h in holes:
        rec = {"what": h["what"], "axis_direction": list(h["axis"]), "from": list(_along(h["foot"], h["axis"], h["low"])),
               "to": list(_along(h["foot"], h["axis"], h["high"])), "length": h["high"] - h["low"], "open": h["open"],
               "words": _shape_words(h)}
        if h["what"] == "slot":
            rec.update(width=h["width"], slot_length=h["length"], slot_direction=list(h["way"]))
        else:
            rec["steps"] = [{"kind": p["kind"], "from": p["low"] - h["low"], "to": p["high"] - h["low"],
                             "d_from": 2 * p["r_low"], "d_to": 2 * p["r_high"],
                             "turn_deg": math.degrees(p["turn"]), **({"clear": p["clear"]} if p.get("clear") is not None else {})} for p in h["steps"]]
            if h.get("rod") is not None:
                rec["rod"] = h["rod"]
        out.append(rec)
    return out
