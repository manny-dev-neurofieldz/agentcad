"""A key nobody reads that looks like one somebody does: `gat = true` under ``[qc]`` left the gate off, and said nothing.

A project file or a job record may hold any keys its owner wants, and many do, so an unknown key is no mistake by
itself. One that differs from a known key by a slip of the hand most likely is, and is named with the key it resembles.
"""

import difflib
from typing import Any, Dict, List, Optional

from maceff_agentcad import qc

ANY = "*"                       # a table named by its owner: [mates.<name>], [printers.<name>]
_DATUM = {"point": None, "direction": None, "normal": None}
_POSE = {"up": None, "spin_deg": None, "matrix": None}
_LIMITS = {k: None for k in ("min_wall_mm", "min_feature_mm", "max_overhang_deg", "max_bridge_mm")}
_PRINT = ("material", "layer_height", "infill_percent", "supports", "walls", "printer_profile", "filament_profile",
          "print_orientation", "notes", "target")


def _keys(*names: str) -> Dict[str, Any]:
    return dict.fromkeys(names)


#: What is read, table by table; None where nothing below is judged here (a value, or a table somebody else judges).
KNOWN: Dict[str, Any] = {
    "maceff-agentcad": _keys("version"),
    "project": _keys("name", "engine", "description", "parts", "quantity"),
    "output": _keys("base_dir", "sub_dir", "image_size", "viewer_embed_mb", "default_views"),
    "print": _keys(*_PRINT),
    "slice": None,
    "engine": None,
    "qc": {"gate": None, "printer": None, "limits": _LIMITS, "severity": _keys(*qc.RULES), "pose": _POSE},
    "printers": {ANY: _keys("process", "build_volume", "label", "nozzle_mm", "nozzle_hardened", "nozzle_high_flow", "model")},
    "mates": {ANY: {**_keys("window", "nominal_mm", "tol_mm", "parts", "counterpart", "dimensions", "insertion", "screw", "screws"),
                    "axis": _DATUM, "rim_plane": _DATUM, "key_line": _DATUM}},
    # a job record
    "job": _keys("date", "xy_size_compensation"),
    "item": {**_keys("part", "stl", "quantity", "verdict"), "pose": _POSE,
             "measured": _keys("what", "kind", "designed_mm", "measured_mm")},
    "stage": _keys("base_config"),
    "outcome": _keys("verdict", "date_printed"),
    "slicer": None,             # not read, and in many records: no slip for [slice]
}


_UNITS = {"mm", "um", "deg", "percent"}


def _adds_a_word(key: str, known: str) -> bool:
    """Whether ``key`` is a known key and a word more, `base_config_sha`: a fact its owner keeps beside the one that is
    read. A unit is no such word: `layer_height_mm` was meant to be read."""
    words, more = set(known.split("_")), set(key.split("_")) - set(known.split("_"))
    return words < set(key.split("_")) and not more <= _UNITS


def near(data: Any, known: Optional[Dict[str, Any]] = None, where: str = "") -> List[str]:
    """One line for each key in ``data`` that is not read and resembles one that is and is not there."""
    known = KNOWN if known is None else known
    found: List[str] = []
    if isinstance(data, list):                      # [[item]]: the same table several times
        for n, one in enumerate(data, 1):
            found += near(one, known, f"[{where}] {n}")
        return found
    if not isinstance(data, dict):
        return found
    for key, value in data.items():
        below = known.get(key, known.get(ANY))
        if key not in known and ANY not in known:
            free = [k for k in known if k not in data]
            amount = str(value).lstrip(" +-.")[:1].isdigit()              # `infill = "gyroid"` lacks no unit
            meant = [k for k in free if amount and k.rpartition("_")[0] == str(key).lower() and k.rpartition("_")[2] in _UNITS] \
                or difflib.get_close_matches(str(key).lower(), free, n=1, cutoff=0.81)       # `infill`: its unit is left off
            if meant and not _adds_a_word(str(key).lower(), meant[0]):
                found.append(f"{where + ' ' if where else ''}{key} is not read; is it {meant[0]}?")
        elif below:
            found += near(value, below, f"{where[:-1]}.{key}]" if where.endswith("]") else f"[{key}]")
    return found
