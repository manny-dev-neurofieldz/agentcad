"""The mates census: every void and mating feature of a part, each with the neighbour that occupies it.

A part's holes, bosses and windows are where it meets the parts around it. A redesign that fills a window it took
for a lightening hole, or moves a bore its shaft relied on, passes every single-part check. The census lists the
part's features (``datums`` reads the posing facts alone) and, given the members of its assembly, says for each
feature which member puts material inside it, by how much and how near its walls, which member is only beside it
(a lid, a neighbour), which feature nothing is inside (``no counterpart found``), which members overlap the part (interference, with the volume), and which members sit nowhere near it
(unposed: placed in another frame, or not placed at all), with the features they could be posed by.

Members are exact shapes (STEP files or build123d programs), placed as modelled unless a member spec moves them.
A member spec is ``PATH``, ``PATH?KEY=VAL&KEY=VAL`` to set a program's parameters, and ``@DX,DY,DZ`` after either to
move it, or ``@DX,DY,DZ/RX,RY,RZ`` to turn it first: degrees about the X, then the Y, then the Z axis through the
origin, then the move. ``A|B`` names alternatives for one slot, each judged against the same features.
"""
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from maceff_agentcad.changes import radius_of

#: Two cylinder faces are one feature when their axes are this close (mm) and parallel, with equal radii.
AXIS_TOL = 1e-3
#: A member is a counterpart of a feature when it occupies the feature's region by more than this volume (mm^3),
#: or when its surface comes within ``near`` of the feature's surface.
OCCUPIED_MM3 = 1e-6


@dataclass
class Member:
    spec: str
    label: str
    path: Path
    defines: Dict[str, str] = field(default_factory=dict)
    offset: Tuple[float, float, float] = (0.0, 0.0, 0.0)
    moved: bool = False
    rotation: Tuple[float, float, float] = (0.0, 0.0, 0.0)


def _three(spec: str, text: str, what: str, unit: str) -> Tuple[float, float, float]:
    try:
        vals = tuple(float(v) for v in text.split(","))
    except ValueError:
        raise ValueError(f"--with {spec!r}: the {what} is {unit}, not {text!r}") from None
    if len(vals) != 3:
        raise ValueError(f"--with {spec!r}: the {what} is three numbers, {unit.split(' ')[0]}")
    return vals


def parse_member(spec: str) -> Member:
    """``PATH[?KEY=VAL&...][@DX,DY,DZ[/RX,RY,RZ]]`` -> Member. ValueError names what is malformed."""
    rest, _, at = spec.partition("@")
    path, _, query = rest.partition("?")
    if not path:
        raise ValueError(f"--with {spec!r}: no path")
    defines: Dict[str, str] = {}
    for item in filter(None, query.split("&")):
        key, eq, val = item.partition("=")
        if not eq or not key:
            raise ValueError(f"--with {spec!r}: {item!r} is not KEY=VAL")
        defines[key] = val
    offset, rotation = (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)
    if at:
        move, slash, turn = at.partition("/")
        offset = _three(spec, move, "offset after @", "DX,DY,DZ in mm")
        if slash:
            rotation = _three(spec, turn, "turn after /", "RX,RY,RZ in degrees")
    label = Path(path).stem + "".join(f"[{k}={v}]" for k, v in defines.items())
    return Member(spec, label, Path(path), defines, offset, moved=bool(at), rotation=rotation)


def parse_slot(spec: str) -> List[Member]:
    """``A|B|...``: the alternatives for one slot."""
    return [parse_member(s) for s in spec.split("|")]


def _load(member: Member):
    from maceff_agentcad import probe

    shape = probe.load_shape(member.path, member.defines or None)
    probe.require_solid(shape, member.label, "what it fills")
    if member.moved:
        b3d = probe._b3d()
        rx, ry, rz = member.rotation
        # turns about the fixed axes, X first: the rightmost location acts first
        shape = b3d.Pos(*member.offset) * b3d.Rot(Z=rz) * b3d.Rot(Y=ry) * b3d.Rot(X=rx) * shape
    return shape


# --- the part's features ----------------------------------------------------------------------------------

def _vec(v) -> Tuple[float, float, float]:
    return (float(v.X), float(v.Y), float(v.Z))


def _dot(a, b) -> float:
    return sum(x * y for x, y in zip(a, b))


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _round(v, n=4):
    return [round(float(x), n) for x in v]


def _sweep_deg(face) -> float:
    """The angle a cylindrical face spans about its axis."""
    from OCP.BRepTools import BRepTools
    u0, u1, _, _ = BRepTools.UVBounds_s(face.wrapped)
    return math.degrees(u1 - u0)


def _rise(faces, face, normal, wire) -> Tuple[float, float]:
    """How far the faces that meet a planar face along a loop inside it reach below it and above it, along its
    normal. A block on the face rises from the loop; an opening goes in. ``faces``: every (face, its edges) of the part."""
    base = _dot(_vec(face.center()), normal)
    heights = [0.0]
    loop = [e.wrapped for e in wire.edges()]
    for other, edges in faces:
        if not other.wrapped.IsSame(face.wrapped) and any(e.IsSame(x) for e in edges for x in loop):
            heights += [_dot(_vec(v), normal) - base for v in other.vertices()]
    return min(heights), max(heights)


def _cylinders(shape, said: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """Cylindrical faces grouped into features by axis line and radius: a bore (material outside) or a boss
    (material inside), with its extent along the axis."""
    found: List[Dict[str, Any]] = []
    for f in shape.faces():
        if str(f.geom_type).split(".")[-1].lower() != "cylinder":
            continue
        try:
            ax = f.axis_of_rotation
            r = radius_of(f)
        except Exception as e:
            _failed(said, f"a cylindrical face at {_round(_vec(f.center()))} (its axis)", e, None)
            continue
        o, d = _vec(ax.position), _vec(ax.direction)
        n = math.sqrt(_dot(d, d)) or 1.0
        d = tuple(x / n for x in d)
        c = _vec(f.center())
        foot = tuple(o[i] + d[i] * _dot(_sub(c, o), d) for i in range(3))
        to_axis = _sub(foot, c)
        normal = _vec(f.normal_at(f.center()))
        kind = "bore" if _dot(normal, to_axis) > 0 else "boss"
        ts = [_dot(_sub(_vec(v), o), d) for v in f.vertices()] or [0.0]
        if len(ts) < 2:          # a seamless full cylinder: its extent from the bounding box along the axis
            bb = f.bounding_box()
            corners = [(x, y, z) for x in (bb.min.X, bb.max.X) for y in (bb.min.Y, bb.max.Y)
                       for z in (bb.min.Z, bb.max.Z)]
            ts = [_dot(_sub(p, o), d) for p in corners]
        lo, hi = min(ts), max(ts)
        try:
            sweep = _sweep_deg(f)
        except Exception as e:
            sweep = _failed(said, f"a cylindrical face at {_round(c)} (the arc it sweeps)", e, 0.0)
        for g in found:
            same_dir = abs(abs(_dot(g["direction"], d)) - 1.0) < 1e-6
            off = _sub(o, g["origin"])
            perp = _sub(off, tuple(x * _dot(off, g["direction"]) for x in g["direction"]))
            if g["kind"] == kind and same_dir and abs(g["radius"] - r) < AXIS_TOL and math.sqrt(_dot(perp, perp)) < AXIS_TOL:
                t0 = _dot(off, g["direction"])
                here = [t0 + lo, t0 + hi] if _dot(g["direction"], d) > 0 else [t0 - hi, t0 - lo]
                g["t"] = [min(g["t"][0], here[0]), max(g["t"][1], here[1])]
                g["faces"].append(f)
                g["sweeps"].append((*here, sweep))
                break
        else:
            found.append({"kind": kind, "radius": r, "origin": o, "direction": d, "t": [lo, hi],
                          "faces": [f], "sweeps": [(lo, hi, sweep)]})
    out = []
    for g in found:
        o, d, (lo, hi) = g["origin"], g["direction"], g["t"]
        start = tuple(o[i] + d[i] * lo for i in range(3))
        # the angle the faces sweep where most of them stand side by side: a gap between two lugs, or a hole across
        # the wall, takes nothing from it
        ends = sorted({t for a, b, _ in g["sweeps"] for t in (a, b)})
        arc = max((min(360.0, sum(s for a, b, s in g["sweeps"] if a <= (u + v) / 2 <= b))
                   for u, v in zip(ends, ends[1:]) if v - u > AXIS_TOL), default=0.0)
        rec = {"kind": g["kind"], "radius": round(g["radius"], 4), "axis_point": _round(start),
               "axis_direction": _round(d, 6), "length": round(hi - lo, 4), "arc_deg": round(arc, 1),
               "faces": g["faces"]}
        out.append(rec)
    return out


def _public(feature: Dict[str, Any]) -> Dict[str, Any]:
    """A feature without its shapes, for the record."""
    return {k: v for k, v in feature.items() if k not in ("wire", "faces")}


def _windows(shape) -> List[Dict[str, Any]]:
    """Openings that are not round holes: the inner loops of planar faces, one per opening (the loop on the far
    face of a through opening is the same opening)."""
    out: List[Dict[str, Any]] = []
    faces = None
    for f in shape.faces():
        if str(f.geom_type).split(".")[-1].lower() != "plane":
            continue
        normal = _vec(f.normal_at(f.center()))
        for w in f.inner_wires():
            kinds = {str(e.geom_type).split(".")[-1].lower() for e in w.edges()}
            if kinds <= {"circle"}:
                continue                      # a round hole: its cylinder is the feature
            if faces is None:                 # once for the part, and only for one that has such loops
                faces = [(g, [e.wrapped for e in g.edges()]) for g in shape.faces()]
            low, high = _rise(faces, f, normal, w)
            if high > -low:
                continue                      # a block on the face, not an opening
            bb = w.bounding_box()
            centre = ((bb.min.X + bb.max.X) / 2, (bb.min.Y + bb.max.Y) / 2, (bb.min.Z + bb.max.Z) / 2)
            rec = {"kind": "window", "centre": _round(centre), "normal": _round(normal, 6),
                   "box": _round((bb.min.X, bb.min.Y, bb.min.Z, bb.max.X, bb.max.Y, bb.max.Z)), "wire": w}
            if low < 0:
                rec["depth"] = round(-low, 4)         # a pocket's; the far loop of a through opening replaces it
            for o in out:
                if abs(abs(_dot(o["normal"], normal)) - 1) < 1e-6:
                    a = _sub(o["centre"], centre)
                    along = _dot(a, normal)
                    perp = _sub(a, tuple(x * along for x in normal))
                    if math.sqrt(_dot(perp, perp)) < AXIS_TOL:
                        o["depth"] = round(abs(along), 4)
                        break
            else:
                out.append(rec)
    return out


def datums(shape) -> Dict[str, Any]:
    """The posing facts of one part: cylinder axes by line (bores and bosses), windows, and the box."""
    bb = shape.bounding_box()
    problems: List[str] = []
    windows = _windows(shape)
    cylinders = []
    for raw in _cylinders(shape, problems):
        c = _public(raw)
        # as the census counts them: a round sweeping under SEAT_DEG is outline (a corner, a fillet), and a round
        # end of a window (an obround slot's half rounds) belongs to that window, not a bore of its own
        c["window_end"] = raw["kind"] == "bore" and _in_window(raw, windows)
        c["outline"] = not c["window_end"] and c.get("arc_deg", 360.0) < SEAT_DEG
        cylinders.append(c)
    return {"box": _round((bb.min.X, bb.min.Y, bb.min.Z, bb.max.X, bb.max.Y, bb.max.Z)),
            "cylinders": cylinders, "seat_deg": SEAT_DEG,
            "windows": [_public(w) for w in windows], "problems": problems}


# --- the census ------------------------------------------------------------------------------------------

def _failed(said: Optional[List[str]], what: str, e: Exception, value):
    """Record a geometry operation that raised, naming what it was measuring, and return the stand-in value.
    A failure is never a measurement: the census reports it, and a feature it touches is not settled."""
    if said is not None:
        said.append(f"{what}: {type(e).__name__}: {e}" if what else f"{type(e).__name__}: {e}")
    return value


def _volume(shape, said: Optional[List[str]] = None, what: str = "") -> float:
    try:
        from maceff_agentcad.extent import volume_of
        return volume_of(shape)
    except Exception as e:
        return _failed(said, what, e, 0.0)


def _common(a, b, said: Optional[List[str]] = None, what: str = "") -> float:
    try:
        both = a & b
        if both is not None and not all(s.is_valid for s in (both if isinstance(both, list) else [both])):
            raise ValueError("the kernel's cut is not a valid body, and its volume can be far off")
        return 0.0 if both is None else _volume(both, said, what)        # None: they share no volume
    except Exception as e:
        return _failed(said, what, e, 0.0)


def _distance(a, b, said: Optional[List[str]] = None, what: str = "") -> Optional[float]:
    try:
        return float(a.distance_to(b))
    except Exception as e:
        return _failed(said, what, e, None)


#: A bore whose faces sweep at least this angle (deg) is a whole hole; less is an arc of an outline.
WHOLE_DEG = 359.0
#: A concave arc sweeping less than this (deg) is outline (a corner, a fillet), not a void that holds anything.
#: Corners and fillets sweep about 90; a seat about 180, and a measured half round can fall just under it, so the
#: cut sits between the two rather than on the seat.
SEAT_DEG = 135.0


def _arc_segment(b3d, face, d, length) -> Any:
    """The circular segment an arc face closes with its chord, through the feature's length: the space a
    concave arc of an outline leaves, where a whole cylinder would reach into its neighbours."""
    circles = [e for e in face.edges() if str(e.geom_type).split(".")[-1].lower() == "circle"]
    if not circles:
        return None
    e = min(circles, key=lambda c: _dot(_vec(c.center()), d))
    a, b = e.position_at(0), e.position_at(1)
    wire = b3d.Wire([e, b3d.Edge.make_line(b, a)])
    return b3d.extrude(b3d.Face(wire), amount=length, dir=tuple(d))


def _region(b3d, feature) -> Any:
    """The space a feature leaves for a counterpart: a hole's cylinder, an arc's segment, a window's prism."""
    if feature["kind"] == "bore":
        o, d = feature["axis_point"], feature["axis_direction"]
        if feature.get("arc_deg", 360.0) < WHOLE_DEG:
            parts = [s for s in (_arc_segment(b3d, f, d, feature["length"]) for f in feature["faces"]) if s is not None]
            if parts:
                region = parts[0]
                for s in parts[1:]:
                    region = region + s
                return region
        plane = b3d.Plane(origin=tuple(o), z_dir=tuple(d))
        return plane * b3d.Cylinder(feature["radius"], feature["length"],
                                    align=(b3d.Align.CENTER, b3d.Align.CENTER, b3d.Align.MIN))
    w = feature["wire"]
    face = b3d.Face(w)
    n = feature["normal"]
    depth = max(feature.get("depth", 0.0), 1e-3)
    return b3d.extrude(face, amount=depth, dir=tuple(-x for x in n))


def _walls(b3d, feature) -> Any:
    """The part's own surface around a feature: a bore's cylinder faces, a window's sides. Clearance is
    measured to these, so a lid resting on the part does not stand in for the gap inside the feature."""
    if feature["kind"] == "bore":
        return b3d.Compound(children=list(feature["faces"]))
    n = feature["normal"]
    sides = [f for f in _region(b3d, feature).faces() if abs(abs(_dot(_vec(f.normal_at(f.center())), n)) - 1) > 1e-6]
    return b3d.Compound(children=sides)


def _slab(b3d, feature, size: float) -> Any:
    """The layer a feature spans along its axis (a bore) or through the part (a window): the part of a member
    outside it, a lid or a flange, is not what sits in the feature."""
    if feature["kind"] == "bore":
        o, d, length = feature["axis_point"], feature["axis_direction"], feature["length"]
    else:
        n = feature["normal"]
        o, d, length = feature["centre"], tuple(-x for x in n), max(feature.get("depth", 0.0), 1e-3)
    plane = b3d.Plane(origin=tuple(o), z_dir=tuple(d))
    return plane * b3d.Box(size, size, length, align=(b3d.Align.CENTER, b3d.Align.CENTER, b3d.Align.MIN))


def _clip(shape, slab, said: Optional[List[str]] = None, what: str = ""):
    try:
        out = shape & slab
        return out if _volume(out, said, what) > OCCUPIED_MM3 else None
    except Exception as e:
        return _failed(said, what, e, None)


def _in_window(feature: Dict[str, Any], windows: List[Dict[str, Any]]) -> bool:
    """Whether a bore is the round end of a window (an obround slot's half rounds): one of its arc edges is an
    edge of a window's outline. The window is the feature; its ends are not bores of their own."""
    marks = []
    for w in windows:
        for e in w["wire"].edges():
            if str(e.geom_type).split(".")[-1].lower() == "circle":
                marks.append(_vec(e.position_at(0.5)))
    if not marks:
        return False
    for f in feature["faces"]:
        for e in f.edges():
            if str(e.geom_type).split(".")[-1].lower() != "circle":
                continue
            m = _vec(e.position_at(0.5))
            if any(math.sqrt(_dot(_sub(m, k), _sub(m, k))) < AXIS_TOL for k in marks):
                return True
    return False


def _boxes_near(a, b, margin: float) -> bool:
    ba, bb = a.bounding_box(), b.bounding_box()
    return not (ba.max.X + margin < bb.min.X or bb.max.X + margin < ba.min.X or ba.max.Y + margin < bb.min.Y
                or bb.max.Y + margin < ba.min.Y or ba.max.Z + margin < bb.min.Z or bb.max.Z + margin < ba.min.Z)


def census(part_path: Path, slots: Sequence[Sequence[Member]], near: float = 1.0,
           part_defines: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Each feature of the part with the member that occupies or touches it, per alternative of each slot."""
    from maceff_agentcad import probe

    b3d = probe._b3d()
    part = probe.load_shape(part_path, part_defines)
    probe.require_solid(part, Path(part_path).name, "interference")
    problems: List[str] = []
    cylinders = _cylinders(part, problems)
    bores = [f for f in cylinders if f["kind"] == "bore"]
    windows = _windows(part)
    bores = [f for f in bores if not _in_window(f, windows)]
    outline = [f for f in bores if f["arc_deg"] < SEAT_DEG]
    feats = [f for f in bores if f["arc_deg"] >= SEAT_DEG] + windows
    bosses = [f for f in cylinders if f["kind"] == "boss"]
    bb = part.bounding_box()
    thin = min(range(3), key=lambda i: (bb.max.X - bb.min.X, bb.max.Y - bb.min.Y, bb.max.Z - bb.min.Z)[i])
    span = ((bb.min.X, bb.max.X), (bb.min.Y, bb.max.Y), (bb.min.Z, bb.max.Z))[thin]
    regions = [(f, _region(b3d, f), _walls(b3d, f)) for f in feats]

    # one file in several poses would print as one name: then each moved copy is named with its pose
    seen: Dict[str, int] = {}
    for m in (m for slot in slots for m in slot):
        seen[m.label] = seen.get(m.label, 0) + 1

    def shown(m: Member) -> str:
        return m.label + "@" + m.spec.partition("@")[2] if m.moved and seen[m.label] > 1 else m.label

    members: List[Dict[str, Any]] = []
    for slot_no, slot in enumerate(slots, 1):
        for m in slot:
            shape = _load(m)
            mb = shape.bounding_box()
            mspan = ((mb.min.X, mb.max.X), (mb.min.Y, mb.max.Y), (mb.min.Z, mb.max.Z))[thin]
            before = len(problems)
            overlap = _common(part, shape, problems, f"{m.label}'s interference with the part")
            rec: Dict[str, Any] = {"slot": slot_no, "alternatives": len(slot), "member": shown(m), "spec": m.spec,
                                   # None when the boolean failed: not measured is not no interference
                                   "interference_mm3": None if len(problems) > before else round(overlap, 4),
                                   "layer": {"axis": "xyz"[thin], "part": _round(span, 3), "member": _round(mspan, 3),
                                             "overlaps": mspan[0] < span[1] and span[0] < mspan[1]}}
            if not _boxes_near(part, shape, near):
                mcyl = _cylinders(shape, problems)
                rec["posed"] = False
                rec["candidates"] = [
                    {"part_feature": f"bore r {f['radius']:g} at {f['axis_point']}", "member_feature":
                     f"{c['kind']} r {c['radius']:g} at {c['axis_point']}"}
                    for f in feats if f["kind"] == "bore" for c in mcyl
                    if c["kind"] == "boss" and c["radius"] <= f["radius"] + AXIS_TOL
                    and abs(abs(_dot(c["axis_direction"], f["axis_direction"])) - 1) < 1e-6]
                rec["_shape"] = None
            else:
                rec["posed"] = True
                rec["_shape"] = shape
            members.append(rec)

    rows = []
    size = 4 * max(bb.max.X - bb.min.X, bb.max.Y - bb.min.Y, bb.max.Z - bb.min.Z) + 4 * near
    for f, region, walls in regions:
        slab = _slab(b3d, f, size)
        row = _public(f)
        row["counterparts"], row["beside"], row["unmeasured"] = [], [], []
        where = f.get("axis_point") or f.get("centre")
        for rec in members:
            shape = rec["_shape"]
            if shape is None:
                continue
            what = f"{rec['member']} in the {f['kind']} at {where}"
            before = len(problems)
            occ = _common(region, shape, problems, what)
            inside = _clip(shape, slab, problems, what)
            gap = _distance(walls, inside, problems, what) if inside is not None else None
            entry = {"member": rec["member"], "slot": rec["slot"], "occupies_mm3": round(occ, 4),
                     "clearance_mm": None if gap is None else round(gap, 4)}
            if occ > OCCUPIED_MM3:
                row["counterparts"].append(entry)
            else:
                # nothing inside: how near its walls the whole member comes (a lid resting over it, a neighbour)
                near_gap = _distance(walls, shape, problems, what)
                if near_gap is not None and near_gap <= near:
                    entry["clearance_mm"] = round(near_gap, 4)
                    row["beside"].append(entry)
            if len(problems) > before:
                row["unmeasured"].append(rec["member"])
        row["verdict"] = ("occupied" if row["counterparts"] else
                          "not settled" if row["unmeasured"] else "no counterpart found")
        rows.append(row)
    for rec in members:
        rec.pop("_shape", None)
    return {"part": str(part_path), "near_mm": near, "features": rows,
            "outline_arcs": len(outline), "seat_deg": SEAT_DEG,
            "bosses": [_public(b) for b in bosses], "members": members, "problems": problems}


def render_datums(d: Dict[str, Any]) -> List[str]:
    lines = [f"box {d['box']}"]
    whole = [c for c in d["cylinders"] if not c.get("outline") and not c.get("window_end")]
    for c in whole:
        lines.append(f"{c['kind']} r {c['radius']:g}: axis through {c['axis_point']} along {c['axis_direction']}, "
                     f"length {c['length']:g}")
    for w in d["windows"]:
        lines.append(f"window centred {w['centre']}, normal {w['normal']}, box {w['box']}"
                     + (f", through {w['depth']:g}" if "depth" in w else ""))
    if not whole and not d["windows"]:
        lines.append("no bores, bosses or windows")
    ends = sum(1 for c in d["cylinders"] if c.get("window_end"))
    if ends:
        lines.append(f"{ends} round end(s) of windows are part of their window, not listed as bores; "
                     f"--json has them, marked window_end")
    outline = sum(1 for c in d["cylinders"] if c.get("outline"))
    if outline:
        lines.append(f"{outline} round(s) sweeping under {d['seat_deg']:g} deg are outline (corners, fillets), "
                     f"not listed; --json has them, marked outline")
    for p in d.get("problems", []):
        lines.append(f"measurement failed: {p}")
    return lines


def _interference(v: Optional[float]) -> str:
    if v is None:
        return "interference not measured"
    return f"interference {v:g} mm^3" if v > OCCUPIED_MM3 else "no interference"


def render_census(res: Dict[str, Any]) -> List[str]:
    lines = [f"{res['part']}: {len(res['features'])} feature(s) that leave room for a counterpart; "
             f"a counterpart puts material inside the feature; a member within {res['near_mm']:g} mm "
             f"of its walls with nothing inside is beside it"]

    def gap(c):
        return "clearance not measured" if c["clearance_mm"] is None else f"{c['clearance_mm']:g} mm to its wall"

    for f in res["features"]:
        where = f.get("axis_point") or f.get("centre")
        if f["kind"] == "bore":
            arc = f.get("arc_deg", 360.0)
            name = f"bore r {f['radius']:g}" + (f" (arc {arc:g} deg)" if arc < WHOLE_DEG else "") + f" at {where}"
        else:
            name = f"window at {where}"
        said = "; ".join(f"{c['member']} (slot {c['slot']}) in it {c['occupies_mm3']:g} mm^3, {gap(c)}"
                         for c in f["counterparts"]) or ("not settled" if f.get("unmeasured") else "no counterpart found")
        if f.get("unmeasured"):
            said += "; could not measure: " + ", ".join(f["unmeasured"])
        if f.get("beside"):
            said += "; beside it: " + "; ".join(f"{c['member']} (slot {c['slot']}), {gap(c)}" for c in f["beside"])
        lines.append(f"  {name}: {said}")
    for p in res.get("problems", []):
        lines.append(f"  measurement failed: {p}")
    if res.get("outline_arcs"):
        lines.append(f"  {res['outline_arcs']} concave arc(s) under {res['seat_deg']:g} deg are outline "
                     f"(corners, fillets), not counted")
    for m in res["members"]:
        head = f"member {m['member']} (slot {m['slot']}" + (f", 1 of {m['alternatives']} alternatives" if m["alternatives"] > 1 else "") + ")"
        if not m["posed"]:
            cand = "; ".join(f"{c['member_feature']} could sit in {c['part_feature']}" for c in m["candidates"]) \
                or "no shared axis found"
            lines.append(f"{head}: unposed: nowhere near the part. Candidates: {cand}")
            continue
        lay = m["layer"]
        lines.append(f"{head}: {_interference(m['interference_mm3'])}; "
                     f"along {lay['axis']} it spans {lay['member']} against the part's {lay['part']}"
                     + ("" if lay["overlaps"] else ": not in the part's layer"))
    return lines
