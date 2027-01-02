"""A screw through two parts that stand together: whether their holes line up, what holds the screw, and how long it must be.

The holes come from ``holes.read_holes`` of both parts in one frame, and what a hole is to the screw from ``hardware``."""

import math
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from maceff_agentcad import hardware as hw
from maceff_agentcad.holes import PAST_END, _along, _dot, _inside, _Material, _named, _off_axis, _shape_words, _way

#: Two holes are one screw's when their axes are this parallel (the cosine of a degree).
_PARALLEL = math.cos(math.radians(1))
#: How much room (mm) there may be between two holes on one axis for a screw to be meant to cross it.
ACROSS_MM = 10.0
#: How near (mm) a hole's end must come to the other part to be told as ending on it.
ON_IT_MM = 1.0
HELD_TWICE = "both parts hold its thread: the screw keeps them apart as they are and doesn't clamp them, one of them has to let it pass"
#: The fewest turns of a thread that hold, by the rule of thumb for tapped sheet metal.
LEAST_TURNS = 3
#: Lengths (mm) metric screws are commonly sold in.
USUAL = (3, 4, 5, 6, 8, 10, 12, 16, 20, 25, 30, 35, 40, 45, 50, 55, 60, 65, 70, 80, 90, 100)


class _Hole:
    """A hole of one of the parts, its heights told along a direction both parts share."""

    def __init__(self, part: str, hole: Mapping[str, Any], size: str, change: float):
        self.part, self.hole, self.change, self.screw = part, hole, change, hw.TABLE[size]["d"]
        drawn, says = hw._judged(size, hole, change)
        rod = hole.get("rod")                                    # what something standing in the hole leaves of it
        self.near, self.across, self.word = bool(says), (drawn if rod is None else rod) + change, says[0] if says else ""
        self.says = says[1] if says else ""
        takes = [w for w in says if w.startswith("takes an insert")]
        wider = [w for w in says if hw._off_an_insert(w) and " pocket " not in w]
        # a hole a little wide for an insert is most often the plain hole of a larger screw, unless it ends in the part
        insert = takes or (wider if False in hole["open"] else [])
        round_ones = [p for p in hole["steps"] if p["kind"] == "cylinder"]
        self.narrow = min(round_ones, key=lambda p: p["r_low"]) if round_ones else None
        self.role = "thread" if self.word == "thread" else "insert" if insert and self.word != "passes" else \
            "passes" if self.word in ("passes", "wide") else "stuck"
        if self.role == "insert":
            self.says = insert[0]
        elif self.role == "passes" and wider and self.word == "wide":
            self.says += f"; {wider[0]}"
        self.turn(hole["axis"])

    def turn(self, d) -> None:
        """Count the heights along ``d``, which is this hole's axis or its opposite."""
        self.d, self.way = tuple(d), 1.0 if _dot(self.hole["axis"], d) > 0 else -1.0
        self.low, self.high = sorted((self.at(self.hole["low"]), self.at(self.hole["high"])))

    def at(self, t: float) -> float:
        return self.way * t

    def outward(self, up: bool) -> bool:
        """Which end of the hole, in its own counting, looks ``up``."""
        return up if self.way > 0 else not up

    @property
    def free(self) -> float:
        """How far the screw's axis may lie from the hole's."""
        return max(self.across - self.screw, 0.0) / 2 if self.role == "passes" else 0.0


def _apart(p, q, d) -> float:
    return math.hypot(*_off_axis([a - b for a, b in zip(p, q)], (0.0, 0.0, 0.0), d))


def _first(solids: Sequence[_Material], p, way) -> Optional[float]:
    """How far it is from a place to the first of some solids; 0 inside one, None where nothing lies."""
    if any(_inside(s, p) for s in solids):
        return 0.0
    return min((far for s in solids if (far := s.reach(p, way)) is not None), default=None)


def _meet(a: _Hole, b: _Hole, solids) -> bool:
    """Whether two holes are for one screw: on one axis but for an error, their bores over each other, nothing between."""
    if abs(_dot(a.hole["axis"], b.hole["axis"])) < _PARALLEL:
        return False
    b.turn(a.d)
    here, there = _nearest(a, b, a.d)
    if _apart(here, there, a.d) >= (a.across + b.across) / 2:
        return False
    first, then = (a, b) if a.low + a.high <= b.low + b.high else (b, a)
    gap = then.low - first.high
    if gap > ACROSS_MM:
        return False
    if gap <= 2 * PAST_END:
        return True
    far = _first(solids, _along(_on(first, a.d), a.d, first.high + PAST_END), a.d)
    return far is None or far >= gap - 2 * PAST_END


def _on(h: _Hole, d) -> Tuple[float, ...]:
    """The place on a hole's axis whose height along ``d`` is 0."""
    return _off_axis(h.hole["foot"], (0.0, 0.0, 0.0), d)


def _flat(d) -> Tuple[Tuple[float, ...], Tuple[float, ...]]:
    """Two directions across ``d``, for counting places in the plane it looks at."""
    u = _off_axis(min(((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)), key=lambda a: abs(_dot(a, d))), (0.0, 0.0, 0.0), d)
    u = tuple(x / math.hypot(*u) for x in u)
    return u, (d[1] * u[2] - d[2] * u[1], d[2] * u[0] - d[0] * u[2], d[0] * u[1] - d[1] * u[0])


def _line(m: _Hole, u, v) -> Tuple[Tuple[float, float], Tuple[float, float]]:
    """The ends of the line a screw's axis may stand on in this hole but for its play: a slot's middle line, a round hole's point."""
    half = (m.hole["length"] - m.hole["width"]) / 2 if m.hole["what"] == "slot" else 0.0
    return tuple((_dot(p, u), _dot(p, v)) for p in (_along(m.hole["foot"], m.hole["way"], t) if half else m.hole["foot"] for t in (-half, half)))


def _onto(p, line) -> Tuple[float, float]:
    """The point of a line, from end to end, nearest to ``p``."""
    (x, y), (s, t) = line
    long = (s - x) ** 2 + (t - y) ** 2
    k = max(0.0, min(1.0, ((p[0] - x) * (s - x) + (p[1] - y) * (t - y)) / long)) if long > 1e-12 else 0.0
    return x + k * (s - x), y + k * (t - y)


def _cross(one, other) -> Optional[Tuple[float, float]]:
    """Where two lines, as long as they are, cross; None where they don't or run alongside."""
    (x, y), (s, t) = one
    (a, b), (c, e) = other
    turn = (s - x) * (e - b) - (t - y) * (c - a)
    if abs(turn) < 1e-12:
        return None
    k, n = ((a - x) * (e - b) - (b - y) * (c - a)) / turn, ((a - x) * (t - y) - (b - y) * (s - x)) / turn
    return (x + k * (s - x), y + k * (t - y)) if -1e-9 <= k <= 1 + 1e-9 and -1e-9 <= n <= 1 + 1e-9 else None


def _between(one, other) -> Tuple[Tuple[float, float], Tuple[float, float]]:
    """The places of two lines that are nearest to each other."""
    if (at := _cross(one, other)) is not None:
        return at, at
    near = [(p, _onto(p, other)) for p in one] + [(_onto(q, one), q) for q in other]
    return min(near, key=lambda n: math.dist(*n))


def _nearest(a: _Hole, b: _Hole, d) -> Tuple[Tuple[float, ...], Tuple[float, ...]]:
    """The places in two holes of one direction that are nearest to each other, of slots along their length."""
    u, v = _flat(d)
    out = []
    for m, (s, t) in zip((a, b), _between(_line(a, u, v), _line(b, u, v))):
        high = _dot(m.hole["foot"], d)
        out.append(tuple(s * x + t * y + high * z for x, y, z in zip(u, v, d)))
    return out[0], out[1]


def _shared_place(held) -> bool:
    """Whether one place lies within every hole's play of its line: ``held`` has each line and its play. What the holes share
    is round or straight-sided and has a corner where two edges cross, unless it is all of one hole: so those are tried."""
    tries, edges = [], []
    for line, play in held:
        (x, y), (s, t) = line
        long = math.hypot(s - x, t - y)
        sides = []
        if long > 1e-9 and play > 0:
            n = (-(t - y) / long * play, (s - x) / long * play)
            sides = [((x + k * n[0], y + k * n[1]), (s + k * n[0], t + k * n[1])) for k in (1, -1)]
        elif long > 1e-9:
            sides = [line]
        tries += [*line, *(p for side in sides for p in side)]
        edges.append(([line[0], line[1]] if long > 1e-9 else [line[0]], sides, play))
    for i, (ends, sides, r) in enumerate(edges):
        for others, more, q in edges[i + 1:]:
            tries += [at for a in sides for b in more if (at := _cross(a, b)) is not None]
            for (x, y), (s, t) in ((p, o) for p in ends for o in others):
                far = math.hypot(s - x, t - y)
                if 1e-9 < far <= r + q + 1e-6:
                    along = (far * far + r * r - q * q) / (2 * far)
                    off = math.sqrt(max(r * r - along * along, 0.0))
                    tries += [(x + (along * (s - x) - side * (t - y)) / far, y + (along * (t - y) + side * (s - x)) / far) for side in (off, -off)]
            for round_ones, play, straight in ((ends, r, more), (others, q, sides)):
                for (x, y), ((a, b), (c, e)) in ((p, side) for p in round_ones for side in straight):
                    long = math.hypot(c - a, e - b)
                    k = ((x - a) * (c - a) + (y - b) * (e - b)) / long
                    across = math.hypot(x - a - k * (c - a) / long, y - b - k * (e - b) / long)
                    if across <= play + 1e-6:
                        half = math.sqrt(max(play * play - across * across, 0.0))
                        tries += [(a + n * (c - a) / long, b + n * (e - b) / long) for n in (k + half, k - half)]
    return any(all(math.dist(p, _onto(p, line)) <= play + 2e-6 for line, play in held) for p in tries)


def _room_for_one(members: Sequence[_Hole], d) -> Tuple[float, float]:
    """How far two of the holes are out of line at most, and how much room one straight screw lacks to go through them all
    (0: it goes)."""
    u, v = _flat(d)
    held = [(_line(m, u, v), m.free) for m in members]
    apart = max(math.dist(*_between(one, other)) for one, _ in held for other, _ in held)
    if _shared_place(held):
        return apart, 0.0
    least, most = 0.0, sum(math.dist(held[0][0][0], line[0]) for line, _ in held)
    while most - least > 1e-4:
        mid = (least + most) / 2
        least, most = (least, mid) if _shared_place([(line, play + mid) for line, play in held]) else (mid, most)
    return apart, most


def _groups(near: Sequence[_Hole], solids) -> List[List[_Hole]]:
    left, out = list(near), []
    while left:
        group = [left.pop(0)]
        for m in group:                            # grows while it is gone through
            joined = [h for h in left if _meet(m, h, solids)]
            group += joined
            left = [h for h in left if all(h is not j for j in joined)]
        d = group[0].hole["axis"]
        for m in group:
            m.turn(d)
        out.append(sorted(group, key=lambda m: m.low + m.high))
    return out


def _head(t, m: _Hole, up: bool) -> Tuple[float, str]:
    """Where a screw's length begins on this hole's outer end, and how its head lies there."""
    if m.narrow is not None:
        whole, _ = hw._joined(m.hole, m.narrow)
        for seat in hw._heads(t, m.across, m.hole, m.narrow, m.change)[1]:
            if seat["above"] is m.outward(up) and seat["head"] is not None:
                face = whole["high"] if seat["above"] else whole["low"]
                return m.at(face - seat["deep"] if seat["above"] else face + seat["deep"]), f"{seat['head'].replace('with ', '', 1)} of part {m.part}" \
                    if "pocket" in seat["head"] else f"a countersunk head in part {m.part}"
    return (m.high if up else m.low), f"its head on the face of part {m.part}"


def _nut(size: str, m: _Hole, up: bool) -> Optional[float]:
    """Where a nut's pocket at this hole's outer end begins, on the screw's side; None where it has none."""
    return next((m.at(n["at"]) for n in hw._nuts(size, m.hole, m.change) if n["above"] is m.outward(up) and not n["kept_out"]), None)


def _no_nut(size: str, m: _Hole, up: bool) -> bool:
    """Whether something stands in the nut's pocket at this hole's outer end, so that no nut lies there."""
    lie = [n["kept_out"] for n in hw._nuts(size, m.hole, m.change) if n["above"] is m.outward(up)]
    return bool(lie) and all(lie)


def _shut(m: _Hole, up: bool) -> bool:
    """Whether this hole's outer end lies inside the part, with no pocket behind a bridging layer: no head or nut gets to it."""
    return m.hole["open"][1 if m.outward(up) else 0] is False and not _skins(m)


def _kept_out(t, m: _Hole, up: bool) -> bool:
    """Whether something stands in the pocket at this hole's outer end, so that no head sits there."""
    seats = [s["head"] for s in hw._heads(t, m.across, m.hole, m.narrow, m.change)[1] if s["above"] is m.outward(up)] if m.narrow is not None else []
    return None in seats and not any(seats)


def _skins(m: _Hole) -> List[Mapping[str, Any]]:
    return [x for k in ("behind", "hexagons", "nut_slots") for x in m.hole.get(k) or [] if x["skin"] > hw.NEAR_MM]


def _far_nut(size: str, members: Sequence[_Hole], up: bool) -> Tuple[Optional[float], Optional[str]]:
    """The nut a screw from the other end goes through, and its part: in a pocket at the last hole's outer end, or slid into a slot
    further in, past a hole of another part than the one under the head."""
    way = list(reversed(members)) if up else list(members)
    for m in way:
        if (at := _nut(size, m, up)) is not None and (m is way[0] or m.part != way[-1].part):
            return at, m.part
    return None, None


def _length(size: str, members: Sequence[_Hole], solids, long: Optional[float]) -> Tuple[bool, List[str], bool]:
    """Whether the head lies on the upper end; what the screw's length has to be, or what one of a given length does; and whether
    it holds: through the nut, or as far in the thread as a nut is high (all of a shorter hole, but
    three turns of a thread), and not too long. With no length
    given, whether one of the usual lengths does."""
    t, thick = hw.TABLE[size], hw.TABLE[size]["nut"][1]
    holders = [m for m in members if m.role in ("thread", "insert")]
    if len({m.part for m in holders}) > 1:
        return True, [HELD_TWICE], False
    first, last = members[0], members[-1]
    if holders:
        holds = holders[0]
        up = members.index(holds) < (len(members) - 1) / 2 or holds is first     # the head's side: where the other part is
    else:
        holds = None
        nuts = {up: _far_nut(size, members, up) for up in (False, True)}
        filled = {up: nuts[up][0] is None and _no_nut(size, last if up else first, up) for up in (False, True)}
        sunk = {up: at is not None or filled[up] for up, (at, _) in nuts.items()}
        up = not sunk[True] or sunk[False]
        shut = {False: _shut(first, False) or _kept_out(t, first, False), True: _shut(last, True) or _kept_out(t, last, True)}
        if shut[True] is not shut[False]:                    # no head at the bottom of a blind hole
            up = shut[False]
        elif not sunk[True] and not sunk[False]:       # the head goes where there is a seat for it
            seats = {False: "face" not in _head(t, first, False)[1], True: "face" not in _head(t, last, True)[1]}
            up = seats[True] if seats[True] is not seats[False] else last.part == "A" or first.part != "A"      # else on part A
    top, end = (last, first) if up else (first, last)
    if _shut(top, up):
        return up, [f"the hole ends inside part {top.part}, where the screw's head would have to be: nothing holds the screw"], False
    if _kept_out(t, top, up):
        return up, [f"something stands in the pocket of part {top.part} where the screw's head has to sit: no head goes in"], False
    if holds is None and filled[not up]:
        return up, [f"something stands in the pocket of part {end.part} where the nut has to sit: no nut goes in, and nothing holds the screw"], False
    if holds is None and not sunk[not up] and _shut(end, not up):
        return up, [f"the hole ends inside part {end.part} and has no thread, insert or nut: nothing holds the screw"], False
    begins, seated = _head(t, top, up)
    leans = hw.tilted(t, top.hole, top.outward(up)) if "on the face" in seated else ""
    leaning = [f"under the head, on part {top.part}, {leans}"] if leans else []
    sign = -1.0 if up else 1.0

    def into(height: float) -> float:
        return (height - begins) * sign
    # the first material in the screw's way past the last hole, of either part
    side = tuple(sign * x for x in first.d)
    far = end.low if up else end.high
    k = 1 if end.outward(not up) else 0
    stop = end.hole["stops"][k] if "stops" in end.hole else None
    tip = end.hole["steps"][-1 if k else 0] if end.hole["steps"] else None
    if stop is not None and tip["kind"] == "cone" and end.hole["open"][k] is False:
        stop = tip["low"] if k else tip["high"]              # a drill's point has no room for the screw's end
    stops = [into(end.at(stop))] if stop is not None else []
    skins = _skins(end)
    if end.hole["open"][k] is not False and not skins and \
            (past := _first(solids, _along(_on(end, first.d), first.d, far + sign * PAST_END), side)) is not None:
        stops.append(into(far) + past)
    most, shallow = min(stops, default=math.inf), ""
    if holds is None:
        pocket, whose = nuts[not up]
        least = needs = into(far if pocket is None else pocket) + thick
        what = f"{least:.2f} to go through a nut {'on the face' if pocket is None else 'in the pocket'} of part {whose or end.part} ({least - thick:.2f} clamped, the nut {thick:g})"

        def does(v):
            return f"goes through the nut, {v - least:.2f} past it" if v >= least - 1e-6 else f"is {least - v:.2f} too short for the nut"
        fits = [v for v in USUAL if least - 1e-6 <= v <= most][:2]
    else:
        step = holds.narrow
        near, ends = sorted((into(holds.at(step["low"])), into(holds.at(step["high"])))) if step else (into(holds.high if up else holds.low), into(holds.low if up else holds.high))
        needs, turns = min(near + thick, ends), LEAST_TURNS * t["pitch"]
        if holds.role == "thread" and ends - near < turns - 1e-6:
            shallow = f"the hole for its thread is {ends - near:.2f} deep, less than {LEAST_TURNS} turns of it ({turns:g}), and doesn't hold it"
        name = "insert" if holds.role == "insert" else "thread"
        what = f"{near:.2f} clamped, to where its {name} begins in part {holds.part}, {min(ends, most):.2f} to the end of that hole"

        def does(v):
            got = min(v, ends) - near
            short = f", less than a nut is high ({thick:g})" if v < needs - 1e-6 else ""
            return f"reaches {got:.2f} into the {'hole of the insert' if name == 'insert' else 'hole for its thread'}{short}" if got > 0.005 else \
                f"is {near - v:.2f} too short to reach part {holds.part}'s {name}"
        fits = [v for v in USUAL if near + t["d"] - 1e-6 <= v <= min(most, ends + t["d"])][-2:] or \
            [v for v in USUAL if needs - 1e-6 <= v <= most + hw.NEAR_MM][:1]             # a shallow hole: what still holds
    begin = f"with {seated}"
    if long is not None:
        return up, [*leaning, *filter(None, [shallow]), f"{long:g} long, {begin}, it " + (f"is {long - most:.2f} too long: it meets material before its head sits" if long > most + hw.NEAR_MM else does(long))], \
            not shallow and needs - 1e-6 <= long <= most + hw.NEAR_MM
    limit = f", {most:.2f} at most" if most < math.inf and holds is None else ""
    usual = f"; of the usual lengths {' or '.join(f'{v:g}' for v in fits)}" if fits else \
        f"; longer than the usual lengths, which end at {USUAL[-1]}" if needs > USUAL[-1] else "; no usual length fits"
    return up, [*leaning, *filter(None, [shallow]), f"length, {begin}: {what}{limit}{usual}"], bool(fits) and not shallow


def _told(size: str, members: Sequence[_Hole], solids, long: Optional[float]) -> Dict[str, Any]:
    d, says = members[0].d, []
    apart, lacks = _room_for_one(members, d)
    goes = not lacks
    stuck = [m for m in members if m.role == "stuck"]
    verdict = "stuck" if stuck else "off" if not goes else "through"
    pairs = [(a, b) for i, a in enumerate(members) for b in members[i + 1:]]
    if not goes and not stuck and len(members) > 2 and all(not _room_for_one(pair, d)[1] for pair in pairs):
        says.append(f"any two of the holes take the screw, all of them together don't: it lacks {lacks:.2f} of room")
    elif not goes:
        allowed = sum(m.free for m in members) if len(members) == 2 else None
        says.append(f"the holes are {apart:.2f} out of line, and the screw doesn't go through them"
                    + (f": they leave it {allowed:.2f}" if allowed is not None else "") if not stuck else f"the holes are {apart:.2f} out of line")
    elif apart > hw.NEAR_MM:
        says.append(f"the holes are {apart:.2f} out of line, which the screw's play allows")
    for one, other in zip(members, members[1:]):
        if other.low - one.high > hw.NEAR_MM:
            says.append(f"{other.low - one.high:.2f} of room between the parts" if one.part != other.part else
                        f"{other.low - one.high:.2f} between the two holes of part {one.part}")
    up, holds = True, False
    if verdict == "through":
        up, more, holds = _length(size, members, solids, long)
        says += more
        verdict = "held twice" if more == [HELD_TWICE] else verdict
    says = [f"part {m.part}: {_shape_words(m.hole)}: {m.says}" for m in (members[::-1] if up else members)] + says      # the head's side first
    return {"at": _on(members[0], d), "axis": d, "verdict": verdict, "holds": holds, "out_of_line_mm": round(apart, 3), "says": says,
            "parts": [m.part for m in members], "widths_mm": [round(m.across, 3) for m in members]}


def _together(size: str, groups: Sequence[Sequence[_Hole]]) -> List[Dict[str, Any]]:
    """Whether every screw of a pattern goes in at once, with part B shifted and turned as well as it can be: for the places
    along one direction, two or more, how far the worst is out of line as the parts stand and how far then."""
    left, out = [g for g in groups if all(m.role != "stuck" for m in g)], []
    while left:
        d = left[0][0].d
        here = [g for g in left if abs(_dot(g[0].d, d)) >= _PARALLEL]
        left = [g for g in left if abs(_dot(g[0].d, d)) < _PARALLEL]
        u, v = _flat(d)
        pairs = []
        for g in here:
            for a in (m for m in g if m.part == "A"):
                for b in (m for m in g if m.part == "B"):
                    p, q = _nearest(a, b, d)
                    slots = [(_dot(m.hole["way"], u), _dot(m.hole["way"], v)) for m in (a, b) if m.hole["what"] == "slot"]
                    pairs.append((_dot(p, u), _dot(p, v), _dot(q, u), _dot(q, v), a.free + b.free, slots))
        if len(here) < 2:
            continue
        mid = [sum(p[k] for p in pairs) / len(pairs) for k in (2, 3)]
        wide = max(math.hypot(p[2] - mid[0], p[3] - mid[1]) for p in pairs) or 1.0

        def off(x, y, turn):
            c, s, worst = math.cos(turn / wide), math.sin(turn / wide), []
            for pu, pv, qu, qv, free, slots in pairs:
                du, dv = mid[0] + c * (qu - mid[0]) - s * (qv - mid[1]) + x - pu, mid[1] + s * (qu - mid[0]) + c * (qv - mid[1]) + y - pv
                for su, sv in slots:                 # along a slot there is room
                    along = du * su + dv * sv
                    du, dv = du - along * su, dv - along * sv
                worst.append((math.hypot(du, dv) - free, math.hypot(du, dv)))
            return max(worst)[0], max(w[1] for w in worst)
        best, (short, worst) = (0.0, 0.0, 0.0), off(0, 0, 0)
        as_placed, fits, reach = worst, short <= 1e-3, 1.5 * worst
        if worst <= hw.NEAR_MM:
            continue
        while reach > 1e-4:                          # the worst grows evenly away from its least, so the net closes round that
            best = min(((best[0] + i * reach / 3, best[1] + j * reach / 3, best[2] + k * reach / 3) for i in range(-3, 4) for j in range(-3, 4)
                        for k in range(-3, 4)), key=lambda at: off(*at)[0])
            reach *= 0.6
        short, worst = off(*best)
        out.append({"axis": d, "places": len(here), "as_placed": fits, "worst_mm": round(as_placed, 3), "least_worst_mm": round(worst, 3), "lacks_mm": round(max(short, 0.0), 3),
                    "shift_mm": round(math.hypot(best[0], best[1]), 3), "turn_deg": round(math.degrees(abs(best[2]) / wide), 3), "goes": short <= 1e-3})
    return out


def _alone(h: _Hole, others: Sequence[_Hole], theirs) -> Optional[str]:
    """Where a hole ends on the other part, which has no hole there; None where it doesn't meet it."""
    for up in (True, False):
        side, face = (1.0 if up else -1.0), (h.high if up else h.low)
        if h.hole["open"][1 if h.outward(up) else 0] is False:
            continue
        far = _first(theirs, _along(_on(h, h.d), h.d, face + side * PAST_END), tuple(side * x for x in h.d))
        if far is not None and far <= ON_IT_MM:
            off = [_apart(*_nearest(h, o, h.d), h.d) for o in others if abs(_dot(o.hole["axis"], h.d)) >= _PARALLEL]
            other = "B" if h.part == "A" else "A"
            return f"part {h.part}: {_shape_words(h.hole)}: ends on part {other}, which has no hole there" + \
                (f"; its nearest one for this screw is {min(off):.2f} away" if off else "")
    return None


def screws(a, b, name: str, hole_mm: float = 0.0, over: Any = None) -> Dict[str, Any]:
    """What a screw of this size does in two parts placed together: each place where holes of both are in line, and the holes
    that end on the other part where that has none. ``hole_mm`` is what a print adds to a hole's width."""
    from maceff_agentcad.holes import read_holes

    size, long = hw.find(name), hw.length(name)
    near, solids = [], {}
    for part, shape in (("A", a), ("B", b)):
        read = read_holes(shape)
        if read is None:
            raise ValueError(f"part {part} has too many faces for its holes to be told one by one")
        solids[part] = [_Material(s) for s in shape.solids()]
        near += [h for x in hw._asked(read) if (h := _Hole(part, x, size, hole_mm)).near]
    # a hole with the other part's peg in it is no screw's
    near = [h for h in near if not any(_inside(s, _along(h.hole["foot"], h.hole["axis"], (h.hole["low"] + h.hole["high"]) / 2))
                                       for s in solids["B" if h.part == "A" else "A"])]
    both = [*solids["A"], *solids["B"]]
    places, alone, free, groups = [], [], 0, _groups(near, both)
    for group in groups:
        if len({m.part for m in group}) == 2:
            places.append(_told(size, group, both, long))
            continue
        for h in group:
            other = "B" if h.part == "A" else "A"
            said = _alone(h, [o for o in near if o.part == other], solids[other]) if h.role != "stuck" else None
            if said:
                alone.append({"at": _on(h, h.d), "axis": h.d, "verdict": "no hole", "says": [said], "parts": [h.part]})
            else:
                free += 1
    return {"size": size, **({"length_mm": long} if long else {}), "places": places + alone, "elsewhere": free,
            "together": _together(size, [g for g in groups if len({m.part for m in g}) == 2])}


def named(found: Mapping[str, Any]) -> str:
    return found["size"] + (f"x{found['length_mm']:g}" if "length_mm" in found else "")


def judge(found: Dict[str, Any], wanted: int) -> Dict[str, Any]:
    """``screws`` with a verdict: ``pass`` where at least ``wanted`` places take the screw, as the parts stand, and hold it.
    Where too few do and part B shifted would line up that many, ``lines_up`` says how far."""
    found["wanted"], found["taken"] = wanted, sum(1 for p in found["places"] if p.get("holds"))
    found["verdict"] = "pass" if found["taken"] >= wanted else "fail"
    off = [p for p in found["places"] if p["verdict"] == "off"]
    shifts = [(x["shift_mm"], x["turn_deg"]) for x in found["together"] if x["goes"] and not x["as_placed"] and x["places"] >= wanted]
    if wanted == 1 and len(off) == 1:
        shifts = [(off[0]["out_of_line_mm"], 0.0)]
    if found["verdict"] == "fail" and off and shifts:
        found["lines_up"] = dict(zip(("shift_mm", "turn_deg"), shifts[0]))
    return found


def judged(found: Mapping[str, Any]) -> str:
    """The verdict of ``judge`` in a line."""
    if found["verdict"] == "unmeasured":
        return f"{found['wanted']} x {named(found)}: UNMEASURED: {found['note']}"
    one = found["taken"] < 2
    return f"{found['wanted']} x {named(found)}: {found['verdict'].upper()}: {found['taken'] or 'no'} " + \
        ("place takes and holds it" if one else "places take and hold it") + \
        (f"; with part B shifted {to['shift_mm']:.2f} and turned {to['turn_deg']:.2f} degrees the holes line up" if (to := found.get("lines_up")) else "")


def told(found: Mapping[str, Any]) -> List[str]:
    """``screws`` as lines of text, places that differ in nothing else told together."""
    groups: Dict[Tuple, List[Mapping[str, Any]]] = {}
    for p in found["places"]:
        groups.setdefault((p["verdict"], *p["says"]), []).append(p)
    lines = []
    for (_, *says), same in groups.items():
        where = []
        for p in same[:6]:
            _, i = _way(p["axis"])
            where.append(_named(p["at"], i) if i is not None else _named(p["at"]))
        more = f"; and {len(same) - 6} more" if len(same) > 6 else ""
        lines.append(f"{f'{len(same)} x ' if len(same) > 1 else ''}{found['size']} along {_way(same[0]['axis'])[0].lstrip('+')} at {'; '.join(where)}{more}")
        lines += [f"  {words}" for words in says]
    for x in found["together"]:
        here = f"the {x['places']} places along {_way(x['axis'])[0].lstrip('+')} together: as placed the worst is {x['worst_mm']:.2f} out of line"
        lines.append(f"{here}, and every screw goes in" if x["as_placed"] else
                     f"{here}; with part B shifted {x['shift_mm']:.2f} and turned {x['turn_deg']:.2f} degrees it is {x['least_worst_mm']:.2f}, and "
                     + ("every screw goes in" if x["goes"] else f"the worst lacks {x['lacks_mm']:.2f}: not all the screws go in at once"))
    if not lines:
        lines.append(f"no hole for {found['size']} of either part meets the other part")
    if found["elsewhere"]:
        lines.append(f"{found['elsewhere']} other hole(s) near {found['size']} don't meet the other part")
    return lines
