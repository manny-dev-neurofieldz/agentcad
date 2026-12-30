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
    return isinstance(v, int) and not isinstance(v, bool) and v >= 1


def _is_texts(v: Any) -> bool:
    return isinstance(v, str) or isinstance(v, list) and all(isinstance(one, str) for one in v)


TEXT: Rule = ("text in quotes", lambda v: isinstance(v, str))
TEXTS: Rule = ("a list of texts", _is_texts)
YES_NO: Rule = ("true or false, without quotes", lambda v: isinstance(v, bool))
COUNT: Rule = ("a whole number of at least 1", _is_count)
WHOLE: Rule = ("a whole number of at least 0", lambda v: _is_number(v) and v >= 0 and v == int(v))
OVER_0: Rule = ("a number over 0", lambda v: _is_number(v) and v > 0)
FROM_0: Rule = ("a number of at least 0", lambda v: _is_number(v) and v >= 0)
PERCENT: Rule = ("a number from 0 to 100", lambda v: _is_number(v) and 0 <= v <= 100)

#: Table by table, the keys the package works with and what each must be. Every other key is its owner's.
RULES: Dict[str, Dict[str, Rule]] = {
    "project": {"name": TEXT, "engine": TEXT, "description": TEXT, "parts": TEXTS, "quantity": COUNT},
    "output": {"base_dir": TEXT, "sub_dir": TEXT, "image_size": COUNT, "viewer_embed_mb": FROM_0, "default_views": TEXTS},
    "print": {"material": TEXT, "layer_height": OVER_0, "infill_percent": PERCENT, "supports": YES_NO, "walls": WHOLE,
              "abrasive": YES_NO, "target": TEXT, "printer_profile": TEXT, "filament_profile": TEXT, "print_orientation": TEXT},
}
#: The tables themselves: `print = 3` is no table.
TABLES = ("maceff-agentcad", "project", "output", "print", "slice", "qc", "printers", "engine", "mates")


def mistake(data: Dict[str, Any]) -> Optional[str]:
    """The first value that is not what its key takes, as a sentence; None when there is none."""
    for table in TABLES:
        if table in data and not isinstance(data[table], dict):
            return f"{table} is a table, [{table}], not {data[table]!r}"
    for table, rules in RULES.items():
        for key, (needed, fits) in rules.items():
            value = data.get(table, {}).get(key)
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
