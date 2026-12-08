"""Layer time by height band: how long each layer takes, from the slicer's own progress lines or from the moves.

A layer that prints fast has little time to cool before the next one lands on it: interlayer bonding, warping and
overhang droop get worse. The time of one layer depends on what else is on the plate (a part alone prints each
layer faster than the same part among three others), so a slice for production is read against a reference slice.

Time sources, in order of preference:

``m73``      the slicer's ``M73 P.. R..`` lines (minutes remaining, whole minutes). A layer's time is the drop in
             the remaining time from its start to the next layer's start. Used when the file has them and the
             print is long enough (``M73_MIN_TOTAL_S``) for whole-minute steps to be small against a band.
``estimate`` the moves: distance over feedrate, travel and extrusion alike, no acceleration model, so it
             reads short on layers of many short moves. Good for ratios between slices of one part; not a
             prediction of the printer's clock.
"""

import math
from typing import Dict, List, Optional

from maceff_agentcad.gcode.model import GCodeModel

SOURCES = ("auto", "m73", "estimate")
DEFAULT_BANDS = 10
M73_MIN_TOTAL_S = 3000.0          # a whole-minute step is under 2% of a 50 minute print, 20% of a 5 minute band
DEFAULT_FACTOR = 1.5


def m73_times(model: GCodeModel) -> Optional[List[float]]:
    """Seconds per layer from the M73 remaining-time lines; None when the file lacks them."""
    if not model.layers or model.final_remaining is None or any(l.remaining_start is None for l in model.layers):
        return None
    marks = [l.remaining_start for l in model.layers] + [model.final_remaining]
    return [max(0.0, marks[i] - marks[i + 1]) for i in range(len(model.layers))]


def estimate_times(model: GCodeModel) -> List[float]:
    return [l.time_est for l in model.layers]


def layer_times(model: GCodeModel, source: str = "auto") -> Dict:
    """{"source": "m73" | "estimate" | None, "seconds": [per layer], "note": str | None}. ``auto`` takes M73 when
    the file has it and is long enough, else the estimate. ``m73`` with no usable M73 gives source None."""
    if source not in SOURCES:
        raise ValueError(f"unknown time source {source!r}; one of {', '.join(SOURCES)}")
    m73 = m73_times(model)
    note = None
    if source == "m73":
        if m73 is None:
            return {"source": None, "seconds": [], "note": "the file has no M73 remaining-time lines"}
        return {"source": "m73", "seconds": m73, "note": "M73 steps are whole minutes"}
    if source == "auto" and m73 is not None and sum(m73) >= M73_MIN_TOTAL_S:
        return {"source": "m73", "seconds": m73, "note": "M73 steps are whole minutes"}
    if m73 is not None and source == "auto":
        note = (f"M73 present but the print is {sum(m73) / 60:.0f} min, too short for whole-minute steps "
                f"(under {M73_MIN_TOTAL_S / 60:.0f} min); using the move estimate")
    elif m73 is None:
        note = "no M73 lines; times are estimated from feedrates and distances (no acceleration)"
    else:
        note = "times are estimated from feedrates and distances (no acceleration)"
    return {"source": "estimate", "seconds": estimate_times(model), "note": note}


def default_band_mm(top_z: float) -> float:
    """Band height giving at most DEFAULT_BANDS bands: top_z / 10 rounded up to 0.1 mm."""
    return max(0.1, math.ceil(top_z / DEFAULT_BANDS * 10 - 1e-9) / 10)


def bands(model: GCodeModel, seconds: List[float], band_mm: float) -> List[Dict]:
    """Per height band (edges at multiples of band_mm from z 0; a layer belongs to the band its top z falls in):
    layer count, mean and min layer time in seconds. Bands without layers are left out."""
    out: Dict[int, List[float]] = {}
    for layer, t in zip(model.layers, seconds):
        out.setdefault(int((layer.z - 1e-9) // band_mm), []).append(t)
    return [{"z_from": round(i * band_mm, 3), "z_to": round((i + 1) * band_mm, 3), "layers": len(ts),
             "mean_s": round(sum(ts) / len(ts), 1), "min_s": round(min(ts), 1)}
            for i, ts in sorted(out.items())]


def table(model: GCodeModel, source: str = "auto", band_mm: Optional[float] = None) -> Dict:
    """The record ``gcode summary --json`` carries under ``layer_time``."""
    lt = layer_times(model, source)
    top = model.layers[-1].z if model.layers else 0.0
    width = band_mm if band_mm else default_band_mm(top)
    return {"source": lt["source"], "note": lt["note"], "band_mm": round(width, 3),
            "total_s": round(sum(lt["seconds"]), 1),
            "bands": bands(model, lt["seconds"], width) if lt["source"] else []}


def _clock(seconds: float) -> str:
    return f"{seconds:.1f}"


def render_text(rec: Dict) -> List[str]:
    """The layer-time table of a summary as lines."""
    if not rec["source"]:
        return [f"  layer time: unavailable ({rec['note']})"]
    lines = [f"  layer time by {rec['band_mm']} mm band (source: {rec['source']})", f"      note: {rec['note']}",
             "      z from    z to  layers   mean s    min s"]
    for b in rec["bands"]:
        lines.append(f"      {b['z_from']:6.2f}  {b['z_to']:6.2f}  {b['layers']:6d}  {_clock(b['mean_s']):>7}  {_clock(b['min_s']):>7}")
    return lines


def compare_bands(a: Dict, b: Dict, factor: float = DEFAULT_FACTOR) -> Dict:
    """Layer time of B against A per band. ``a`` and ``b`` are ``table`` records on one band width.

    A band is flagged when B's layers are SHORTER than A's by more than ``factor`` (A mean / B mean > factor):
    a layer that finishes sooner than in the reference cools less before the next lands. B longer than A is
    never flagged; the ratio is still shown in both directions."""
    by_z = {bd["z_from"]: bd for bd in b["bands"]}
    rows = []
    for ba in a["bands"]:
        bb = by_z.get(ba["z_from"])
        ra = rb = None
        if bb and ba["mean_s"] > 0 and bb["mean_s"] > 0:
            ra, rb = round(bb["mean_s"] / ba["mean_s"], 3), round(ba["mean_s"] / bb["mean_s"], 3)
        rows.append({"z_from": ba["z_from"], "z_to": ba["z_to"], "a": ba, "b": bb,
                     "b_over_a": ra, "a_over_b": rb, "flagged": bool(rb is not None and rb > factor)})
    for bb in b["bands"]:
        if not any(r["z_from"] == bb["z_from"] for r in rows):
            rows.append({"z_from": bb["z_from"], "z_to": bb["z_to"], "a": None, "b": bb,
                         "b_over_a": None, "a_over_b": None, "flagged": False})
    rows.sort(key=lambda r: r["z_from"])
    return {"source": a["source"], "band_mm": a["band_mm"], "factor": factor,
            "rule": "flagged when B's mean layer time is shorter than A's by more than the factor (a_over_b > factor)",
            "bands": rows, "flagged": sum(r["flagged"] for r in rows)}
