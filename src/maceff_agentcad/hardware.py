"""Holes and pockets for metric screws, nuts, washers and heat-set inserts, as sizes to draw.

The sizes come from the standards named in each row (ISO 273, 4762, 7380-1, 10642, 4032, 7089) and, for the inserts, from
what CNC Kitchen asks for. They are the sizes wanted on the print. ``sizes`` adds to each what a printer takes away,
where prints were measured (``records.printed_change``).
"""
import math
from typing import Any, Dict, List, Mapping, Optional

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

#: What a nut's pocket has over the nut, across the flats: the nut drops in and doesn't turn.
NUT_PLAY_MM = 0.2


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
                         source=f"CNC Kitchen; the insert {' or '.join(filter(None, (', '.join(said[:-1]), said[-1])))} long, its hole "
                                f"1 deeper, {wall:g} of wall around it; ruthex asks for up to 0.1 less"))
    for row in rows:
        row["mm"] = round(row["mm"], 3)
        if "deep_mm" in row:
            row["deep_mm"] = round(row["deep_mm"], 3)
        if printed is not None:
            row["draw_mm"] = round(row["mm"] - printed["hole_mm"], 2)
    return {"schema": "maceff_agentcad.hardware/1", "size": size, "pitch_mm": t["pitch"], "rows": rows,
            **({"printed": {k: printed[k] for k in ("printer", "material", "hole_mm", "disagree")}} if printed is not None else {})}


def told(found: Mapping[str, Any]) -> List[str]:
    """``sizes`` as lines of text."""
    printed = found.get("printed")
    lines = [f"{found['size']} (pitch {found['pitch_mm']:g}), mm across:"]
    for row in found["rows"]:
        deep = f" x {row['deep_mm']:g} deep" if "deep_mm" in row else ""
        draw = f" -> draw {row['draw_mm']:.2f}" if printed else ""
        lines.append(f"  {row['what']:<29} {row['mm']:>5.2f}{deep}{draw}   ({row['source']})")
    if printed:
        off = round(printed["hole_mm"], 2)
        who = f"{printed['printer'] or 'no printer named'}, {printed['material'] or 'no material named'}"
        lines.append(f"drawn for {who}: its holes come out {abs(off):.2f} mm {'large' if off > 0 else 'small'} on average")
        if "hole" in printed["disagree"]:
            lines.append("  the holes measured disagree: go by the sizes near this one (maceff_agentcad records measured)")
    else:
        lines.append("These are the sizes wanted on the print, and a printed hole comes out smaller than drawn: "
                     "--printed LIBRARY says what to draw, from sizes measured on your prints")
    return lines
