"""Printers: what each machine can make, by process.

A printer names its process (``fdm`` or ``resin``), its build volume (x, y, z in mm) and, for
FDM, its nozzle. Its process defaults are the limits QC applies when nothing closer to the part
sets one. Two printers are built in: the Original Prusa MK4 (FDM, 0.4 mm nozzle) and the
Formlabs Form 3 (resin). More come from a user file (``printers.toml`` in the maceff-agentcad user
config folder, ``$XDG_CONFIG_HOME/maceff-agentcad`` or ``~/.config/maceff-agentcad``) and from a project's
``[printers.<name>]`` tables; a later source replaces an earlier entry of the same name, and
every printer says where it was defined. A slicer's printer configuration (``bed_shape``,
``max_print_height``, ``nozzle_diameter``, as a sliced file carries it) describes a printer too.

Each table holds ``label``, ``process``, ``build_volume = [x, y, z]`` and, for FDM, ``nozzle_mm``. Three optional
keys say what the printer's firmware will be told about: ``nozzle_hardened`` and ``nozzle_high_flow`` (true or
false; left out means unknown, and a check that needs them says "not checked") and ``model`` (the model name
the slicer writes into its ``M862.3`` line, such as ``MK4``; a file's model may add letters, so ``MK4IS``
matches ``MK4``).
"""

import json
import math
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple

PROCESSES = ("fdm", "resin")

#: The usual extrusion width as a multiple of the nozzle (a 0.4 mm nozzle lays 0.45 mm lines).
LINE_PER_NOZZLE = 1.125


@dataclass(frozen=True)
class Printer:
    name: str
    label: str
    process: str
    build_volume: Tuple[float, float, float]
    nozzle_mm: Optional[float] = None
    source: str = "built in"
    bed_origin: Tuple[float, float] = (0.0, 0.0)    # the bed's lowest x and y: a slicer may put (0, 0) mid-bed
    nozzle_hardened: Optional[bool] = None          # None: unknown (a check that needs it says it was not checked)
    nozzle_high_flow: Optional[bool] = None         # None: unknown
    model: Optional[str] = None                     # the model name a sliced file's M862.3 line carries, e.g. "MK4"

    def matches_model(self, code: str) -> bool:
        """Whether a model code a file carries (``M862.3``, or the slicer's ``printer_model``) is this printer's:
        the registry's ``model`` or, without one, the printer's name (for choosing a printer only; a verdict needs
        ``model``), compared without case, spaces or hyphens. The file's code may add letters (``MK4IS`` and
        ``MK4S`` for ``MK4``) but not digits or dots (not ``MK40``, and ``MK3`` is not ``MK3.5``)."""
        import re
        norm = lambda t: re.sub(r"[\s\-_]+", "", t or "").upper()
        mine, theirs = norm(self.model or self.name), norm(code)
        return bool(mine) and bool(theirs) and re.fullmatch(re.escape(mine) + "[A-Z]*", theirs) is not None

    def bed_centre(self) -> Tuple[float, float]:
        """The middle of the bed, in the frame parts are placed in."""
        return (self.bed_origin[0] + self.build_volume[0] / 2.0, self.bed_origin[1] + self.build_volume[1] / 2.0)

    def defaults_layer(self) -> str:
        """How a finding names the layer these defaults come from."""
        if self.process == "fdm":
            return f"process default (fdm, {self.nozzle_mm or 0.4:g} mm nozzle)"
        return f"process default ({self.process})"

    def defaults(self) -> Dict[str, float]:
        """The process defaults: limits keyed by rule. FDM: a wall of two lines, a feature of one,
        overhangs to 45 degrees, bridges to 10 mm; resin: walls of 0.4 mm and features of 0.3 mm."""
        if self.process == "fdm":
            line = round((self.nozzle_mm or 0.4) * LINE_PER_NOZZLE, 4)
            return {"min_wall_mm": round(2 * line, 4), "min_feature_mm": line, "max_overhang_deg": 45.0,
                    "max_bridge_mm": 10.0}
        if self.process == "resin":
            return {"min_wall_mm": 0.4, "min_feature_mm": 0.3}
        return {}

    def to_dict(self) -> Dict[str, Any]:
        return {"name": self.name, "label": self.label, "process": self.process,
                "build_volume": list(self.build_volume), "bed_origin": list(self.bed_origin),
                "nozzle_mm": self.nozzle_mm, "nozzle_hardened": self.nozzle_hardened,
                "nozzle_high_flow": self.nozzle_high_flow, "model": self.model, "source": self.source,
                "defaults": self.defaults()}


BUILT_IN: Dict[str, Printer] = {
    "mk4": Printer("mk4", "Original Prusa MK4", "fdm", (250.0, 210.0, 220.0), 0.4, model="MK4"),
    "form3": Printer("form3", "Formlabs Form 3", "resin", (145.0, 145.0, 185.0)),
}


#: Whether the hint about the folder's old name was printed in this process.
_HINTED = False


def user_config_dir() -> Path:
    """The maceff-agentcad user config folder: ``$XDG_CONFIG_HOME/maceff-agentcad`` or ``~/.config/maceff-agentcad``.
    The folder's old name, ``agentcad``, is not read; when only it exists, one hint on stderr says to rename it,
    so a printer, a host login or a slicer profile kept there does not just look missing."""
    global _HINTED
    base = Path(os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config"))
    folder, old = base / "maceff-agentcad", base / "agentcad"
    if not _HINTED and not folder.exists() and old.is_dir():
        _HINTED = True
        print(f"maceff_agentcad: {old} is not read: the user config folder is now {folder}; rename it",
              file=sys.stderr)
    return folder


def from_table(name: str, table: Mapping[str, Any], source: str) -> Printer:
    """A printer from a ``[printers.<name>]`` table; an error names the table and the key."""
    process = str(table.get("process", "")).lower()
    if process not in PROCESSES:
        raise ValueError(f"printer {name} ({source}): process must be one of {', '.join(PROCESSES)}, not {process!r}")
    try:
        x, y, z = (float(v) for v in table["build_volume"])
        if isinstance(table["build_volume"], str) or any(isinstance(v, bool) for v in table["build_volume"]) or not all(math.isfinite(v) and v > 0 for v in (x, y, z)):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise ValueError(f"printer {name} ({source}): build_volume must be three numbers [x, y, z], each over 0") from None
    nozzle = table.get("nozzle_mm")
    if nozzle is not None and (isinstance(nozzle, bool) or not isinstance(nozzle, (int, float))
                               or not (math.isfinite(nozzle) and nozzle > 0)):
        raise ValueError(f"printer {name} ({source}): nozzle_mm must be a number over 0, not {nozzle!r}")
    flags = {}
    for key in ("nozzle_hardened", "nozzle_high_flow"):
        if table.get(key) is not None and not isinstance(table[key], bool):
            raise ValueError(f"printer {name} ({source}): {key} must be true or false, not {table[key]!r}")
        flags[key] = table.get(key)
    model = table.get("model")
    return Printer(name, str(table.get("label", name)), process, (x, y, z),
                   float(nozzle) if nozzle is not None else None, source, model=str(model) if model else None, **flags)


def _key(name: str) -> str:
    """A name as TOML takes it between the dots of a table: in quotes unless it is all letters, digits, - and _."""
    return name if re.fullmatch(r"[A-Za-z0-9_-]+", name) else json.dumps(name, ensure_ascii=False)


def _read_tables(path: Path) -> Dict[str, Dict[str, Any]]:
    from maceff_agentcad.config import say_near_keys, say_once, tomllib
    from maceff_agentcad.textfile import read_toml
    if tomllib is None or not path.exists():
        return {}
    if path.is_dir():
        say_once(path, "is a folder, so no printer is read from it")
        return {}
    data = read_toml(path)
    tables = data.get("printers") or {}
    for name in data:
        if name != "printers":                   # the file is for printers alone, so nothing else in it is meant for others
            inner = data[name] if isinstance(data[name], dict) else {}
            whole = inner and all(isinstance(v, dict) for v in inner.values())      # [printer.my]: the tables' own names
            named = next(iter(inner)) if whole else name if inner else "NAME"
            say_once(path, f"{name} is not read; a printer is a table [printers.{_key(named)}]")
    if not isinstance(tables, dict):
        say_once(path, "printers is not read; a printer is a table [printers.NAME]")
        return {}
    for name, table in tables.items():
        if not isinstance(table, dict):
            say_once(path, f"printers.{name} is not read; a printer is a table [printers.NAME], and {_key(name)} a line in it")
    say_near_keys(path, {"printers": tables})
    return {k: dict(v) for k, v in tables.items() if isinstance(v, dict)}


def registry(cfg=None) -> Dict[str, Printer]:
    """Every known printer: the built-ins, then the user file's, then the project's (``cfg``)."""
    reg = dict(BUILT_IN)
    user_file = user_config_dir() / "printers.toml"
    sources = [(user_file, _read_tables(user_file))]
    if cfg is not None and getattr(cfg, "printer_tables", None):
        where = getattr(cfg, "source_file", None) or Path(cfg.project_dir or "") / "maceff-agentcad.toml"
        sources.append((where, cfg.printer_tables))
    for path, tables in sources:
        for name, table in tables.items():
            try:
                reg[name] = from_table(name, table, str(path))
            except ValueError as e:
                print(f"maceff_agentcad warning: {e} (ignored)", file=sys.stderr)
    return reg


def get(name: str, cfg=None) -> Printer:
    """A printer by name; a KeyError names the known ones."""
    reg = registry(cfg)
    if name not in reg:
        raise KeyError(f"no printer named {name!r}; known: {', '.join(sorted(reg))}")
    return reg[name]


def by_label(label: str, cfg=None) -> Optional[Printer]:
    """The printer whose label matches a profile name (``[print] printer_profile``), if any."""
    wanted = (label or "").strip().lower()
    for p in registry(cfg).values():
        if wanted and p.label.lower() == wanted:
            return p
    return None


def from_slicer_config(config: Mapping[str, str], name: str = "sliced",
                       source: str = "slicer configuration") -> Printer:
    """The printer a slicer configuration describes: bed from ``bed_shape`` (its extent, and its lowest corner
    as the origin), height from ``max_print_height``, nozzle from ``nozzle_diameter`` (FDM; a sliced file
    carries all three)."""
    pts = [tuple(float(v) for v in p.split("x")) for p in str(config["bed_shape"]).split(",") if "x" in p]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    nozzle = config.get("nozzle_diameter")
    return Printer(name, str(config.get("printer_model") or config.get("printer_settings_id") or name), "fdm",
                   (max(xs) - min(xs), max(ys) - min(ys), float(config["max_print_height"])),
                   float(str(nozzle).split(",")[0]) if nozzle else None, source, (min(xs), min(ys)))
