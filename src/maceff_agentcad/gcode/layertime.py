"""Layer time by height band: how long each layer takes, from the slicer's own progress lines or from the moves.

A layer that prints fast has little time to cool before the next one lands on it: interlayer bonding, warping and
overhang droop get worse. The time of one layer depends on what else is on the plate (a part alone prints each
layer faster than the same part among three others), so a slice for production is read against a reference slice.

Time sources, in order of preference:

``m73``      the slicer's ``M73 .. R..`` lines (minutes remaining, whole minutes). A band's time is the drop in the
             remaining time between the marks at its two edges, over its layer count; a single layer cannot be timed
             this way, so no minimum is reported, and a band spanning fewer than ``M73_MIN_STEPS`` minute steps is
             "not resolved", never a zero. Used when the file has them and the print is long enough
             (``M73_MIN_TOTAL_S``) for whole-minute steps to be small against a band.
``estimate`` the moves: distance over feedrate, travel and extrusion alike, no acceleration model, so it
             reads short on layers of many short moves. Good for ratios between slices of one part; not a
             prediction of the printer's clock.
"""

import argparse
import math
from typing import Dict, List, Optional

from maceff_agentcad.gcode.model import GCodeModel

SOURCES = ("auto", "m73", "estimate")
DEFAULT_BANDS = 10
M73_MIN_TOTAL_S = 3000.0          # a whole-minute step is under 2% of a 50 minute print, 20% of a 5 minute band
M73_MIN_STEPS = 3                 # a band spanning fewer minute steps than this is not resolved
DEFAULT_FACTOR = 1.5


# --- arguments ----------------------------------------------------------------------------------------------

def band_mm_arg(raw: str) -> float:
    """--band-mm: a finite number of mm above 0 (argparse refuses anything else with exit 2)."""
    try:
        v = float(raw)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{raw!r} is not a number")
    if not math.isfinite(v) or v <= 0:
        raise argparse.ArgumentTypeError(f"{raw!r} is not a finite height above 0 mm")
    return v


def factor_arg(raw: str) -> float:
    """--layer-time-factor: a finite number, at least 1 (below 1 would flag bands where B is longer)."""
    try:
        v = float(raw)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{raw!r} is not a number")
    if not math.isfinite(v) or v < 1:
        raise argparse.ArgumentTypeError(f"{raw!r} is not a finite factor of at least 1")
    return v


# --- the two time sources -----------------------------------------------------------------------------------

def m73_info(model: GCodeModel) -> Dict:
    """What M73 remaining-time lines the file has: count, the layer of the first, the first and last R in
    minutes, how often R rose, and whether any mark falls inside the print (not only in the header)."""
    marks = model.m73_marks
    values = [r for _, r in marks]
    return {"lines": len(marks), "first_layer": marks[0][0] if marks else None,
            "first_min": values[0] / 60 if marks else None, "last_min": values[-1] / 60 if marks else None,
            "rises": sum(1 for a, b in zip(values, values[1:]) if b > a),
            "in_print": any(i >= 0 for i, _ in marks), "distinct": len(set(values))}


def _starts(model: GCodeModel) -> List[Optional[float]]:
    """The remaining seconds at each layer's start: the first mark inside the layer, else the last mark before it
    (a header mark counts), else None."""
    out: List[Optional[float]] = []
    carried: Optional[float] = None
    marks = model.m73_marks
    k = 0
    while k < len(marks) and marks[k][0] < 0:
        carried = marks[k][1]
        k += 1
    header = carried                                # the mark before the first layer is its true start
    for layer in model.layers:
        first = None
        while k < len(marks) and marks[k][0] <= layer.index:
            if marks[k][0] == layer.index and first is None:
                first = marks[k][1]
            carried = marks[k][1]
            k += 1
        out.append(header if layer.index == 0 and header is not None else first if first is not None else carried)
    return out


def m73_usable(model: GCodeModel) -> bool:
    i = m73_info(model)
    return i["in_print"] and i["distinct"] >= 2


def m73_total(model: GCodeModel) -> float:
    marks = model.m73_marks
    return max(0.0, marks[0][1] - marks[-1][1]) if marks else 0.0


def _m73_note(model: GCodeModel) -> str:
    i = m73_info(model)
    where = "the first before the first layer" if i["first_layer"] < 0 else f"the first at layer {i['first_layer']}"
    parts = [f"M73 R on {i['lines']} line(s), {where}, from {i['first_min']:.0f} to {i['last_min']:.0f} min; steps are whole minutes"]
    if i["last_min"] != 0:
        parts.append(f"no final R0 (the last R is {i['last_min']:.0f} min, where the last band is taken to end)")
    if i["rises"]:
        parts.append(f"R rose {i['rises']} time(s), the slicer re-estimated; a band across a rise reads short")
    return "; ".join(parts)


def estimate_times(model: GCodeModel) -> List[float]:
    return [l.time_est for l in model.layers]


def choose(model: GCodeModel, source: str = "auto") -> Dict:
    """{"source": "m73" | "estimate" | None, "note": str}: which source reads this file, and what was found."""
    if source not in SOURCES:
        raise ValueError(f"unknown time source {source!r}; one of {', '.join(SOURCES)}")
    i = m73_info(model)
    est = "times are estimated from feedrates and distances (no acceleration)"
    if source == "m73" or source == "auto":
        if m73_usable(model) and (source == "m73" or m73_total(model) >= M73_MIN_TOTAL_S):
            return {"source": "m73", "note": _m73_note(model)}
    if source == "m73":
        why = ("the file has no M73 R lines" if not i["lines"] else
               "M73 R appears only before the first layer" if not i["in_print"] else
               f"M73 R never changes ({i['first_min']:.0f} min)")
        return {"source": None, "note": f"no usable M73 time: {why}"}
    if not i["lines"]:
        return {"source": "estimate", "note": f"no M73 R lines; {est}"}
    if not m73_usable(model):
        why = ("M73 R appears only before the first layer" if not i["in_print"] else f"M73 R never changes ({i['first_min']:.0f} min)")
        return {"source": "estimate", "note": f"{why}, so it cannot time layers; {est}"}
    if source == "auto":
        return {"source": "estimate",
                "note": (f"M73 R on {i['lines']} line(s), but the print is {m73_total(model) / 60:.0f} min, too short for "
                         f"whole-minute steps (under {M73_MIN_TOTAL_S / 60:.0f} min); {est}")}
    return {"source": "estimate", "note": est}


def layer_times(model: GCodeModel, source: str = "auto") -> Dict:
    """{"source", "seconds" (per layer; estimate only), "note"}."""
    c = choose(model, source)
    return {"source": c["source"], "note": c["note"],
            "seconds": estimate_times(model) if c["source"] == "estimate" else []}


# --- bands --------------------------------------------------------------------------------------------------

def top_z(model: GCodeModel) -> float:
    return max((l.z for l in model.layers), default=0.0)


def default_band_mm(top: float) -> float:
    """Band height giving at most DEFAULT_BANDS bands: the height over 10 rounded up to 0.1 mm."""
    return max(0.1, math.ceil(top / DEFAULT_BANDS * 10 - 1e-9) / 10)


def _groups(model: GCodeModel, band_mm: float) -> Dict[int, List[int]]:
    """Layer indices per band (edges at multiples of band_mm from z 0; a layer belongs to the band its top z falls in)."""
    out: Dict[int, List[int]] = {}
    for layer in model.layers:
        out.setdefault(int((layer.z - 1e-9) // band_mm), []).append(layer.index)
    return out


def _runs(idx: List[int]) -> List[List[int]]:
    """Runs of consecutive layer indices."""
    out: List[List[int]] = []
    for i in idx:
        if out and out[-1][-1] == i - 1:
            out[-1].append(i)
        else:
            out.append([i])
    return out


def bands(model: GCodeModel, source: str, seconds: List[float], band_mm: float) -> List[Dict]:
    """Per height band: layer count, mean and min layer time in seconds (unrounded to 6 places), and ``resolved``.
    Estimate: from each layer's moves. M73: from the marks at the band's edges; no min; a band under
    M73_MIN_STEPS steps, or without a mark at an edge, is not resolved (mean None)."""
    starts = _starts(model) if source == "m73" else []
    last = model.m73_marks[-1][1] if model.m73_marks else None
    out = []
    for key, idx in sorted(_groups(model, band_mm).items()):
        rec = {"z_from": round(key * band_mm, 9), "z_to": round((key + 1) * band_mm, 9), "layers": len(idx)}
        if source == "m73":
            dur: Optional[float] = 0.0
            for run in _runs(idx):                  # a band can hold several runs (z went back down): each from its own marks
                a = starts[run[0]]
                b = starts[run[-1] + 1] if run[-1] + 1 < len(starts) else last
                dur = None if dur is None or a is None or b is None else dur + (a - b)
            ok = dur is not None and dur >= M73_MIN_STEPS * 60
            rec.update(mean_s=round(dur / len(idx), 6) if ok else None, min_s=None, resolved=ok)
        else:
            ts = [seconds[i] for i in idx]
            rec.update(mean_s=round(sum(ts) / len(ts), 6), min_s=round(min(ts), 6), resolved=True)
        out.append(rec)
    return out


def table(model: GCodeModel, source: str = "auto", band_mm: Optional[float] = None) -> Dict:
    """The record ``gcode summary --json`` carries under ``layer_time``."""
    lt = layer_times(model, source)
    width = band_mm if band_mm else default_band_mm(top_z(model))
    src = lt["source"]
    total = m73_total(model) if src == "m73" else sum(lt["seconds"])
    return {"source": src, "note": lt["note"], "band_mm": round(width, 9), "total_s": round(total, 1),
            "bands": bands(model, src, lt["seconds"], width) if src else []}


def _clock(seconds: Optional[float]) -> str:
    return "not resolved" if seconds is None else f"{seconds:.1f}"


def render_text(rec: Dict) -> List[str]:
    """The layer-time table of a summary as lines."""
    if not rec["source"]:
        return [f"  layer time: unavailable ({rec['note']})"]
    lines = [f"  layer time by {rec['band_mm']:g} mm band (source: {rec['source']})", f"      note: {rec['note']}",
             "      z from    z to  layers   mean s    min s"]
    for b in rec["bands"]:
        mn = "-" if b["min_s"] is None else _clock(b["min_s"])
        lines.append(f"      {b['z_from']:6.2f}  {b['z_to']:6.2f}  {b['layers']:6d}  {_clock(b['mean_s']):>7}  {mn:>7}")
    return lines


def compare_bands(a: Dict, b: Dict, factor: float = DEFAULT_FACTOR) -> Dict:
    """Layer time of B against A per band. ``a`` and ``b`` are ``table`` records on one band width.

    A band is flagged when B's layers are SHORTER than A's by more than ``factor`` (A mean / B mean > factor, on the
    unrounded means): a layer that finishes sooner than in the reference cools less before the next lands. B longer
    than A is never flagged; the ratio is still shown in both directions. A band either side could not time
    (``resolved`` false) has no ratio and is counted in ``unresolved``, never read as fine."""
    by_z = {bd["z_from"]: bd for bd in b["bands"]}
    rows = []
    for ba in a["bands"]:
        bb = by_z.get(ba["z_from"])
        rows.append(_row(ba, bb, factor))
    for bb in b["bands"]:
        if not any(r["z_from"] == bb["z_from"] for r in rows):
            rows.append(_row(None, bb, factor))
    rows.sort(key=lambda r: r["z_from"])
    return {"source": a["source"], "band_mm": a["band_mm"], "factor": factor,
            "rule": "flagged when B's mean layer time is shorter than A's by more than the factor (a_over_b > factor)",
            "bands": rows, "flagged": sum(r["flagged"] for r in rows), "unresolved": sum(r["unresolved"] for r in rows)}


def _row(ba: Optional[Dict], bb: Optional[Dict], factor: float) -> Dict:
    band = ba or bb
    row = {"z_from": band["z_from"], "z_to": band["z_to"], "a": ba, "b": bb, "b_over_a": None, "a_over_b": None,
           "flagged": False, "unresolved": False}
    if ba is None or bb is None:
        return row
    ma, mb = ba["mean_s"], bb["mean_s"]
    if ma is None or mb is None:
        row["unresolved"] = True
        return row
    if mb == 0 and ma > 0:                         # B takes no time at all: the extreme of shorter
        row["flagged"] = True
    elif ma > 0 and mb > 0:
        row["b_over_a"], row["a_over_b"] = round(mb / ma, 6), round(ma / mb, 6)
        row["flagged"] = ma / mb > factor
    return row
