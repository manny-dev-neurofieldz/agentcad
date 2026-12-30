"""Warnings ``stage`` prints about a plate it has just written: a fragile setting, or two parts that ask
the slicer's one support threshold for opposite things. Advisory only: nothing here changes what is
written or the exit status.

The support rule (kept simple and conservative; a warning needs both parts to say what they need).
Angles are measured from vertical as QC measures them (0 a wall, 90 a face looking straight down); the
slicer's ``support_material_threshold`` is measured from horizontal (PrusaSlicer: "the most horizontal slope
that you can print"), so a message gives both and the value to set. Supports are generated for a slope below
the threshold, that is for a face turned down by more than 90 minus the threshold from vertical.

* A part *needs support at* angle ``on`` when it has downward faces further from vertical than its own
  overhang limit (``[qc.limits] max_overhang_deg``, else the printer's default): ``on`` is the lowest angle
  at which those faces' cumulative area, counted up from the limit, reaches ``MIN_AREA_MM2``.
* A part *needs support off* up to angle ``off`` when it states a looser limit than the printer's default
  and has downward faces between the two: ``off`` is the highest angle at which the area of the band's
  faces, counted down from its top, reaches ``MIN_AREA_MM2``.
* Two parts conflict when one needs support at an angle below the angle another needs left unsupported:
  supporting the first part's faces supports every face further from vertical too, the second part's among
  them.
* A part from a grid engine (``GRID_ENGINES``) is not read at all: ``grid_note`` says so.
* Faces on the bed, and a part with less than ``MIN_AREA_MM2`` of such faces, are ignored; so are a
  printer with no overhang limit (said once) and a part whose ``max_overhang`` severity is ``off``.
"""

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

#: Engines whose mesh is a marching-cubes surface of a grid. Their faces scatter widely about the true
#: angle (a 50 deg cone at grid 128 spans 15 to 62), so the lowest over-limit angle with real area is the limit
#: itself and says nothing about the part. Their parts are left out of the support check, with a note.
GRID_ENGINES = frozenset({"voxelcad"})

MIN_AREA_MM2 = 4.0       # downward faces smaller than this in total are not a need


def _binding_angle(angles, areas, from_top: bool = False) -> Optional[float]:
    """The lowest angle at which the cumulative area, counted up from the lowest, reaches MIN_AREA_MM2 (from
    the highest angle down with ``from_top``); None when the total is below it. A sliver does not set it."""
    import numpy as np
    if not len(angles) or float(areas.sum()) < MIN_AREA_MM2:
        return None
    order = np.argsort(angles)
    if from_top:
        order = order[::-1]
    cum = np.cumsum(areas[order])
    return float(np.asarray(angles)[order][int(np.searchsorted(cum, MIN_AREA_MM2 - 1e-9))])


def support_needs(mesh, limit: float, default: float, first_layer: float = 0.2) -> Dict[str, Optional[float]]:
    """What a posed part asks of the plate's support threshold: ``on`` (angle it needs supported) and ``off``
    (angle up to which it needs support left out), each None when the part states no such need."""
    import math
    import numpy as np
    from maceff_agentcad import qc as qcmod
    if not (math.isfinite(limit) and math.isfinite(default) and limit >= 0.0):
        return {"on": None, "off": None}
    area2, angle, cz = qcmod._face_angles(mesh)
    free = cz > float(mesh.lo[2]) + first_layer          # not on the bed
    area = area2 / 2.0
    beyond = free & (angle > limit + qcmod.ANGLE_TOL)
    on = _binding_angle(angle[beyond], area[beyond])
    off = None
    if limit > default + 1e-6:
        band = free & (angle > default + qcmod.ANGLE_TOL) & (angle <= limit + qcmod.ANGLE_TOL)
        off = _binding_angle(angle[band], area[band], from_top=True)
    return {"on": on, "off": off}


def skipped_note(printer_label: str) -> str:
    """Said once when the printer states no overhang limit: the support check did not run."""
    return (f"support threshold check skipped: {printer_label} states no overhang limit, so no part's need for "
            f"support can be judged")


def grid_note(names: List[str], engine: str) -> str:
    """Said once when parts of a grid engine were left out of the support check."""
    return (f"support threshold check skipped for {', '.join(names)} ({engine}): a marching-cubes mesh scatters its "
            f"face angles, so no angle can be read off it; check supports there with maceff_agentcad gcode supports")


def support_conflicts(needs: List[Tuple[str, Dict[str, Optional[float]]]], exempt=()) -> List[str]:
    """One warning line per pair of parts one threshold cannot serve (see the module's rule). A pair with a
    part in ``exempt`` (it carries its own per-object threshold, the fix) is not reported."""
    out = []
    for p, a in needs:
        for q, b in needs:
            if p in exempt or q in exempt or p == q or a["off"] is None or b["on"] is None or not b["on"] < a["off"]:
                continue
            lo, hi = 90.0 - a["off"], 90.0 - b["on"]        # the threshold must be above hi and at most lo
            out.append(
                f"support threshold: {q} needs support on overhangs from {b['on']:.0f} deg from vertical "
                f"({hi:.0f} deg from horizontal), but {p} needs overhangs up to {a['off']:.0f} deg from vertical "
                f"({lo:.0f} deg from horizontal) left unsupported. support_material_threshold is measured from "
                f"horizontal and supports slopes below it: serving {q} needs a value above {hi:.0f}, keeping {p} "
                f"bare needs at most {lo:.0f}, so no single value on one plate serves both. Add a support "
                f"enforcer on {q} or a blocker on {p}, or stage the two on separate plates")
    return out


def object_overrides(job, written, notes: Optional[List[str]] = None) -> Dict[str, Dict[str, str]]:
    """The per-object setting overrides a written job carries, by object name, from any source: the job's
    parts and the project file itself (read back, so a key a target wrote is named as written). A project
    that cannot be read back (a missing or damaged archive) is skipped and named in ``notes``; any other
    failure is a defect and surfaces."""
    import xml.etree.ElementTree as ET
    import zipfile
    from maceff_agentcad.targets import TargetError
    found: Dict[str, Dict[str, str]] = {}
    for part in job.parts:
        if part.settings:
            found.setdefault(part.name, {}).update({k: str(v) for k, v in part.settings.items()})
    for path in written:
        if Path(path).suffix != ".3mf":
            continue
        from maceff_agentcad.targets import prusaslicer_3mf
        if prusaslicer_3mf.is_plain(path):
            continue                                  # another writer's 3MF: it has no place for such overrides
        try:
            objects = prusaslicer_3mf.read_model_config(path)
        except (OSError, zipfile.BadZipFile, ET.ParseError, TargetError) as e:
            if notes is not None:
                notes.append(f"{Path(path).name} could not be read back ({e}); its per-object overrides, if any, "
                             f"are not checked")
            continue
        for obj in objects.values():
            if obj["settings"]:
                found.setdefault(obj["name"], {}).update(obj["settings"])
    return found


def override_warnings(overrides: Dict[str, Dict[str, str]], target_name: str) -> List[str]:
    """One warning naming each object and key, when there are any."""
    if not overrides:
        return []
    named = "; ".join(f"{name}: " + ", ".join(f"{k}={v}" for k, v in sorted(keys.items()))
                      for name, keys in sorted(overrides.items()))
    return [f"per-object overrides ({named}): a setting stored on one object travels with the project file only, and a slicer or version that reads the object's settings differently drops it without saying so. "
            f"Move it into the plate configuration ([slice.{target_name}]) if every part can take it, or split "
            f"the parts that need different values onto separate plates"]


#: How many drifted keys a filament warning names before it says how many more there are.
DRIFT_SHOWN = 3

#: Keys ``prusaslicer_presets.slicer_defaults`` sets itself to make its cube slice run: their "default" is ours,
#: not the slicer's, so a key the chain leaves unset is never judged against them.
SEEDED_DEFAULT_KEYS = frozenset({"layer_height", "temperature", "printer_technology"})


_QUOTED = re.compile(r'"(?:[^"\\]|\\.)*"')


def _per_extruder(value: str) -> List[str]:
    """A setting's per-extruder values as the slicer writes them: quoted strings joined by ``;`` are kept whole
    (G-code inside them has its own ``;`` and ``,``); other values split at ``,`` or ``;``."""
    if value.lstrip().startswith('"'):
        quoted = _QUOTED.findall(value)
        if quoted and not _QUOTED.sub("", value).strip(" ,;"):
            return quoted
        return [value]
    return re.split(r"[,;]", value)


def _matches(found: str, want: str, pct: bool, copies: int) -> bool:
    """Whether a base value equals the preset's, as the slicer writes values; with the same filament on
    ``copies`` extruders, a list of that many values each equal to the preset's also matches."""
    from maceff_agentcad.targets import prusaslicer_presets as presets
    if presets.canonical(found, pct) == presets.canonical(want, pct):
        return True
    parts = _per_extruder(found)
    return copies > 1 and len(parts) == copies and all(
        presets.canonical(x, pct) == presets.canonical(want, pct) for x in parts)


def filament_preset_drift(base: Dict[str, str], bundle, percent=frozenset(),
                          defaults: Optional[Dict[str, str]] = None,
                          default_source: str = "the slicer default") -> Tuple[List[str], List[str]]:
    """(warnings, notes) comparing a base configuration's filament section with the filament preset it names in
    ``filament_settings_id``. Every key a filament preset can own is judged against the preset's inherits chain,
    or, for a key the chain leaves unset, against the slicer's ``defaults`` (when given; never for the keys the
    defaults were seeded with). A key the base lacks is not judged; values compare as the slicer writes them. The
    same filament named for several extruders is compared value by value. A base that names no filament, one the
    bundle does not define, or different filaments per extruder, gets a note and no verdict."""
    from maceff_agentcad.gcode.compare import is_private
    from maceff_agentcad.targets import TargetError
    from maceff_agentcad.targets import prusaslicer_presets as presets

    raw = base.get(presets.ID_KEYS["filament"], "").strip()
    names = [n.strip().strip('"').strip() for n in raw.split(";")] if raw else []
    names = [n for n in names if n]
    where = f"{bundle.path.name} {bundle.version}".strip()
    if not names:
        return [], ["the base configuration names no filament preset (filament_settings_id); its filament "
                    "settings were not compared with one"]
    if len(set(names)) > 1:
        return [], [f"the base configuration names more than one filament ({', '.join(repr(n) for n in names)}); "
                    f"its filament settings were not compared with a preset"]
    name = names[0]
    try:
        values, ancestor, _ = bundle.resolve("filament", name)
    except TargetError:
        return [], [f"the base configuration names the filament {name!r}, which {where} does not define (a user "
                    f"preset, or another bundle version); its filament settings were not compared"]
    skip = set(presets.ID_KEYS.values()) | presets.DERIVED_KEYS | presets.STRUCTURAL_KEYS
    drift = []
    unjudged = 0
    for key in sorted(set(values) | bundle.owned_keys("filament")):
        if key in skip or is_private(key) or key not in base:
            continue
        if key in values:
            want, src = values[key], ancestor[key]
        elif defaults is not None and key in defaults and key not in SEEDED_DEFAULT_KEYS:
            want, src = defaults[key], default_source
        else:
            unjudged += 1
            continue
        if not _matches(base[key], want, key in percent, len(names)):
            drift.append((key, base[key], want, src))
    notes = []
    if unjudged:
        notes.append(f"{unjudged} filament key(s) the preset {name!r} leaves to the slicer's default were not judged "
                     f"(no slicer defaults to compare them with)")
    if not drift:
        return [], notes
    shown = "; ".join(f"{k} = {found} (the preset: {want}, from {src})" for k, found, want, src in drift[:DRIFT_SHOWN])
    more = f"; and {len(drift) - DRIFT_SHOWN} more" if len(drift) > DRIFT_SHOWN else ""
    return [f"the base configuration's filament settings differ from the preset it names, {name!r} ({where}), in "
            f"{len(drift)} key(s): {shown}{more}. The base may have been edited after it was built, or built from "
            f"another bundle version. Fix: rebuild it with `maceff_agentcad base-config`, or check these keys "
            f"against the filament on the spool"], notes
