"""Print poses side by side: what each asks of the printer, for the whole part and for each surface that matters.

A pose is chosen by which surfaces may carry a support's marks and which may lie on the bed, so the numbers are
given per declared feature (``maceff_agentcad.annotate``) too. Nothing is ranked: which surface matters more is
the designer's to say.
"""

import math
from typing import Any, Dict, List, Mapping, Optional, Sequence

from maceff_agentcad import qc

#: The directions a part can be turned up by without a number.
AXES = {"x": (1.0, 0.0, 0.0), "-x": (-1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "-y": (0.0, -1.0, 0.0),
        "z": (0.0, 0.0, 1.0), "-z": (0.0, 0.0, -1.0)}


def parse_up(text: str) -> Dict[str, Any]:
    """A pose from ``z``, ``-x`` or ``0,1,1``: the direction of the part that points up."""
    word = text.strip().lower().lstrip("+")
    if word in AXES:
        return {"up": list(AXES[word])}
    try:
        up = [float(v) for v in text.split(",")]
    except ValueError:
        up = []
    if len(up) != 3 or not all(map(math.isfinite, up)) or not any(up):
        raise ValueError(f"--up takes an axis ({', '.join(AXES)}) or a direction x,y,z, not {text!r}")
    return {"up": up}


def name_of(pose: Mapping[str, Any]) -> str:
    """A pose in a few characters: ``up -x``, ``up 0,1,1``, with its spin when it has one."""
    if pose.get("matrix"):
        up = [round(float(v), 3) + 0.0 for v in pose["matrix"][2]]       # the row that gives z: what points up
    else:
        up = [float(v) for v in pose.get("up", (0.0, 0.0, 1.0))]
    size = math.sqrt(sum(v * v for v in up))
    axis = next((k for k, a in AXES.items() if all(abs(v / size - w) < 1e-6 for v, w in zip(up, a))), None)
    spin = float(pose.get("spin_deg", 0.0) or 0.0)
    return f"up {axis or ','.join(f'{v:g}' for v in up)}" + (f", spin {spin:g}" if spin else "")


def candidates(current: Optional[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """The part's own pose, then the axes that are not up in it."""
    own = dict(current or {"up": [0.0, 0.0, 1.0]})
    up = qc.pose_rotation(own)[2]
    return [own] + [{"up": list(a)} for a in AXES.values() if sum(u * v for u, v in zip(up, a)) < 1.0 - 1e-9]


def _clipped(polygon, axis: int, at: float, sign: float):
    """The part of a polygon on one side of the plane ``axis`` = ``at``."""
    out = []
    for a, b in zip(polygon, polygon[1:] + polygon[:1]):
        da, db = sign * (a[axis] - at), sign * (b[axis] - at)
        if da >= 0:
            out.append(a)
        if (da > 0 > db) or (da < 0 < db):
            t = da / (da - db)
            out.append(tuple(p + t * (q - p) for p, q in zip(a, b)))
    return out


def share_in_box(tri, box: Sequence[float], tol: float = 0.0):
    """Per triangle, how much of its area lies in ``box`` (0 to 1): a flat face can be two triangles, far larger
    than the feature on it, so asking where a triangle's centre is would give the feature all of it or nothing.

    ``tol`` is for a face that lies on a side of the box, and widens the box only across that face. Taken all round
    it would give a face that stands on its edge a strip of its neighbour."""
    import numpy as np
    low, high = tri.min(axis=1), tri.max(axis=1)
    room = np.where(high - low <= 2 * tol, tol, 0.0)
    lo, hi = np.asarray(box[:3], dtype=float) - room, np.asarray(box[3:], dtype=float) + room
    share = np.all((low >= lo) & (high <= hi), axis=1).astype(float)
    crossing = np.all((high >= lo) & (low <= hi), axis=1) & (share == 0)
    for i in np.nonzero(crossing)[0]:
        polygon = [tuple(p) for p in tri[i]]
        for axis in range(3):
            polygon = _clipped(polygon, axis, lo[i, axis], 1.0)
            polygon = _clipped(polygon, axis, hi[i, axis], -1.0)
        if len(polygon) > 2:
            p = np.asarray(polygon)
            inside = np.linalg.norm(np.cross(p[1:-1] - p[0], p[2:] - p[0]).sum(axis=0))
            whole = np.linalg.norm(np.cross(tri[i, 1] - tri[i, 0], tri[i, 2] - tri[i, 0]))
            share[i] = min(1.0, inside / whole) if whole > 0 else 0.0
    return share


def compare(mesh, poses: Sequence[Mapping[str, Any]], printer, limits: Mapping[str, Any], features=(),
            layer: float = 0.2, tol: float = 0.05) -> List[Dict[str, Any]]:
    """For each pose of ``mesh`` (as the program built it): its height and whether it fits ``printer``, the area
    the first layer covers, the area that overhangs past the limit and is no bridge, the longest bridge, and how many pieces
    start in the air, and by how many degrees the least steady body on the bed can lean before it tips (``qc.measure_standing``,
    without a brim; None where nothing has a foot). For each of ``features`` (``qc.Annotated.features``) the areas in its box, the overhang by its own limit if it has one."""
    import numpy as np
    limit = float(limits["max_overhang_deg"][0])
    shares = [(f, share_in_box(mesh.tri, f["box"], tol), float(f.get("limits", {}).get("max_overhang_deg", limit)))
              for f in features]
    rows = []
    for pose in poses:
        part = qc.posed(mesh, pose)
        area2, angle, z = qc._face_angles(part)
        area, bottom = area2 / 2.0, z <= float(part.lo[2]) + layer
        # what the first layer covers: the shadow of the faces below its top (a round part has no flat on the bed)
        far, low = math.inf, float(part.lo[2])
        shadow = area * np.sin(np.radians(np.maximum(angle, 0.0)))
        on_bed = shadow * share_in_box(part.tri, [-far, -far, low - layer, far, far, low + layer])
        bridged = qc.measure_bridges(part, layer)
        hangs = ~bottom & ~bridged["mask"]
        over = hangs & (angle > limit + qc.ANGLE_TOL)
        standing = qc.measure_standing(part, layer)
        rows.append({
            "pose": dict(pose), "name": name_of(pose), "height_mm": float(part.hi[2] - part.lo[2]),
            "fits": qc.check_build_volume(mesh.tri.reshape(-1, 3), printer, dict(pose)).severity != "error",
            "bed_mm2": float(on_bed.sum()), "overhang_mm2": float(area[over].sum()),
            "worst_deg": float(angle[over].max()) if over.any() else None,
            "longest_bridge_mm": bridged["bridges"][0]["span_mm"] if bridged["bridges"] else None,
            "air_starts": len(qc.measure_air_starts(part, layer)),
            "tips_at_deg": standing[0]["leans_deg"] if standing else None,
            "features": [{"name": f["name"], "bed_mm2": float((on_bed * share).sum()),
                          "overhang_mm2": float((area * share)[hangs & (angle > own + qc.ANGLE_TOL)].sum())}
                         for f, share, own in shares],
        })
    return rows
