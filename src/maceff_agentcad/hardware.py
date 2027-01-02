"""Holes and pockets for metric screws, nuts, washers and heat-set inserts, as sizes to draw.

The sizes come from the standards named in each row (ISO 273, 4762, 7380-1, 10642, 4032, 7089) and, for the inserts, from
what CNC Kitchen asks for. They are the sizes wanted on the print. ``sizes`` adds to each what a printer takes away,
where prints were measured (``records.printed_change``). ``in_part`` asks it the other way round: what a screw the
reader names does in each hole of a part. A hole is never given a screw's name unasked: one of 2, 5 or 10 mm
may as well be for a pin or a shaft.
"""
import math
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from maceff_agentcad.changes import _way

#: Each size: thread diameter and pitch; the clearance hole close, normal and loose (ISO 273); the hole for a thread cut
#: or formed in the plastic (diameter less pitch); each head's widest diameter and height (socket: ISO 4762, knurled;
#: button: ISO 7380-1; countersunk: ISO 10642, the theoretical sharp diameter of its 90 degree cone); the nut across its
#: flats and its thickness (ISO 4032); the washer's outside and thickness (ISO 7089); each width of insert:
#: its outside, its hole and the wall around it (CNC Kitchen), and the usual lengths (theirs and ruthex's). A largest size where the standard gives limits. None: not in the standard.
TABLE: Dict[str, Dict[str, Any]] = {
    "M2": dict(d=2.0, pitch=0.4, clearance=(2.2, 2.4, 2.6), thread=1.6, socket=(3.98, 2.0), button=None, countersunk=None,
               nut=(4.0, 1.6), washer=(5.0, 0.35), insert=((3.6, 3.2, 1.3, (3.0, 4.0)),)),
    "M2.5": dict(d=2.5, pitch=0.45, clearance=(2.7, 2.9, 3.1), thread=2.05, socket=(4.68, 2.5), button=None, countersunk=None,
                 nut=(5.0, 2.0), washer=(6.0, 0.55), insert=((4.6, 4.0, 1.6, (4.0, 5.7)),)),
    "M3": dict(d=3.0, pitch=0.5, clearance=(3.2, 3.4, 3.6), thread=2.5, socket=(5.68, 3.0), button=(5.7, 1.65),
               countersunk=(6.72, 1.86), nut=(5.5, 2.4), washer=(7.0, 0.55), insert=((4.6, 4.0, 1.6, (3.0, 4.0, 5.7)), (5.0, 4.4, 1.6, (4.0,)))),
    "M4": dict(d=4.0, pitch=0.7, clearance=(4.3, 4.5, 4.8), thread=3.3, socket=(7.22, 4.0), button=(7.6, 2.2),
               countersunk=(8.96, 2.48), nut=(7.0, 3.2), washer=(9.0, 0.9), insert=((6.3, 5.7, 2.1, (4.0, 8.1)),)),
    "M5": dict(d=5.0, pitch=0.8, clearance=(5.3, 5.5, 5.8), thread=4.2, socket=(8.72, 5.0), button=(9.5, 2.75),
               countersunk=(11.2, 3.1), nut=(8.0, 4.7), washer=(10.0, 1.1), insert=((7.1, 6.5, 2.6, (5.8, 9.5)),)),
    "M6": dict(d=6.0, pitch=1.0, clearance=(6.4, 6.6, 7.0), thread=5.0, socket=(10.22, 6.0), button=(10.5, 3.3),
               countersunk=(13.44, 3.72), nut=(10.0, 5.2), washer=(12.0, 1.8), insert=((8.7, 8.1, 3.3, (6.8, 12.7)),)),
    "M8": dict(d=8.0, pitch=1.25, clearance=(8.4, 9.0, 10.0), thread=6.75, socket=(13.27, 8.0), button=(14.0, 4.4),
               countersunk=(17.92, 4.96), nut=(13.0, 6.8), washer=(16.0, 1.8), insert=((10.2, 9.7, 4.5, (12.7,)),)),
}

#: What of ``records.printed_change`` a record of these sizes keeps.
_PRINTED = ("printer", "material", "xy_size_compensation", "left_out", "hole_mm", "disagree")

#: What a nut's pocket has over the nut, across the flats: the nut drops in and doesn't turn.
NUT_PLAY_MM = 0.2
#: The least a nut may be across its corners (ISO 4032: 1.13 times its least width across the flats). In a pocket that wide
#: such a nut turns; one with sharp corners turns from flats / cos 30 up.
NUT_CORNERS_MM = {"M2": 4.32, "M2.5": 5.45, "M3": 6.01, "M4": 7.66, "M5": 8.79, "M6": 11.05, "M8": 14.38}
#: How far from its size (mm) a hole still counts as that size.
NEAR_MM = 0.05
#: How much narrower than CNC Kitchen's an insert's hole may be: ruthex asks for that.
INSERT_LESS_MM = 0.1
#: From how many degrees on a face that leans is told: a smaller lean a screw pulls flat.
LEAN_DEG = 1.0
#: How much wider than an insert asks for a hole may be and still be told beside it: about what a print takes away again.
INSERT_MORE_MM = 0.3
#: A single number behind the size below this (mm) is the thread's pitch, from this on the screw's length.
PITCH_BELOW_MM = 2.0
#: What is said once of a hole whose pocket lies behind a thin layer (``holes.BRIDGE_MM``).
BRIDGED = "material that thin can be a layer printed as a bridge, to be drilled through after the print"
#: How far past a screw's narrowest and widest hole (mm) a hole is still judged for it.
REACH_MM = 0.3


def _or(words: Sequence[str]) -> str:
    return " or ".join(filter(None, (", ".join(words[:-1]), words[-1])))


def find(name: str) -> str:
    """The table's name for a size as it is written: ``m3``, ``3``, ``M3x0.5`` and ``M3x12`` are all ``M3``. A
    ``ValueError`` names the sizes there are."""
    said = str(name).strip().upper().replace(",", ".").partition("X")[0].strip()
    said = said if said.startswith("M") else f"M{said}"
    if said.endswith(".0"):
        said = said[:-2]
    if said not in TABLE:
        raise ValueError(f"no hardware size {name!r}; there are: {', '.join(TABLE)}")
    return said


def length(name: str) -> Optional[float]:
    """The screw's length in a size as it is written: 12 for ``M3x12`` and ``M3x0.5x12``, None for ``M3`` and for
    ``M3x0.5``, whose number is the pitch. A ``ValueError`` where it can't be read."""
    said = [s.strip() for s in str(name).strip().upper().replace(",", ".").split("X")[1:]]
    try:
        numbers = [float(s) for s in said]
    except ValueError:
        numbers = [math.nan]
    if not all(0 < n < math.inf for n in numbers) or len(numbers) > 2:
        raise ValueError(f"{name!r}: write a screw as M3, M3x12 or M3x0.5x12 (thread, pitch, length in mm)")
    return numbers[-1] if len(numbers) == 2 or numbers and numbers[0] >= PITCH_BELOW_MM else None


def sizes(name: str, printed: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """A size's holes and pockets: each row's ``what``, ``mm`` across as it must be on the print, ``deep_mm`` where
    something goes into it, the ``source`` and, with ``printed`` (``records.printed_change``), ``draw_mm``: what to draw so
    that the printer's own miss leaves that size."""
    size = find(name)
    t = TABLE[size]
    close, normal, loose = t["clearance"]
    play = normal - t["d"]                     # a screw that can move this far in its hole takes its head along
    rows: List[Dict[str, Any]] = [
        dict(what="clearance hole, close", mm=close, source="ISO 273"),
        dict(what="clearance hole, normal", mm=normal, source="ISO 273"),
        dict(what="clearance hole, loose", mm=loose, source="ISO 273"),
        dict(what="hole to cut the thread in", mm=t["thread"], source="diameter less pitch")]
    for head, label, standard in (("socket", "socket head pocket", "ISO 4762"), ("button", "button head pocket", "ISO 7380-1")):
        if t[head]:
            across, high = t[head]
            rows.append(dict(what=label, mm=across + play, deep_mm=high, source=f"{standard} head {across:g}, and the normal hole's play"))
    if t["countersunk"]:
        across, _ = t["countersunk"]
        older = 2 * t["d"]                     # the DIN 7991 head, still sold under the newer number
        rows.append(dict(what="countersink, 90 degrees", mm=across, deep_mm=(across - normal) / 2,
                         source=f"ISO 10642, sharp edge, down to the normal hole; an older DIN 7991 head, {older:g} across, "
                                f"sits {(across - older) / 2:.2f} deeper"))
    flats, thick = t["nut"]
    rows.append(dict(what="nut pocket, across the flats", mm=flats + NUT_PLAY_MM, deep_mm=thick,
                     source=f"ISO 4032 nut {flats:g}, {NUT_PLAY_MM:g} play; {(flats + NUT_PLAY_MM) / math.cos(math.pi / 6):.2f} across the corners"))
    across, thick = t["washer"]
    rows.append(dict(what="washer pocket", mm=across + play, deep_mm=thick, source=f"ISO 7089 washer {across:g}, and the normal hole's play"))
    for outside, hole, wall, lengths in t["insert"]:
        said = [f"{v:g}" for v in lengths]
        rows.append(dict(what=f"hole for an insert {outside:g} wide", mm=hole,
                         source=f"CNC Kitchen; the insert {_or(said)} long, its hole "
                                f"1 deeper, {wall:g} of wall around it; ruthex asks for up to 0.1 less"))
    for row in rows:
        row["mm"] = round(row["mm"], 3)
        if "deep_mm" in row:
            row["deep_mm"] = round(row["deep_mm"], 3)
        if printed is not None:
            row["draw_mm"] = round(row["mm"] - printed["hole_mm"], 2)
    return {"schema": "maceff_agentcad.hardware/1", "size": size, "pitch_mm": t["pitch"], "rows": rows,
            **({"printed": {k: printed.get(k) for k in _PRINTED}} if printed is not None else {})}


def told(found: Mapping[str, Any]) -> List[str]:
    """``sizes`` as lines of text."""
    from maceff_agentcad.records import told_left_out

    printed = found.get("printed")
    lines = [f"{found['size']} (pitch {found['pitch_mm']:g}), mm across:"]
    for row in found["rows"]:
        deep = f" x {row['deep_mm']:g} deep" if "deep_mm" in row else ""
        draw = f" -> draw {row['draw_mm']:.2f}" if printed else ""
        lines.append(f"  {row['what']:<29} {row['mm']:>5.2f}{deep}{draw}   ({row['source']})")
    if printed:
        lines.append(f"drawn for {_whose(printed)}")
        lines += told_left_out(printed)
        if "hole" in printed["disagree"]:
            lines.append("  the holes measured disagree: go by the sizes near this one (maceff_agentcad records measured)")
    else:
        lines.append("These are the sizes wanted on the print, and a printed hole comes out smaller than drawn: "
                     "--printed LIBRARY says what to draw, from sizes measured on your prints")
    return lines


def _least(mm: float, limit: float) -> bool:
    """Whether a width read from a part reaches a limit: one drawn just there is read a hair off it."""
    return mm >= limit - 1e-6


def _most(mm: float, limit: float) -> bool:
    """Whether a width read from a part stays within a limit, in the same way."""
    return mm <= limit + 1e-6


def _in_the_hole(t: Mapping[str, Any], across: float) -> Tuple[str, str]:
    """What the screw does in a hole this wide: a word for a program, and the same said."""
    close, normal, loose = t["clearance"]
    if not _least(across, t["thread"] - NEAR_MM):
        return "narrow", f"too narrow: {t['thread']:g} is the hole to cut its thread in"
    if _most(across, t["thread"] + max(0.2 * t["pitch"], NEAR_MM)):      # close to where a nut's thread may still begin
        return "thread", f"its thread can be cut here ({t['thread']:g} wanted)"
    if _most(across, t["d"]):
        return "between", f"neither: too wide for a good thread ({t['thread']:g}), too narrow for the screw to pass"
    if not _least(across, close - NEAR_MM):
        return "binds", f"binds: {close:g} is the least it passes freely"
    if _most(across, loose + NEAR_MM):
        name, mm = [c for c in zip(("close", "normal", "loose"), t["clearance"]) if _least(across, c[1] - NEAR_MM)][-1]
        return "passes", f"passes, as in a {name} hole ({mm:g})"
    return "wide", f"passes with {across - t['d']:.2f} of play, more than in a loose hole ({loose:g})"


def _inserts(t: Mapping[str, Any], across: float, deep: float, through: bool) -> List[Tuple[float, Tuple[float, ...], List[float]]]:
    """The inserts a hole this wide takes: how wide each is, its usual lengths, and those there is depth for."""
    return [(outside, lengths, [v for v in lengths if v + (0 if through else 1) <= deep + 1e-6]) for outside, hole, _, lengths in t["insert"]
            if _least(across, hole - INSERT_LESS_MM) and _most(across, hole + NEAR_MM)]


def _insert(t: Mapping[str, Any], across: float, deep: float, through: bool, change: float = 0.0) -> List[str]:
    """Which inserts a hole takes, or how far it is off: a little wide, or drawn right and printed narrower by ``change``."""
    out = []
    for outside, lengths, fit in _inserts(t, across, deep, through):
        room = [f"{v:g}" for v in fit]
        out.append(f"takes an insert {outside:g} wide" + (f", {_or(room)} long" if room else
                   f", but is only {deep:.3g} deep: the shortest is {lengths[0]:g} long" + ("" if through else ", and its hole 1 deeper")))
    if out:
        return out
    # said of a print only, and first: it was drawn for that insert. As drawn, a hole this wide may be meant for anything
    small = [f"{hole - across:.2f} narrower as printed than an insert {outside:g} wide wants ({hole:g})" for outside, hole, _, _ in t["insert"]
             if change < 0 and _least(across - change, hole - INSERT_LESS_MM) and _most(across - change, hole + NEAR_MM)]
    return small or [f"{across - hole:.2f} wider than an insert {outside:g} wide wants ({hole:g})" for outside, hole, _, _ in t["insert"]
                     if across > hole and _most(across, hole + INSERT_MORE_MM)]


def _past(skin: float) -> str:
    return f" behind {skin:.2f} of material," if skin else ""


def _below(mm: float) -> str:
    return "flush" if abs(mm) < NEAR_MM else f"{mm:.2f} below the face" if mm > 0 else f"standing {-mm:.2f} out"


def _joined(hole: Mapping[str, Any], narrow: Mapping[str, Any]) -> Tuple[Mapping[str, Any], Dict[int, float]]:
    """The hole as it is once the thin layers before its pockets are drilled through, and by ``id`` which steps lay behind how much."""
    skins: Dict[int, float] = {}
    for b in hole.get("behind") or []:
        over = b["hole"]
        if narrow is not hole["steps"][-1 if b["above"] else 0]:
            continue
        skins.update({id(p): b["skin"] for p in over["steps"]})
        hole = {**hole, "steps": sorted([*hole["steps"], *over["steps"]], key=lambda p: p["low"]), "low": min(hole["low"], over["low"]),
                "high": max(hole["high"], over["high"]),
                "open": [hole["open"][0], over["open"][1]] if b["above"] else [over["open"][0], hole["open"][1]]}
    return hole, skins


def _stands(room: float) -> str:
    return f"something stands in it {max(room, 0.0) / 2:.2f} from the hole's axis"


def _heads(t: Mapping[str, Any], across: float, hole: Mapping[str, Any], narrow: Mapping[str, Any], change: float) -> Tuple[List[str], List[Dict[str, Any]]]:
    """What the wider steps of a hole take: a head in a round pocket, a countersunk one in a cone that opens outward.
    And where those heads sit: from which end (``above``), and how deep below its face a screw's length begins; ``head`` is
    None where something stands in the way of every head."""
    out, play = [], max(across - t["d"], 0.0)         # a screw in its own thread stays in the middle
    hole, skins = _joined(hole, narrow)
    seats: List[Dict[str, Any]] = []
    for p in hole["steps"]:
        if p is narrow:
            continue
        above = p["low"] >= narrow["high"] - 1e-3
        outer, inner = (p["r_high"], p["r_low"]) if above else (p["r_low"], p["r_high"])
        past = _past(skins.get(id(p), 0.0))
        past = past and "," + past
        deep = (hole["high"] - p["low"]) if above else (p["high"] - hole["low"])
        on_the_way = [q for q in hole["steps"] if (q["low"] >= p["high"] - 1e-3 if above else q["high"] <= p["low"] + 1e-3)]
        if hole["open"][1 if above else 0] is False or any(min(q["r_low"], q["r_high"]) < outer - 1e-3 for q in on_the_way):
            continue                               # a ring inside the hole, or a closed end: nothing gets there
        free = min((q["clear"] for q in (p, *on_the_way) if q.get("clear") is not None), default=math.inf)
        room = 2 * free + change                   # a head turns round the screw's axis, so what stands in its pocket counts from there
        if p["kind"] == "cylinder" and p["r_low"] > narrow["r_low"] + 1e-3:
            wide = 2 * p["r_low"] + change
            inserts = _insert(t, wide, p["high"] - p["low"], True, change) if free == math.inf else []
            out += [f"its {wide:.2f} pocket{past} {words if words.startswith('takes') else 'is ' + words}" for words in inserts]
            if t["d"] < wide and _most(wide, t["clearance"][2] + NEAR_MM) and not inserts:
                continue                           # the screw's own way into its thread, no pocket
            took, kept_out = [], []
            for head in ("socket", "button"):
                if t[head] and _least(wide, t[head][0]) and not _least(room, t[head][0]):
                    kept_out.append(f"a {head} head needs {t[head][0] / 2:.2f}")
                elif t[head] and _least(wide, t[head][0]):
                    rubs = "" if _least(wide, t[head][0] + play - NEAR_MM) else f", tight: {t[head][0] + play:.2f} lets it follow the screw"
                    took.append(f"a {head} head, {_below(deep - t[head][1])}{rubs}")
            least = min(t[h][0] for h in ("socket", "button") if t[h])
            if took:
                seats.append({"above": above, "deep": deep, "head": f"with its head in the {wide:.2f} pocket"})
                out.append(f"its {wide:.2f} pocket{past} takes {'; '.join(took)}" + (f"; {_stands(room)}: {kept_out[0]}" if kept_out else ""))
            elif kept_out:
                seats.append({"above": above, "deep": deep, "head": None})
                out.append(f"its {wide:.2f} pocket{past} takes no head: {_stands(room)}, {' and '.join(kept_out)}")
            elif not inserts:
                out.append(f"its {wide:.2f} pocket{past} takes no head: the smallest is {least:g} across")
        elif p["kind"] == "cone" and outer > inner and abs(inner - narrow["r_low"]) < 1e-3 and t["countersunk"]:
            wide, head = 2 * outer + change, t["countersunk"][0]
            if not _least(wide, (across + head) / 2):
                continue                           # a broken edge, no seat for a head
            bore = min((2 * min(q["r_low"], q["r_high"]) + change for q in on_the_way), default=head)
            if not _least(bore, head - NEAR_MM):
                out.append(f"its {wide:.2f} countersink lies under a {bore:.2f} bore: only a head narrower than that gets in, and a countersunk one "
                           f"is up to {head:g} across")
                continue
            if not _least(room, head):
                seats.append({"above": above, "deep": deep, "head": None})
                out.append(f"its {wide:.2f} countersink takes no head: {_stands(room)}, a countersunk head needs {head / 2:.2f}")
                continue
            angle = 2 * math.degrees(math.atan2(outer - inner, p["high"] - p["low"]))
            sunk = (wide - head) / 2 + deep - (p["high"] - p["low"])
            if abs(angle - 90) < 2:
                seats.append({"above": above, "deep": sunk, "head": "with a countersunk head"})
            out.append(f"its {wide:.2f} countersink takes a countersunk head, {_below(sunk)}" if abs(angle - 90) < 2 else
                       f"its countersink is {angle:.3g} degrees: a metric countersunk head is 90")
    return out, seats


def _in_the_way(size: str, x: Mapping[str, Any], change: float) -> str:
    """What is to be said of a nut's pocket or slot that something stands in, so that the nut doesn't go in; "" where it does."""
    flats, thick = TABLE[size]["nut"]
    if x.get("clear") is not None and not _least(2 * x["clear"] + change, flats):
        return f"takes no nut: something stands in it that leaves {2 * x['clear'] + change:.2f} across the flats, and the nut is {flats:g}"
    if "free" in x and x["free"] < x["high"] - x["low"] - REACH_MM and not _least(x["free"] + 1e-3, thick):       # measured to less than that
        left = f"leaves {x['free']:.2f} of its height, and the nut is {thick:g} thick" if x["free"] > NEAR_MM else "closes it"
        return f"takes no nut: something stands in the way that {left}"
    return ""


def _nut(size: str, hole: Mapping[str, Any], change: float) -> List[str]:
    """What the six-sided pockets at a hole's ends are to the screw's nut."""
    out, (flats, thick) = [], TABLE[size]["nut"]
    sharp = flats / math.cos(math.pi / 6)

    def held(wide):
        return (f"lets the nut ({flats:g}) turn" if _least(wide, sharp) else f"takes the nut, which may turn in it ({NUT_CORNERS_MM[size]:g} across its corners at least)"
                if _least(wide, NUT_CORNERS_MM[size]) else f"takes the nut with {max(wide - flats, 0):.2f} of play")
    for x in hole.get("hexagons") or []:
        wide = x["flats"] + change
        pocket = f"its six-sided pocket, {wide:.2f} across the flats,{_past(x['skin'])}"
        if not _least(wide, flats):
            out.append(f"{pocket} is too narrow for the nut ({flats:g})")
            continue
        if stands := _in_the_way(size, x, change):
            out.append(f"{pocket} {stands}")
            continue
        turns = held(wide)
        if x["way"] is not None and not _least(x["way"] + change, sharp):
            where = "is closed inside the part" if x["way"] == 0 else f"is reached only through {x['way'] + change:.2f}, and the nut is {sharp:.2f} across its corners"
            out.append(f"{pocket} {turns}, but {where}: the nut has to go in during the print")
        else:
            out.append(f"{pocket} {turns}, {_below(abs(x['mouth'] - x['floor']) - thick)}")
    for x in hole.get("nut_slots") or []:
        wide, high = x["width"] + change, x["high"] - x["low"]
        if not (_least(wide, flats - REACH_MM) and _most(wide, sharp + REACH_MM)) or not x["roof"] and not _least(high, thick / 2):
            continue                               # a channel of the part, not a nut's
        slot = f"its {'slot' if x['roof'] else 'channel'} from {' and '.join(sorted(_way(w)[0] for w in x['from']))}, {wide:.2f} wide and {high:.2f} high,{_past(x['skin'])}"
        if not _least(wide, flats):
            out.append(f"{slot} is too narrow for the nut ({flats:g})")
        elif x["roof"] and not _least(high, thick):
            out.append(f"{slot} is too low for the nut ({thick:g} thick)")
        elif not _least(x["room"] + change, flats):
            out.append(f"{slot} ends too close behind the hole: the nut ({flats:g}) doesn't get over it")
        elif stands := _in_the_way(size, x, change):
            out.append(f"{slot} {stands}")
        else:
            out.append(f"{slot} {held(wide)}" + (f" and {max(high - thick, 0):.2f} along the screw" if x["roof"] else f", {_below(high - thick)}"))
    return out


def _nuts(size: str, hole: Mapping[str, Any], change: float) -> List[Dict[str, Any]]:
    """Where the nut lies that a hole's pockets, slots and channels take: at which end (``above``), where along the axis
    it begins, on the screw's side, and whether something in there keeps it out (``kept_out``)."""
    flats, thick = TABLE[size]["nut"]
    sharp = flats / math.cos(math.pi / 6)
    out = []
    for x in hole.get("hexagons") or []:
        if _least(x["flats"] + change, flats):
            out.append({"above": x["floor"] >= hole["high"] - 1e-3, "at": x["floor"], "kept_out": bool(_in_the_way(size, x, change))})
    for x in hole.get("nut_slots") or []:
        wide, high = x["width"] + change, x["high"] - x["low"]
        if _least(wide, flats) and _most(wide, sharp + REACH_MM) and _least(x["room"] + change, flats) and _least(high, thick if x["roof"] else thick / 2):
            above = x["low"] >= hole["high"] - 1e-3
            out.append({"above": above, "at": x["low"] if above else x["high"], "kept_out": bool(_in_the_way(size, x, change))})
    return out


def tilted(t: Mapping[str, Any], hole: Mapping[str, Any], above: bool) -> str:
    """What is to be said where the face round a hole's end leans, so that a head or a nut lies on one edge; "" where not."""
    lean = hole["leans"]()[1 if above else 0] if "leans" in hole else None
    if lean is None or lean < LEAN_DEG:
        return ""
    across = min(t[h][0] for h in ("socket", "button") if t[h])
    return f"the face leans {lean:.3g} degrees: a head lies on one edge, {across * math.tan(math.radians(lean)):.2f} over the face at the other"


def _room(size: str, hole: Mapping[str, Any], narrow: Mapping[str, Any], change: float, verdict: str) -> List[str]:
    """Where material beside the hole leaves the smallest head, or a nut, no room on the face: at each end that has no pocket for it."""
    t = TABLE[size]
    if verdict not in ("passes", "wide", "thread") or _inserts(t, 2 * narrow["r_low"] + change, math.inf, True):
        return []                                  # on an insert's hole lies the other part
    heads = sorted((t[h][0] / 2, t[h][1], h) for h in ("socket", "button") if t[h])
    flat, corner = t["nut"][0] / 2, t["nut"][0] / math.cos(math.pi / 6) / 2
    taken = [s["above"] for s in _heads(t, 2 * narrow["r_low"] + change, hole, narrow, change)[1]]
    taken += [x["low"] >= hole["high"] - 1e-3 for x in (*(hole.get("hexagons") or []), *(hole.get("nut_slots") or []))]
    out = []
    for above in (True, False):
        if above not in taken and (leans := tilted(t, hole, above)):
            out.append(f"at its {_way(hole['axis'] if above else tuple(-x for x in hole['axis']))[0]} end {leans}")
        wall = hole["walls"]()[1 if above else 0]
        # a slot or a gap with less than two screws' widths before the end is no face a head or a nut is put on
        if wall is None or above in taken or wall["roof"] is not None and wall["roof"] < 2 * t["d"]:
            continue

        def near(high):
            """The nearest material beside something this high on the face."""
            return min((x for over, x in wall["away"].items() if over < high), default=math.inf)

        tight = [(h, across, name) for across, h, name in heads if near(h) < across - 1e-3]
        lacks, seen = [f"a {name} head needs {across:.2f}" for _, across, name in tight[:1]], [near(h) for h, _, _ in tight[:1]]
        if tight and len(tight) < len(heads):
            lacks[0] += f" (a {next(name for _, _, name in heads if name != tight[0][2])} head has room under it)"
        beside = near(t["nut"][1])
        if verdict != "thread" and beside < corner - 1e-3:
            seen.append(beside)
            lacks.append(f"a nut needs {flat:.2f}" if beside < flat - 1e-3 else f"a nut needs {corner:.2f} to be turned")
        if lacks:
            side = _way(hole["axis"] if above else tuple(-x for x in hole["axis"]))[0]
            out.append(f"at its {side} end material stands {min(seen):.2f} from its axis: {', '.join(lacks)}")
    return out


def _round_inserts(t: Mapping[str, Any], hole: Mapping[str, Any], narrow: Mapping[str, Any], change: float) -> List[str]:
    """Where the material round a hole that takes an insert, or is a little wide for one, is thinner than the insert asks
    for. What a hole was drawn wider than the insert's counts as material: a print gives it back."""
    out = []
    for h in [hole, *(b["hole"] for b in hole.get("behind") or [])]:
        for p in h["steps"]:
            wide = 2 * p["r_low"] + change
            if p["kind"] != "cylinder":
                continue
            takes = {outside for outside, *_ in _inserts(t, wide, math.inf, True)}
            asks = [(bore, wall) for outside, bore, wall, lengths in t["insert"] if lengths[0] <= p["high"] - p["low"] + 1e-6
                    and (outside in takes if takes else wide > bore and _most(wide, bore + INSERT_MORE_MM))]
            if not asks:
                continue
            least = h["shell"](p["low"], p["high"], p["r_low"])
            bore, wall = max(asks, key=lambda x: x[1] + x[0] / 2)
            if least + max(0.0, p["r_low"] - bore / 2) < wall - 1e-3:
                out.append(f"only {least:.2f} of material round its {wide:.2f} {'hole' if p is narrow else 'pocket'} at the thinnest: an insert wants {wall:g}"
                           + ("" if takes else f" round a hole of {bore:g}"))
    return out


def _into_inserts(t: Mapping[str, Any], whole: Mapping[str, Any], narrow: Mapping[str, Any], change: float, above: bool, into, tip: float) -> str:
    """How far a screw's end at ``tip`` gets into the inserts a hole takes, each set flush with the mouth of its step: from
    the side it is set from, or from behind. ``into`` turns a place on the axis into a depth from where the screw comes."""
    reached: Dict[str, List[float]] = {}
    for p in whole["steps"]:
        if p["kind"] != "cylinder":
            continue
        ends = [whole["open"][0] is not False, whole["open"][1] is not False]
        if p is narrow:
            blind = not ends[0] and p is whole["steps"][0] or not ends[1] and p is whole["steps"][-1]
            set_above = above if all(ends) else ends[1]
        else:
            blind, set_above = False, p["low"] >= narrow["high"] - 1e-3
            if not ends[1 if set_above else 0]:
                continue
        mouth = into(p["high"] if set_above else p["low"])
        for _, _, fit in _inserts(t, 2 * p["r_low"] + change, p["high"] - p["low"], not blind):
            for v in fit:
                got = tip - (mouth if set_above is above else mouth - v)
                how = "goes through" if got >= v - 1e-6 else f"reaches {got:.2f} into" if got > 0.005 else "doesn't reach"
                reached.setdefault(how, []).append(v)
    return "".join(f"; it {how} an insert {_or([f'{v:g}' for v in sorted(set(lengths))])} long" for how, lengths in reached.items())


def _reach(size: str, long: float, over: float, hole: Mapping[str, Any], narrow: Mapping[str, Any], change: float, verdict: str) -> List[str]:
    """How far a screw this long gets in a hole it passes or cuts its thread in, by where its head can sit: in the hole's own
    pocket or on its face, with ``over`` of another part under it."""
    if verdict not in ("passes", "wide", "thread"):
        return []
    t, nuts = TABLE[size], _nuts(size, hole, change) if verdict != "thread" else []
    seats = _heads(t, 2 * narrow["r_low"] + change, hole, narrow, change)[1]
    whole, _ = _joined(hole, narrow)
    filled = [x["low"] >= hole["high"] - 1e-3 for x in (*(hole.get("hexagons") or []), *(hole.get("nut_slots") or []))]
    filled += [s["above"] for s in seats if s["head"] is None]
    seats = [s for s in seats if s["head"] is not None]
    ends = [above for above in (True, False) if whole["open"][1 if above else 0] is not False and above not in filled]
    # what is free before each end, for the screw to be put in straight
    before = {True: (hole["stops"][1], whole["high"]), False: (hole["stops"][0], whole["low"])}
    room = {above: math.inf if before[above][0] is None else abs(before[above][0] - before[above][1]) - over for above in ends}
    if ends and max(room.values()) < long - 1e-6:
        return [f"there is only {max(0.0, *room.values()):.2f} of room in front of this hole: a screw {long:g} long doesn't get in"]
    ends = [above for above in ends if room[above] >= long - 1e-6]
    if over or not any(s["above"] in ends for s in seats):
        face = f"with its head on {over:g} of another part" if over else "with its head on the face"
        seats = [{"above": above, "deep": -over, "head": face} for above in ends]
    told: List[Tuple[bool, str]] = []
    for seat in seats:
        above = seat["above"]
        if above not in ends:
            continue
        face, way = (whole["high"], -1.0) if above else (whole["low"], 1.0)

        def into(at):
            return (at - face) * way

        tip, stop = seat["deep"] + long, hole["stops"][0 if above else 1]
        last = whole["steps"][0 if above else -1]
        if stop is not None and last["kind"] == "cone" and whole["open"][0 if above else 1] is False:
            stop = last["high"] if above else last["low"]          # the drill's point has no room for the screw's end
        nut = next((n for n in nuts if n["above"] is not above), None)
        if nut and nut["kept_out"]:
            continue                               # nothing holds the screw there
        start = into(narrow["high"] if above else narrow["low"])
        end = into(whole["low"] if above else whole["high"])
        if stop is not None and tip > into(stop) + NEAR_MM:
            what = f"is {tip - into(stop):.2f} too long: it meets material before its head sits"
        elif nut:
            past = tip - into(nut["at"]) - t["nut"][1]
            what = f"goes through the nut, {max(past, 0):.2f} past it" if past >= -1e-6 else \
                f"ends {-past:.2f} short of the nut's far side" if -past < t["nut"][1] else f"doesn't reach the nut: {-past:.2f} short of its far side"
        elif verdict == "thread":
            held = min(tip - start, narrow["high"] - narrow["low"])
            what = f"has {held:.2f} of its thread in the hole" if held > 0 else f"doesn't reach the hole for its thread: {-held:.2f} short"
        elif stop is not None and abs(into(stop) - end) < NEAR_MM:
            what = f"ends {max(end - tip, 0):.2f} above the bottom"
        else:
            what = f"stands {tip - end:.2f} out at the far side" if tip >= end else f"ends {end - tip:.2f} inside the hole"
        if not nut and verdict != "thread" and not (stop is not None and tip > into(stop) + NEAR_MM):
            what += _into_inserts(t, whole, narrow, change, above, into, tip)
        if all(words != f"{seat['head']}, it {what}" for _, words in told):
            told.append((above, f"{seat['head']}, it {what}"))
    if len({above for above, _ in told}) < 2:
        return [f"{long:g} long, {words}" for _, words in told]
    # two ends with different answers are named
    side = {True: _way(hole["axis"])[0], False: _way(tuple(-x for x in hole["axis"]))[0]}
    return [f"{long:g} long from {side[above]}, {words}" for above, words in told]


def _off_an_insert(words: str) -> bool:
    return " wider than an insert " in words or " narrower as printed than an insert " in words


def cache_by_id(ask):
    """``ask`` of a hole, asked once for each: a hole is a mapping, which can't be a key itself."""
    known: Dict[int, Any] = {}

    def once(h):
        if id(h) not in known:
            known[id(h)] = ask(h)
        return known[id(h)]
    return once


def _asked(holes: Sequence[Mapping[str, Any]]) -> List[Mapping[str, Any]]:
    """The holes a screw can be asked about: a cone by itself has no width to pass."""
    return [h for h in holes if h["what"] == "slot" or h["what"] == "hole" and any(p["kind"] == "cylinder" for p in h["steps"])]


def _judged(size: str, h: Mapping[str, Any], change: float, long: Optional[float] = None, over: float = 0.0) -> Tuple[float, List[str]]:
    """A hole's width as drawn, and what is to be said of it with the verdict first; nothing for one not near the size."""
    t = TABLE[size]
    least, most = t["thread"] - REACH_MM, max([t["clearance"][2], *(i[1] for i in t["insert"])]) + REACH_MM
    round_ones = [p for p in h["steps"] if p["kind"] == "cylinder"]
    narrow = min(round_ones, key=lambda p: p["r_low"]) if round_ones else None
    drawn = 2 * narrow["r_low"] if narrow else h["width"]
    across = drawn + change
    if not (_least(across, least) and _most(across, most)):
        return drawn, []
    says = list(_in_the_hole(t, across))
    rod = h.get("rod")
    if rod is not None:                                          # the wall is this wide, and something stands in the hole
        left = max(rod + change, 0.0)                            # nothing more is said: it may stand in a head's pocket too
        word, said = _in_the_hole(t, left)
        why = f"something stands in the hole and leaves {left:.2g} of it" if h.get("neck") is None else f"the hole narrows to {left:.2f} inside"
        return drawn, ["blocked" if word == "narrow" else word, f"{why}: {said}"]
    if narrow:
        blind = h["open"][0] is False and narrow is h["steps"][0] or h["open"][1] is False and narrow is h["steps"][-1]
        says += _insert(t, across, narrow["high"] - narrow["low"], not blind, change)
        more = _heads(t, across, h, narrow, change)[0] + _nut(size, h, change)
        says += more + [BRIDGED] * any(" of material, " in w for w in more)
        says += _round_inserts(t, h, narrow, change) + _room(size, h, narrow, change, says[0])
        says += _reach(size, long, over, h, narrow, change, says[0]) if long else []
    return drawn, says


def every_size(holes: Sequence[Mapping[str, Any]], printed: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Which screws of the table each hole of a part would suit: those that pass it, or can cut their thread in it, or have an
    insert that it is for, each with all ``in_part`` says of it there. ``others`` are the widths of the holes that suit none."""
    from maceff_agentcad.holes import alike

    change = printed["hole_mm"] if printed is not None else 0.0

    @cache_by_id
    def fits(h):
        out, told = [], [(size, _judged(size, h, change)[1]) for size in TABLE]
        # a hole a little wide for one screw's insert is most often the plain hole of a larger screw
        passed = any(says and says[0] == "passes" for _, says in told)
        for size, says in told:
            insert = any(w.startswith("takes an insert") and ", but " not in w or not passed and _off_an_insert(w) and " pocket " not in w
                         for w in says)
            if insert or says and says[0] in ("passes", "thread"):
                # of a hole that suits for its insert alone nothing is said of the bare screw in it
                out.append((size, says[:1] + says[1 if says[0] in ("passes", "thread") else 2:]))
        return out

    asked = _asked(holes)
    with_it = {id(b["hole"]) for h in asked if fits(h) for b in h.get("behind") or []}    # a pocket told with its hole isn't told again
    asked = [h for h in asked if id(h) not in with_it]
    near, others = [], []
    for line, same in alike(asked, apart=lambda h: repr(fits(h))):
        drawn = _judged("M3", same[0], change)[0]
        if fits(same[0]):
            near.append({"line": line, "count": len(same), "drawn_mm": round(drawn, 3), "across_mm": round(drawn + change, 3),
                         "fits": [{"size": size, "verdict": says[0], "says": says[1:]} for size, says in fits(same[0])]})
        else:
            others += [round(drawn, 3)] * len(same)
    return {"schema": "maceff_agentcad.hardware.every/1", "sizes": list(TABLE), "holes": near, "others": sorted(others),
            **({"printed": {k: printed.get(k) for k in _PRINTED}} if printed is not None else {})}


def in_part(name: str, holes: Sequence[Mapping[str, Any]], printed: Optional[Mapping[str, Any]] = None, over: float = 0.0) -> Dict[str, Any]:
    """What a screw of this size does in each hole of a part (``holes.read_holes``): in those near its size, whether it
    passes, binds or can cut its thread, and what the wider steps take. With ``printed`` the holes are judged as they come
    out of the printer. ``others`` are the widths of the holes that are not near it, so that none is left out unsaid. A length in the name (``M3x12``) is followed from where the head sits, on
    ``over`` mm of another part where there is one."""
    from maceff_agentcad.holes import alike

    size, long = find(name), length(name)
    if not 0 <= over < math.inf:
        raise ValueError(f"--over {over:g}: the thickness of what lies under the head, in mm, can't be less than 0")
    if over and long is None:
        raise ValueError(f"--over {over:g} says what lies under the head of a screw of some length: name that too, as {size}x12")
    change = printed["hole_mm"] if printed is not None else 0.0
    near, others, with_it = [], [], []

    @cache_by_id
    def judged(h):
        return _judged(size, h, change, long, over)

    asked = _asked(holes)
    # holes alike in all but what lies at their ends are judged by themselves
    for line, same in alike(asked, apart=lambda h: " ".join(judged(h)[1])):
        drawn, says = judged(same[0])
        if says:
            near.append({"line": line, "count": len(same), "drawn_mm": round(drawn, 3), "across_mm": round(drawn + change, 3),
                         "verdict": says[0], "says": says[1:]})
            with_it += [id(b["hole"]) for h in same for b in h.get("behind") or []]
        else:
            others += [(id(h), round(drawn, 3)) for h in same]
    others = [mm for i, mm in others if i not in with_it]         # a pocket told with its hole isn't told again
    return {"schema": "maceff_agentcad.hardware.part/1", "size": size, **({"length_mm": long, "over_mm": over} if long else {}), "holes": near, "others": sorted(others),
            **({"printed": {k: printed.get(k) for k in _PRINTED}} if printed is not None else {})}


def _whose(printed: Mapping[str, Any]) -> str:
    from maceff_agentcad.records import whose

    off = round(printed["hole_mm"], 2)
    return f"{whose(printed)}: its holes come out {abs(off):.2f} mm {'large' if off > 0 else 'small'} on average"


def told_in_part(found: Mapping[str, Any]) -> List[str]:
    """``in_part`` or ``every_size`` as lines of text."""
    from maceff_agentcad.records import told_left_out

    printed, as_ = found.get("printed"), "as printed" if found.get("printed") else "as drawn"
    if "size" in found:
        no = f"not near {found['size']}"
        lines = [f"{found['size']} in the holes near its size, {as_}:"] if found["holes"] else [f"no hole of this part is near {found['size']}"]
    else:
        every = f"{found['sizes'][0]} to {found['sizes'][-1]}"
        no = f"for none of {every}"
        lines = [f"which screws of {every} the holes would suit, {as_} (a hole may as well be for a pin or a shaft):"] if found["holes"] else \
                [f"no hole of this part suits a screw of {every}"]
    for h in found["holes"]:
        lines.append(f"  {h['line']}")
        if printed:
            lines.append(f"    {h['across_mm']:.2f} across once printed")
        lines += [f"    {words}" for words in h.get("says", [])]
        for fit in h.get("fits", []):
            first, *more = fit["says"]
            lines += [f"    {fit['size']}: {first}", *(f"      {words}" for words in more)]
    if found["others"]:
        widths = sorted(set(found["others"]))
        said = ", ".join(f"{w:g}" for w in widths[:12]) + (f" and {len(widths) - 12} more widths" if len(widths) > 12 else "")
        lines.append(f"{no}: {len(found['others'])} other hole(s), {said} across")
    if printed:
        lines.append(f"judged for {_whose(printed)}")
        lines += told_left_out(printed)
        if "hole" in printed["disagree"]:
            lines.append("  the holes measured disagree: go by the sizes near this one (maceff_agentcad records measured)")
    elif found["holes"]:
        lines.append("A printed hole comes out smaller than drawn: --printed LIBRARY judges them as they come out, from sizes measured on your prints")
    return lines
