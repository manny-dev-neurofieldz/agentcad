"""The values of a project file, looked at once where the file is read.

`supports = "false"` is text, and any text counts as yes: QC took the part for one printed with supports and let a
bridge pass. A value of the wrong kind is said with its file and its key before anything is worked out from it, and a
look through many projects leaves that one out.
"""

import math
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from maceff_agentcad.camera import STANDARD_PRESETS
from maceff_agentcad.textfile import FileError

#: What is needed, in words, and whether a value is that.
Rule = Tuple[str, Callable[[Any], bool]]


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _is_count(v: Any) -> bool:
    return _is_number(v) and v >= 1 and v == int(v)


def _is_texts(v: Any) -> bool:
    return isinstance(v, str) or isinstance(v, list) and all(isinstance(one, str) for one in v)


TEXT: Rule = ("text in quotes", lambda v: isinstance(v, str))
TEXTS: Rule = ("a list of texts", _is_texts)
YES_NO: Rule = ("true or false, without quotes", lambda v: isinstance(v, bool))
COLOR: Rule = ("a colour's name in quotes, or three or four numbers from 0 to 1",
               lambda v: isinstance(v, str) or isinstance(v, list) and len(v) in (3, 4) and all(_is_number(c) and 0 <= c <= 1 for c in v))
COUNT: Rule = ("a whole number of at least 1", _is_count)
WHOLE: Rule = ("a whole number of at least 0", lambda v: _is_number(v) and v >= 0 and v == int(v))
OVER_0: Rule = ("a number over 0", lambda v: _is_number(v) and v > 0)
FROM_0: Rule = ("a number of at least 0", lambda v: _is_number(v) and v >= 0)
PIXELS: Rule = ("a whole number of pixels from 16 to 16384", lambda v: _is_count(v) and 16 <= v <= 16384)
PERCENT: Rule = ("a number from 0 to 100", lambda v: _is_number(v) and 0 <= v <= 100)

#: Table by table, the keys the package works with and what each must be. Every other key is its owner's.
RULES: Dict[str, Dict[str, Rule]] = {
    "project": {"name": TEXT, "engine": TEXT, "description": TEXT, "parts": TEXTS, "quantity": COUNT},
    "output": {"base_dir": TEXT, "sub_dir": TEXT, "image_size": PIXELS, "viewer_embed_mb": FROM_0, "default_views": TEXTS},
    "print": {"material": TEXT, "layer_height": OVER_0, "infill_percent": PERCENT, "supports": YES_NO, "walls": WHOLE,
              "abrasive": YES_NO, "target": TEXT, "printer_profile": TEXT, "filament_profile": TEXT, "print_orientation": TEXT},
}
_ANY_ENGINE = {"expected_solids": WHOLE, "expected_through_holes": WHOLE, "short_edge_mm": FROM_0, "color": COLOR, "background": COLOR,
               "timeout": OVER_0, "export_timeout": OVER_0}
#: The settings of the engines that come with the package; another engine judges its own.
ENGINE_RULES: Dict[str, Dict[str, Rule]] = {
    "openscad": {**_ANY_ENGINE, "fa": OVER_0, "fs": OVER_0, "backend": TEXT, "colorscheme": TEXT, "library_path": TEXT, "binary": TEXT},
    "build123d": {**_ANY_ENGINE, "tolerance": OVER_0, "angular_tolerance": OVER_0, "edge_color": COLOR,
                  "shading": ('"smooth" or "flat"', lambda v: isinstance(v, str) and v.lower() in ("smooth", "flat"))},
    "voxelcad": {**_ANY_ENGINE, "grid": COUNT, "voxel_size": OVER_0, "warn_voxels": WHOLE, "surface_method": TEXT,
                 "lowpass_cutoff": OVER_0, "lowpass_order": COUNT, "mc_stride": COUNT, "only_largest_component": YES_NO,
                 "exact": YES_NO},
}
#: The tables themselves: `print = 3` is no table.
TABLES = ("maceff-agentcad", "project", "output", "print", "slice", "qc", "printers", "engine", "mates")


def mistake(data: Dict[str, Any]) -> Optional[str]:
    """The first value that is not what its key takes, as a sentence; None when there is none."""
    for table in TABLES:
        if table in data and not isinstance(data[table], dict):
            return f"{table} is a table, [{table}], not {data[table]!r}"
    engines = {f"engine.{name}": table for name, table in data.get("engine", {}).items() if isinstance(table, dict)}
    for table, rules in [*RULES.items(), *((f"engine.{name}", rules) for name, rules in ENGINE_RULES.items())]:
        for key, (needed, fits) in rules.items():
            value = (engines if table.startswith("engine.") else data).get(table, {}).get(key)
            if value is not None and not fits(value):
                return f"[{table}] {key} is {needed}, not {value!r}"
    views = data.get("output", {}).get("default_views") or []
    for view in [views] if isinstance(views, str) else views:
        if view not in STANDARD_PRESETS:
            return f"[output] default_views: {view!r} is no view; there are {', '.join(STANDARD_PRESETS)}"
    return None


def check(path: Path, data: Dict[str, Any]) -> None:
    """FileError for the first value in the file that can't be used."""
    said = mistake(data)
    if said:
        raise FileError(f"{path}: {said}")
