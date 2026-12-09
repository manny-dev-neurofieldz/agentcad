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
    beyond = free & (angle > limit + 1e-6)
    on = _binding_angle(angle[beyond], area[beyond])
    off = None
    if limit > default + 1e-6:
        band = free & (angle > default + 1e-6) & (angle <= limit + 1e-6)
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
