"""Warnings ``stage`` prints about a plate it has just written: a fragile setting, or two parts that ask
the slicer's one support threshold for opposite things. Advisory only: nothing here changes what is
written or the exit status.

The support rule (kept simple and conservative; a warning needs both parts to say what they need):

* The slicer's ``support_material_threshold`` is one number for the plate. Angles here are measured from
  vertical as QC measures them (0 a wall, 90 a face looking straight down); a support threshold raises or
  lowers the steepest overhang that is printed unsupported.
* A part *needs support at* angle ``a_on`` when it has downward faces steeper than its own overhang limit
  (``[qc.limits] max_overhang_deg``, else the printer's default): the area-weighted median angle of those faces.
* A part *needs support off* up to angle ``a_off`` when it states a looser limit than the printer's default
  and has downward faces between the two: the area-weighted median angle of those faces. A part that
  states no looser limit needs nothing off, and says nothing here.
* Two parts conflict when one needs support at an angle below the angle another needs left unsupported:
  supporting the first part's faces supports every steeper face too, the second part's among them.
* Faces on the bed, and a part with less than ``MIN_AREA_MM2`` of such faces, are ignored.
"""

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

MIN_AREA_MM2 = 4.0       # downward faces smaller than this in total are not a need


def _median_angle(angles, areas) -> Optional[float]:
    """The area-weighted median of ``angles``, or None when their total area is below MIN_AREA_MM2."""
    import numpy as np
    if not len(angles) or float(areas.sum()) < MIN_AREA_MM2:
        return None
    order = np.argsort(angles)
    cum = np.cumsum(areas[order])
    return float(np.asarray(angles)[order][int(np.searchsorted(cum, cum[-1] / 2.0))])


def support_needs(mesh, limit: float, default: float, first_layer: float = 0.2) -> Dict[str, Optional[float]]:
    """What a posed part asks of the plate's support threshold: ``on`` (angle it needs supported) and ``off``
    (angle up to which it needs support left out), each None when the part states no such need."""
    import numpy as np
    from maceff_agentcad import qc as qcmod
    area2, angle, cz = qcmod._face_angles(mesh)
    free = cz > float(mesh.lo[2]) + first_layer          # not on the bed
    area = area2 / 2.0
    beyond = free & (angle > limit + 1e-6)
    on = _median_angle(angle[beyond], area[beyond])
    off = None
    if limit > default + 1e-6:
        band = free & (angle > default + 1e-6) & (angle <= limit + 1e-6)
        off = _median_angle(angle[band], area[band])
    return {"on": on, "off": off}


def support_conflicts(needs: List[Tuple[str, Dict[str, Optional[float]]]]) -> List[str]:
    """One warning line per pair of parts one threshold cannot serve (see the module's rule)."""
    out = []
    for p, a in needs:
        for q, b in needs:
            if p == q or a["off"] is None or b["on"] is None or not b["on"] < a["off"]:
                continue
            out.append(
                f"support threshold: {q} needs support on overhangs from about {b['on']:.0f} deg, but {p} needs "
                f"overhangs up to about {a['off']:.0f} deg left unsupported (angles from vertical); no single "
                f"support_material_threshold on one plate serves both. Add a support enforcer on {q} or a "
                f"blocker on {p}, or stage the two on separate plates")
    return out


def object_overrides(job, written) -> Dict[str, Dict[str, str]]:
    """The per-object setting overrides a written job carries, by object name, from any source: the job's
    parts and the project file itself (read back, so a key a target wrote is named as written)."""
    found: Dict[str, Dict[str, str]] = {}
    for part in job.parts:
        if part.settings:
            found.setdefault(part.name, {}).update({k: str(v) for k, v in part.settings.items()})
    for path in written:
        if Path(path).suffix != ".3mf":
            continue
        try:
            from maceff_agentcad.targets import prusaslicer_3mf
            objects = prusaslicer_3mf.read_model_config(path)
        except Exception:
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
    return [f"per-object overrides ({named}): another slicer version may ignore a setting stored on one object. "
            f"Move it into the plate configuration ([slice.{target_name}]) if every part can take it, or split "
            f"the parts that need different values onto separate plates"]
