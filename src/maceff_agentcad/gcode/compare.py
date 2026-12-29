"""Two sliced files side by side: what changed between one slice of a part and another.

Each file is read once (``maceff_agentcad.gcode.sliced``) and described by the numbers ``gcode summary`` already
reports, plus the contact bands of the support finder and the time the file states. The record (schema
``maceff_agentcad.gcode.compare/1``) holds the description of A, of B, their difference as B minus A, and the settings
that differ. Every difference is computed from the values the record shows, rounded to the precision they have,
so a reader who subtracts the two columns gets the third.

Nothing is dropped quietly. An object in only one file is a row of its own. Contact bands under ``min_area`` are
counted apart. A file without feature comments reports its support figures as unknown rather than zero.
Settings that hold credentials or local paths are never compared and never shown.

The record::

    schema    "maceff_agentcad.gcode.compare/1"
    a, b      file (as given), format ("gcode" or "bgcode"), features_known,
              estimated_time {seconds, text} | null, layers, support_only_layers | null, top_z,
              filament {used_mm, stated_mm, stated_g, agrees}, support {share, filament_mm},
              contacts {count, area_mm2, min_area_mm2, smaller {count, area_mm2}, contact_distance_mm},
              objects {name: {filament_mm, support_share, size_mm [x, y, z] | null}}
    delta     B minus A: estimated_time {seconds, text} | null, layers, top_z, filament {used_mm, stated_mm,
              stated_g}, support {share, filament_mm}, contacts {count, area_mm2},
              objects [{name, present: "both" | "a_only" | "b_only", filament_mm, size}]
              (size: null, or how it changed: "turned", "scaled" or "other")
    settings  compared, same, in_a, in_b, differ [{key, a, b}], only_in_a [...], only_in_b [...], withheld

A value that is unknown (a time the file does not state, support in a file without feature comments) is null, and
so is every difference that needs it.
"""

from typing import Dict, List, Optional

from maceff_agentcad.gcode import check, layertime, supports
from maceff_agentcad.gcode.model import BRIM_FEATURES, SUPPORT_FEATURES
from maceff_agentcad.gcode.sliced import (FILAMENT_KEY, MASS_KEY, Sliced, format_duration, is_setting_key, stated_total,
                                   summary_record)

SCHEMA = "maceff_agentcad.gcode.compare/1"
NO_OBJECT = "(no object)"                     # the name the summary gives extrusion that belongs to no object
DEFAULT_MIN_AREA = 1.0                        # mm2: the size below which `gcode supports` hides a band
SETTINGS_SHOWN = 20                           # settings the text lists before counting the rest
VALUE_WIDTH = 36                              # characters of a setting's value the text shows
WITHHELD = "credentials and local paths are never compared or shown"
#: A file's own filament total and the total it states agree when they differ by at most the larger of AGREE_MM
#: and AGREE_SHARE of the stated total.
AGREE_MM, AGREE_SHARE = 0.5, 0.001
#: An object's size differs when a side does by more than SIZE_MM; its height, by more than a layer of either file.
SIZE_MM = 0.1


def is_private(key: str) -> bool:
    """Whether a setting holds a credential or a local path: ``check.PRIVATE_KEYS`` and the rest of the
    print-host family (an address, a port, a certificate), which a comparison of two slices has no use for."""
    return key in check.PRIVATE_KEYS or key.startswith("printhost_") or key == "print_host"


def visible_settings(config: Dict[str, str]) -> Dict[str, str]:
    """The slicer settings of a configuration that a comparison may show: statistics and private keys left out."""
    return {k: v for k, v in config.items() if is_setting_key(k) and not is_private(k)}


# --- one file -----------------------------------------------------------------------------------------------

def object_sizes(s: Sliced) -> Dict[str, List[float]]:
    """How far each object reaches along the bed's x and y and in height, in mm: the outline of its extrusion, the
    line's width included, without its supports, raft and brim."""
    under = {la.index: la.z - (la.height or 0.0) for la in s.model.layers}
    box: Dict[str, List[float]] = {}
    for p in s.model.paths:
        if p.object is None or not p.points or p.feature in SUPPORT_FEATURES or p.feature in BRIM_FEATURES:
            continue
        half = (p.width or 0.0) / 2
        xs, ys = [q[0] for q in p.points], [q[1] for q in p.points]
        lo = (min(xs) - half, min(ys) - half, under.get(p.layer, p.z))
        hi = (max(xs) + half, max(ys) + half, p.z)
        b = box.setdefault(p.object, [*lo, *hi])
        b[:3], b[3:] = map(min, b[:3], lo), map(max, b[3:], hi)
    return {name: [round(b[k + 3] - b[k], 2) for k in range(3)] for name, b in box.items()}


def support_only_layers(s: Sliced) -> int:
    """How many layers print support and nothing else: a slicer may give supports layers of their own height."""
    kinds: Dict[int, bool] = {}
    for p in s.model.paths:
        kinds[p.layer] = kinds.get(p.layer, True) and p.feature in SUPPORT_FEATURES
    return sum(kinds.values())


def size_change(a: Optional[List[float]], b: Optional[List[float]], layer: float) -> Optional[str]:
    """How an object's size changed between two files: None when it did not (or one is unknown), "turned" when the
    same three sizes lie along other axes, "scaled" when each side changed by one factor, else "other"."""
    if a is None or b is None:
        return None
    slack = (SIZE_MM, SIZE_MM, max(layer, SIZE_MM) + 1e-6)
    if all(abs(p - q) <= t for p, q, t in zip(a, b, slack)):
        return None
    if all(abs(p - q) <= slack[2] for p, q in zip(a, b)):     # too small a change to say what it was
        return "other"
    if all(abs(p - q) <= slack[2] for p, q in zip(sorted(a), sorted(b))):
        return "turned"
    if min(a) > 0:
        f = max(b) / max(a)                                  # the longest side tells the factor best
        if all(abs(p * f - q) <= t for p, q, t in zip(a, b, slack)):
            return "scaled"
    return "other"


def describe(s: Sliced, min_area: float = DEFAULT_MIN_AREA) -> Dict:
    """One file's side of the comparison."""
    rec = summary_record(s)
    known = rec["features_known"]
    used = rec["filament_used"]
    stated_mm = stated_total(s.stated, FILAMENT_KEY)
    distance = supports.contact_distance_from(s.config)
    sizes = object_sizes(s) if known else {}       # without feature comments a brim cannot be told from the part
    if known:
        bands = supports.join(supports.find_contacts(s.model, contact_distance=distance))
        kept = [b for b in bands if b.area_mm2 >= min_area]
        rest = [b for b in bands if b.area_mm2 < min_area]
        contacts: Dict = {"count": len(kept), "area_mm2": round(sum(b.area_mm2 for b in kept), 1),
                          "min_area_mm2": min_area,
                          "smaller": {"count": len(rest), "area_mm2": round(sum(b.area_mm2 for b in rest), 1)}}
        support: Dict = {"share": rec["support"]["share"],
                         "filament_mm": round(sum(p.filament for p in s.model.paths if p.feature in SUPPORT_FEATURES), 2)}
    else:                                          # no feature comments: nothing to say about supports
        contacts = {"count": None, "area_mm2": None, "min_area_mm2": min_area, "smaller": None}
        support = {"share": None, "filament_mm": None}
    contacts["contact_distance_mm"] = distance
    return {
        "file": str(s.path),
        "format": s.kind,
        "features_known": known,
        "estimated_time": rec["estimated_time"],
        "layers": rec["layers"],
        "support_only_layers": support_only_layers(s) if known else None,
        "top_z": rec["top_z"],
        "filament": {
            "used_mm": used["filament_mm"],
            "stated_mm": stated_mm,
            "stated_g": stated_total(s.stated, MASS_KEY),
            "agrees": (None if stated_mm is None
                       else abs(used["filament_mm"] - stated_mm) <= max(AGREE_MM, AGREE_SHARE * stated_mm)),
        },
        "support": support,
        "contacts": contacts,
        "objects": {name: {"filament_mm": o["filament_mm"], "support_share": o["support_share"] if known else None,
                           "size_mm": sizes.get(name)}
                    for name, o in rec["by_object"].items()},
    }


# --- the difference -----------------------------------------------------------------------------------------

def _d(a: Optional[float], b: Optional[float], digits: int) -> Optional[float]:
    """B minus A to the precision of the two values; None when either is unknown."""
    return None if a is None or b is None else round(b - a, digits)


def _seconds(side: Dict) -> Optional[int]:
    t = side["estimated_time"]
    return t["seconds"] if t else None


def delta(a: Dict, b: Dict, layer: float = 0.0) -> Dict:
    """B minus A, field by field, from two ``describe`` records; ``layer`` is the thickest layer of either file, by
    which an object's height may differ without its size having changed."""
    secs = _d(_seconds(a), _seconds(b), 0)
    rows = []
    for name in sorted(set(a["objects"]) | set(b["objects"]), key=lambda n: (n == NO_OBJECT, n)):
        in_a, in_b = name in a["objects"], name in b["objects"]
        # an object a file does not have takes no filament there
        before = a["objects"][name]["filament_mm"] if in_a else 0.0
        after = b["objects"][name]["filament_mm"] if in_b else 0.0
        rows.append({"name": name, "present": "both" if in_a and in_b else ("a_only" if in_a else "b_only"),
                     "filament_mm": round(after - before, 2),
                     "size": (size_change(a["objects"][name]["size_mm"], b["objects"][name]["size_mm"], layer)
                              if in_a and in_b else None)})
    return {
        "estimated_time": None if secs is None else {"seconds": int(secs), "text": format_duration(int(secs), True)},
        "layers": b["layers"] - a["layers"],
        "top_z": _d(a["top_z"], b["top_z"], 3),
        "filament": {
            "used_mm": _d(a["filament"]["used_mm"], b["filament"]["used_mm"], 2),
            "stated_mm": _d(a["filament"]["stated_mm"], b["filament"]["stated_mm"], 2),
            "stated_g": _d(a["filament"]["stated_g"], b["filament"]["stated_g"], 2),
        },
        "support": {"share": _d(a["support"]["share"], b["support"]["share"], 4),
                    "filament_mm": _d(a["support"]["filament_mm"], b["support"]["filament_mm"], 2)},
        "contacts": {"count": _d(a["contacts"]["count"], b["contacts"]["count"], 0),
                     "area_mm2": _d(a["contacts"]["area_mm2"], b["contacts"]["area_mm2"], 1)},
        "objects": rows,
    }


def settings_diff(a_config: Dict[str, str], b_config: Dict[str, str]) -> Dict:
    """The settings that differ between two embedded configurations: values that differ, and keys in one only."""
    a, b = visible_settings(a_config), visible_settings(b_config)
    keys = sorted(set(a) | set(b))
    differ = [{"key": k, "a": a[k], "b": b[k]} for k in keys if k in a and k in b and a[k] != b[k]]
    only_a = [{"key": k, "a": a[k], "b": None} for k in keys if k in a and k not in b]
    only_b = [{"key": k, "a": None, "b": b[k]} for k in keys if k in b and k not in a]
    return {"compared": len(keys), "same": len(keys) - len(differ) - len(only_a) - len(only_b),
            "in_a": len(a), "in_b": len(b), "differ": differ, "only_in_a": only_a, "only_in_b": only_b,
            "withheld": WITHHELD}


def layer_time(a: Sliced, b: Sliced, band_mm: Optional[float] = None, time_source: str = "auto",
               factor: float = layertime.DEFAULT_FACTOR) -> Dict:
    """Layer time per height band of both files and B against A (``layertime.compare_bands``). Both files are read
    from one source: when auto would choose differently for them, both use the estimate, and the note says so."""
    src_a, src_b = (layertime.choose(s.model, time_source)["source"] for s in (a, b))
    note = None
    if time_source == "auto" and src_a != src_b:
        time_source, note = "estimate", "the files would use different time sources (A: %s, B: %s); both use the estimate" % (src_a, src_b)
    top = max(layertime.top_z(s.model) for s in (a, b))
    width = band_mm if band_mm else layertime.default_band_mm(top)
    ta, tb = (layertime.table(s.model, time_source, width) for s in (a, b))
    out = layertime.compare_bands(ta, tb, factor)
    out.update({"source": ta["source"] if ta["source"] == tb["source"] else None, "source_a": ta["source"],
                "source_b": tb["source"], "note": "; ".join(n for n in (note, ta["note"] if ta["note"] == tb["note"] else f"A: {ta['note']}; B: {tb['note']}") if n), "band_mm": round(width, 9)})
    return out


def compare(a: Sliced, b: Sliced, min_area: float = DEFAULT_MIN_AREA, band_mm: Optional[float] = None,
            time_source: str = "auto", factor: float = layertime.DEFAULT_FACTOR) -> Dict:
    """The comparison record of two sliced files (schema maceff_agentcad.gcode.compare/1)."""
    da, db = describe(a, min_area), describe(b, min_area)
    layer = max((la.height or 0.0 for s in (a, b) for la in s.model.layers), default=0.0)
    return {"schema": SCHEMA, "a": da, "b": db, "delta": delta(da, db, layer), "settings": settings_diff(a.config, b.config),
            "layer_time": layer_time(a, b, band_mm, time_source, factor)}


# --- text ---------------------------------------------------------------------------------------------------

def _num(x: Optional[float], digits: int = 2, signed: bool = False) -> str:
    """A number to ``digits`` decimals; '-' when there is none; a plus on a positive one if asked."""
    if x is None:
        return "-"
    s = f"{x:.{digits}f}"
    if float(s) == 0:
        s = s.lstrip("-")
    return "+" + s if signed and float(s) > 0 else s


def _trim(x: Optional[float], digits: int = 3, signed: bool = False) -> str:
    """A number with the zeros after its last digit dropped ('30.4'), for values that carry no fixed precision."""
    text = _num(x, digits, signed)
    return text.rstrip("0").rstrip(".") if "." in text else text


def _percent(share: Optional[float], signed: bool = False) -> str:
    """A share as a percentage to two decimals (shares are kept to four, so the columns subtract exactly); a
    difference of shares in percentage points ('pp')."""
    if share is None:
        return "-"
    return f"{_num(share * 100, 2, True)} pp" if signed else f"{_num(share * 100, 2)}%"


def _clip(value: Optional[str], width: int = VALUE_WIDTH) -> str:
    value = "" if value is None else value
    return value if len(value) <= width else value[:width - 3] + "..."


def _table(title: str, rows: List[tuple]) -> List[str]:
    """Rows of (label, A, B, B - A[, note]) aligned in columns under a header row whose first cell is ``title``."""
    heads = ("A", "B", "B - A")
    w0 = max([len(title)] + [len(r[0]) for r in rows])
    widths = [max([len(h)] + [len(r[i + 1]) for r in rows]) for i, h in enumerate(heads)]
    out = ["  ".join([title.ljust(w0)] + [h.rjust(w) for h, w in zip(heads, widths)]).rstrip()]
    for r in rows:
        line = "  ".join([r[0].ljust(w0)] + [c.rjust(w) for c, w in zip(r[1:4], widths)])
        out.append((line + "  " + r[4] if len(r) > 4 and r[4] else line).rstrip())
    return out


def _time_cell(side: Dict) -> str:
    t = side["estimated_time"]
    return "-" if not t else t["text"]


def render_text(rec: Dict, all_settings: bool = False) -> List[str]:
    """The comparison as text: a table of A, B and B - A, the notes it needs, and the settings that differ."""
    a, b, d, st = rec["a"], rec["b"], rec["delta"], rec["settings"]
    af, bf, df = a["filament"], b["filament"], d["filament"]
    rows: List[tuple] = [
        ("estimated time", _time_cell(a), _time_cell(b), d["estimated_time"]["text"] if d["estimated_time"] else "-"),
        ("filament used (mm)", _num(af["used_mm"]), _num(bf["used_mm"]), _num(df["used_mm"], signed=True)),
        ("  stated by the file", _num(af["stated_mm"]), _num(bf["stated_mm"]), _num(df["stated_mm"], signed=True)),
    ]
    if af["stated_g"] is not None or bf["stated_g"] is not None:
        rows.append(("filament used (g), stated", _num(af["stated_g"]), _num(bf["stated_g"]),
                     _num(df["stated_g"], signed=True)))
    ac, bc, dc = a["contacts"], b["contacts"], d["contacts"]
    rows += [
        ("layers", str(a["layers"]), str(b["layers"]), _num(d["layers"], 0, True)),
        ("top height (mm)", _trim(a["top_z"]), _trim(b["top_z"]), _trim(d["top_z"], signed=True)),
        ("support share", _percent(a["support"]["share"]), _percent(b["support"]["share"]),
         _percent(d["support"]["share"], True)),
        ("support (mm)", _num(a["support"]["filament_mm"]), _num(b["support"]["filament_mm"]),
         _num(d["support"]["filament_mm"], signed=True)),
        (f"contact bands (>= {_trim(ac['min_area_mm2'], 2)} mm2)", _num(ac["count"], 0), _num(bc["count"], 0),
         _num(dc["count"], 0, True)),
        ("contact area (mm2)", _num(ac["area_mm2"], 1), _num(bc["area_mm2"], 1), _num(dc["area_mm2"], 1, True)),
    ]
    object_rows = [("  " + row["name"],
                    _num(a["objects"][row["name"]]["filament_mm"]) if row["name"] in a["objects"] else "-",
                    _num(b["objects"][row["name"]]["filament_mm"]) if row["name"] in b["objects"] else "-",
                    _num(row["filament_mm"], signed=True),
                    {"both": "", "a_only": "only in A", "b_only": "only in B"}[row["present"]])
                   for row in d["objects"]]
    lines = [f"A: {a['file']} ({a['format']})", f"B: {b['file']} ({b['format']})", ""] + _table("", rows)
    if object_rows:
        lines += [""] + _table("objects (filament, mm)", object_rows)

    lines += _size_lines(a, b, d)

    notes = []
    for label, side in (("A", a), ("B", b)):
        if side["support_only_layers"]:
            notes.append(f"{side['support_only_layers']} of {label}'s {side['layers']} layers print support alone; they "
                         "count in the layers above and make the mean layer times below shorter")
        if not side["features_known"]:
            notes.append(f"{label} carries no feature comments, so its support figures are unknown")
        if not side["estimated_time"]:
            notes.append(f"{label} states no estimated printing time")
        elif side["estimated_time"]["seconds"] is None:
            notes.append(f"{label} states a time this reader does not know ({side['estimated_time']['text']!r})")
        f = side["filament"]
        if f["agrees"] is False:
            notes.append(f"{label}'s own filament total ({_num(f['used_mm'])} mm) and the total the file states "
                         f"({_num(f['stated_mm'])} mm) disagree; find out which is wrong before trusting a number here")
    small = [(label, side["contacts"]["smaller"]) for label, side in (("A", a), ("B", b))
             if side["contacts"]["smaller"] and side["contacts"]["smaller"]["count"]]
    if small:
        notes.append("contact bands under " + _trim(a["contacts"]["min_area_mm2"], 2) + " mm2 are not counted above: "
                     + ", ".join(f"{s['count']} in {label} ({_num(s['area_mm2'], 1)} mm2)" for label, s in small)
                     + " (--min-area 0 counts them)")
    if notes:
        lines += [""] + [f"note: {n}" for n in notes]
    return lines + [""] + _layer_time_lines(rec["layer_time"]) + [""] + _settings_lines(st, all_settings)


def _size_lines(a: Dict, b: Dict, d: Dict) -> List[str]:
    """The objects whose size differs, with what the difference is; nothing when all agree."""
    rows = []
    for row in d["objects"]:
        if not row["size"]:
            continue
        sa, sb = (side["objects"][row["name"]]["size_mm"] for side in (a, b))
        what = {"turned": "turned: the same sizes along other axes",
                "scaled": f"scaled by {max(sb) / max(sa):.4g}", "other": ""}[row["size"]]
        rows.append((row["name"], *(" x ".join(_num(v, 1) for v in s) for s in (sa, sb)), what))
    if not rows:
        return []
    w = [max(len(r[k]) for r in rows) for k in range(3)]
    return ["", "sizes that differ (mm along the bed's x and y, and height; without supports and brim)"] + [
        f"  {n.ljust(w[0])}  {sa.rjust(w[1])} -> {sb.ljust(w[2])}  {what}".rstrip() for n, sa, sb, what in rows]


def _layer_time_lines(lt: Dict) -> List[str]:
    """The per-band layer times of A and B and their ratio, the harmful direction flagged."""
    if not lt["source"]:
        return [f"layer time: unavailable (A: {lt['source_a']}, B: {lt['source_b']}; {lt['note']})"]
    head = (f"layer time by {lt['band_mm']:g} mm band (source: {lt['source']}); "
            f"flagged where B's layers are shorter than A's by over x{_trim(lt['factor'], 2)}")
    out = [head, f"note: {lt['note']}", "      z from    z to  A layers  A mean s  B layers  B mean s   B/A    A/B"]
    for r in lt["bands"]:
        a, b = r["a"], r["b"]
        def cell(x):
            if not x:
                return f"{'-':>8}  {'-':>8}"
            return f"{x['layers']:8d}  " + (f"{x['mean_s']:8.1f}" if x["mean_s"] is not None else f"{'n/r':>8}")
        cells = (cell(a), cell(b))
        ratios = (f"{r['b_over_a']:6.2f} {r['a_over_b']:6.2f}" if r["b_over_a"] is not None else f"{'-':>6} {'-':>6}")
        out.append(f"      {r['z_from']:6.2f}  {r['z_to']:6.2f}  {cells[0]}  {cells[1]}  {ratios}"
                   + ("  SHORTER in B" if r["flagged"] else "  not resolved" if r["unresolved"] else ""))
    out.append(f"{lt['flagged']} of {len(lt['bands'])} band(s) flagged"
               + (f"; {lt['unresolved']} not resolved (too few M73 minute steps to time them)" if lt["unresolved"] else ""))
    return out


def _settings_lines(st: Dict, all_settings: bool) -> List[str]:
    n_diff = len(st["differ"]) + len(st["only_in_a"]) + len(st["only_in_b"])
    if not st["in_a"] or not st["in_b"]:               # nothing on one side: a list of "only in" would say nothing
        bare = [label for label, n in (("A", st["in_a"]), ("B", st["in_b"])) if not n]
        return [f"settings: {' and '.join(bare)} {'carries' if len(bare) == 1 else 'carry'} no slicer configuration, "
                f"so there is nothing to compare ({st['in_a']} settings in A, {st['in_b']} in B)"]
    if not n_diff:
        return [f"settings: none differ ({st['compared']} compared; {st['withheld']})"]
    out = [f"settings that differ: {n_diff} of {st['compared']} compared ({st['withheld']})"]
    groups = (("", st["differ"], lambda r: f"{_clip(r['a'])} -> {_clip(r['b'])}"),
              ("only in A:", st["only_in_a"], lambda r: _clip(r["a"])),
              ("only in B:", st["only_in_b"], lambda r: _clip(r["b"])))
    budget = n_diff if all_settings else SETTINGS_SHOWN
    width = max(len(r["key"]) for _, rows, _ in groups for r in rows)
    shown = 0
    for title, rows, show in groups:
        take = rows[:max(0, budget - shown)]
        if take and title:
            out.append(title)
        out += [f"  {r['key'].ljust(width)}  {show(r)}" for r in take]
        shown += len(take)
    if shown < n_diff:
        out.append(f"... and {n_diff - shown} more (--all-settings lists every one; --json carries them all)")
    return out
