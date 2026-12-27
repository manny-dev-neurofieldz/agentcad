"""Where supports touch the part: contact found from the toolpaths themselves.

The feature type is not enough: organic supports under a sloped surface end in tips with no
"Support material interface" paths at all (measured on a real MK4 file), so a contact is any support
extrusion at layer L that lies under the object's own extrusion at one of the next layers, within the
object's line half-width. Contacts are grouped into bands (connected across neighbouring cells and layers),
each with its object, Z range, bed-frame extent and an area estimate. Everything here is in the bed frame;
mapping a band back into the model's frame is the placement step's job.
"""

import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Set, Tuple

from maceff_agentcad.gcode.model import BRIM_FEATURES, SUPPORT_FEATURES, GCodeModel
from maceff_agentcad.textfile import read_utf8

Cell = Tuple[int, int]


@dataclass
class Band:
    object: Optional[str]
    layers: Tuple[int, int]
    z: Tuple[float, float]
    xy_min: Tuple[float, float]
    xy_max: Tuple[float, float]
    area_mm2: float
    points: int
    cells: Optional[List[Tuple[float, float, float]]] = None   # contact cell centres (bed frame, support-top z)

    def sentence(self) -> str:
        who = self.object or "the part"
        return (f"supports touch {who} at z {self.z[0]:.2f}-{self.z[1]:.2f} mm, about {self.area_mm2:.0f} mm2, "
                f"over bed x {self.xy_min[0]:.1f}-{self.xy_max[0]:.1f}, y {self.xy_min[1]:.1f}-{self.xy_max[1]:.1f}")


def _samples(points: List[Tuple[float, float]], step: float):
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        n = max(1, int(math.hypot(x1 - x0, y1 - y0) / step))
        for k in range(n):
            t = k / n
            yield x0 + (x1 - x0) * t, y0 + (y1 - y0) * t
    if points:
        yield points[-1]


def contact_distance(raw: str) -> float:
    """A support contact distance in mm: a finite number of at least 0 (0 is soluble supports printed touching
    the part). Anything else raises ValueError naming it: nan, inf or a negative gap would find no contact at
    all, a silent all-clear."""
    import math
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f"{raw!r} is not a number") from None
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{raw!r} is not a distance (a finite number of mm, 0 or more)")
    return value + 0.0                                  # -0.0 reads as 0.0


def contact_distance_from(config: Dict[str, str], default: float = 0.25) -> float:
    """The support-to-part gap a file was sliced with (its ``support_material_contact_distance``, the first value
    of a list), in mm; ``default`` when the configuration does not state one. A stated value that is not a
    distance raises ValueError naming the setting: the file cannot be read correctly."""
    raw = config.get("support_material_contact_distance", "").split(",")[0]
    if not raw.strip():
        return default
    try:
        return contact_distance(raw)
    except ValueError as e:
        raise ValueError(f"support_material_contact_distance {e}") from None


def find_contacts(model: GCodeModel, contact_distance: float = 0.25, cell: float = 0.25) -> List[Band]:
    """Contact bands between support extrusion and the object printed directly above it. "Directly above" is a
    Z window, not a layer count: the slicer leaves ``contact_distance`` (its support_material_contact_distance)
    between support and part and rounds it to layers, so a part's first layer over a support can be three or
    more thin layers up. The window is that distance plus two layer heights. In a file without object labels a
    band's ``object`` is None."""
    zs_list = [L.z for L in model.layers]
    # a file sliced without object labels names none: what isn't support, skirt or tower is then the part
    labelled = any(p.object is not None for p in model.paths)
    beside = (*SUPPORT_FEATURES, *BRIM_FEATURES, "Wipe tower")
    occupied: Dict[int, Dict[Cell, Optional[str]]] = {}
    for p in model.paths:
        if p.layer < 0 or p.feature in SUPPORT_FEATURES or (p.object is None and (labelled or p.feature in beside)):
            continue
        r = max(1, int(round(((p.width or 0.45) / 2) / cell)))
        layer = occupied.setdefault(p.layer, {})
        for x, y in _samples(p.points, cell):
            cx, cy = int(math.floor(x / cell)), int(math.floor(y / cell))
            for dx in range(-r, r + 1):
                for dy in range(-r, r + 1):
                    layer[(cx + dx, cy + dy)] = p.object
    held: Dict[int, Set[Cell]] = {}             # where support lies: only its uppermost layer under the part touches it
    for p in model.paths:
        if p.layer >= 0 and p.feature in SUPPORT_FEATURES:
            r = max(1, int(round(((p.width or 0.45) / 2) / cell)))
            for x, y in _samples(p.points, cell):
                cx, cy = int(math.floor(x / cell)), int(math.floor(y / cell))
                held.setdefault(p.layer, set()).update((cx + dx, cy + dy) for dx in range(-r, r + 1) for dy in range(-r, r + 1))
    hits: Dict[Tuple[int, int, int], Tuple[Optional[str], float]] = {}
    for p in model.paths:
        if p.feature not in SUPPORT_FEATURES or p.layer < 0:
            continue
        w = p.width or 0.45
        for x, y in _samples(p.points, cell):
            c = (int(math.floor(x / cell)), int(math.floor(y / cell)))
            z0 = zs_list[p.layer]
            h = model.layers[p.layer].height or 0.2
            k = 1
            while p.layer + k < len(zs_list) and zs_list[p.layer + k] - z0 <= contact_distance + 2 * h + 1e-6:
                above = occupied.get(p.layer + k)
                if above and c in above:
                    hits[(p.layer, c[0], c[1])] = (above[c], w)
                    break
                if c in held.get(p.layer + k, ()):
                    break
                k += 1
    # bands: connected components over (layer +-1, cell +-1)
    seen: Set[Tuple[int, int, int]] = set()
    bands: List[Band] = []
    zs = {L.index: L.z for L in model.layers}
    for start in hits:
        if start in seen:
            continue
        stack, comp = [start], []
        seen.add(start)
        while stack:
            cur = stack.pop()
            comp.append(cur)
            L, cx, cy = cur
            for dL in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    for dy in (-1, 0, 1):
                        nb = (L + dL, cx + dx, cy + dy)
                        if nb in hits and nb not in seen:
                            seen.add(nb)
                            stack.append(nb)
        objs = [hits[c][0] for c in comp]
        layers = [c[0] for c in comp]
        xs = [c[1] * cell for c in comp]
        ys = [c[2] * cell for c in comp]
        bands.append(Band(max(set(objs), key=objs.count), (min(layers), max(layers)),
                          (zs.get(min(layers), 0.0), zs.get(max(layers), 0.0)),
                          (min(xs), min(ys)), (max(xs) + cell, max(ys) + cell),
                          round(sum(hits[c][1] for c in comp) * cell, 1), len(comp),
                          [((c[1] + 0.5) * cell, (c[2] + 0.5) * cell, zs.get(c[0], 0.0)) for c in comp]))
    bands.sort(key=lambda b: (b.object or "", b.z[0]))
    return bands


def load_placement(path) -> Dict[str, Dict]:
    """A placement sidecar as {object label: {"transform", "inverse", "stl", "print_pose"}}, the
    transform taking the STL's frame to the bed (p_bed = T p_stl, row-major 4x4).

    Schema maceff_agentcad.placement/1: a bed offset per instance, the STL already in its print pose.
    Schema maceff_agentcad.placement/2: the full transform per instance (it may turn the part); its label is
    the instance's ``label`` when given, else its part's name (with the copy number after the first)."""
    import json

    import numpy as np

    data = json.loads(read_utf8(path))
    out = {}
    if data.get("schema") == "maceff_agentcad.placement/2":
        for inst in data.get("instances", []):
            label = inst.get("label") or (inst["part"] if int(inst.get("copy", 1)) == 1
                                          else f"{inst['part']} ({inst['copy']})")
            T = np.asarray(inst["transform"], dtype=float)
            out[label] = {"transform": T, "inverse": np.linalg.inv(T), "stl": inst.get("stl"), "print_pose": None}
        return out
    for obj in data.get("objects", []):
        for inst in obj.get("instances", []):
            T = np.eye(4)
            T[:3, 3] = inst["bed_offset"]
            out[inst["label"]] = {"transform": T, "inverse": np.linalg.inv(T), "stl": obj.get("stl"),
                                  "print_pose": obj.get("print_pose")}
    return out


def to_part(entry: Dict, point) -> List[float]:
    """A bed point in the placed part's own frame."""
    import numpy as np
    return [float(v) for v in (entry["inverse"] @ np.append(np.asarray(point, dtype=float), 1.0))[:3]]


def in_object_frame(band: "Band", placement: Dict[str, Dict]) -> Optional[Dict]:
    """The band's extent in its object's STL frame (the corners of its bed box carried back through the
    placement), or None when the object has no placement: never guessed."""
    p = placement.get(band.object or "")
    if not p:
        return None
    corners = [to_part(p, (x, y, z)) for x in (band.xy_min[0], band.xy_max[0])
               for y in (band.xy_min[1], band.xy_max[1]) for z in band.z]
    lo = [min(c[i] for c in corners) for i in range(3)]
    hi = [max(c[i] for c in corners) for i in range(3)]
    return {"stl": p["stl"], "x": (lo[0], hi[0]), "y": (lo[1], hi[1]), "z": (lo[2], hi[2]),
            "print_pose": p.get("print_pose")}


def band_enclosure(band: "Band", placement: Dict[str, Dict], mesh, samples: int = 40) -> Optional[Dict[str, int]]:
    """Votes of enclosure() over up to ``samples`` of the band's own contact cells, in the STL frame: the
    band's bounding-box centre is not on a long or curved band, so it is never used."""
    p = placement.get(band.object or "")
    if not p or not band.cells:
        return None
    step = max(1, len(band.cells) // samples)
    votes: Dict[str, int] = {}
    for cell in band.cells[::step]:
        v = enclosure(to_part(p, cell), mesh, axes=p["inverse"][:3, :3].T)
        votes[v] = votes.get(v, 0) + 1
    return votes


def enclosure(point, mesh, reach: float = 200.0, axes=None) -> str:
    """Where a contact point sits relative to a part mesh in the same frame: "cavity" when horizontal rays in
    +-x and +-y of the bed (the first two rows of ``axes``, the bed's axes in the mesh's frame; without it the
    mesh's own) all hit the part (the support is walled in on every side: a bore or pocket), else "outside".
    Only "does each ray hit" is used: hit counts are not, because a ray grazing a mesh edge can drop an
    intersection. A contact point is the top of a support, under the part, never inside it."""
    import numpy as np

    p = np.asarray(point, float)
    hits = []
    x, y = np.eye(3)[:2] if axes is None else np.asarray(axes, float)[:2]
    for d in (x, -x, y, -y):
        pts, _ = mesh.ray_trace(p, p + reach * d)
        hits.append(len(pts))
    return "cavity" if all(h > 0 for h in hits) else "outside"
