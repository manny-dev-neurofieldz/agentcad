"""Where supports touch the part: contact found from the toolpaths themselves.

The feature type is not enough: organic supports under a sloped surface end in tips with no
"Support material interface" paths at all (measured on a real MK4 file), so a contact is any support
extrusion at layer L that lies under the object's own extrusion at one of the next layers, within the
object's line half-width. Contacts are grouped into strips (connected across neighbouring cells and layers), and
strips into bands (``join``: a support's lines lie apart, so one place it touches is many strips), each with its
object, Z range, bed-frame extent and an area estimate. Everything here is in the bed frame;
mapping a band back into the model's frame is the placement step's job.
"""

import hashlib
import math
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Callable, Dict, Hashable, List, Optional, Set, Tuple

from maceff_agentcad.gcode.model import BRIM_FEATURES, SUPPORT_FEATURES, GCodeModel
from maceff_agentcad.textfile import read_utf8

Cell = Tuple[int, int]
#: Strips of contact at most this far apart (mm) belong to one place: a support's lines are usually 2 to 2.5 mm
#: apart, and under a slope the next line touches as much higher or lower.
REACH = 3.5
#: Directions along the bed in which enclosure() looks for a way out, and how wide (mm) a cavity that opens only
#: towards the bed must be for its supports to come out that way (room for fingers or pliers).
DIRECTIONS, WIDE = 72, 20.0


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
    """Strips of contact between support extrusion and the object printed directly above it (``join`` makes the
    bands a report lists from them). "Directly above" is a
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


def join(strips: List[Band], key: Callable[[Band], Hashable] = lambda b: b.object, reach: float = REACH) -> List[Band]:
    """The strips of ``find_contacts`` as the places they make up: strips with one ``key`` whose cells come within
    ``reach`` of each other are one band. Supports are printed in lines, so without this a single ledge is dozens of
    strips, most of them smaller than any size worth listing."""
    import numpy as np

    root = list(range(len(strips)))

    def find(i: int) -> int:
        while root[i] != i:
            root[i] = root[root[i]]
            i = root[i]
        return i

    boxes: Dict[Tuple, List] = {}                 # cubes of one reach: near cells lie in the same cube or the next
    for i, s in enumerate(strips):
        pts = np.asarray(s.cells or [], float).reshape(-1, 3)
        cubes = np.floor(pts / reach).astype(int)
        for c in {tuple(c) for c in cubes.tolist()}:
            boxes.setdefault((key(s), *c), []).append((i, pts[(cubes == c).all(axis=1)]))
    steps = [(x, y, z) for x in (-1, 0, 1) for y in (-1, 0, 1) for z in (-1, 0, 1) if (x, y, z) >= (0, 0, 0)]
    for (k, cx, cy, cz), here in boxes.items():
        for x, y, z in steps:
            for i, p in here:
                for j, q in boxes.get((k, cx + x, cy + y, cz + z), ()):
                    if find(i) != find(j) and (((p[:, None] - q[None]) ** 2).sum(axis=2) <= reach ** 2).any():
                        root[find(i)] = find(j)
    groups: Dict[int, List[Band]] = {}
    for i, s in enumerate(strips):
        groups.setdefault(find(i), []).append(s)
    out = [Band(g[0].object, (min(s.layers[0] for s in g), max(s.layers[1] for s in g)),
                (min(s.z[0] for s in g), max(s.z[1] for s in g)),
                (min(s.xy_min[0] for s in g), min(s.xy_min[1] for s in g)),
                (max(s.xy_max[0] for s in g), max(s.xy_max[1] for s in g)),
                round(sum(s.area_mm2 for s in g), 1), sum(s.points for s in g),
                [c for s in g for c in s.cells or []]) for g in groups.values()]
    return sorted(out, key=lambda b: (b.object or "", b.z[0]))


def load_placement(path) -> Dict[str, Dict]:
    """A placement sidecar as {object label: {"transform", "inverse", "stl", "print_pose"}} (and
    "sha256", the STL's, in a /2), the transform taking the STL's frame to the bed (p_bed = T p_stl, row-major 4x4).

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
            out[label] = {"transform": T, "inverse": np.linalg.inv(T), "stl": inst.get("stl"), "print_pose": None,
                          "sha256": inst.get("sha256")}
        return out
    for obj in data.get("objects", []):
        for inst in obj.get("instances", []):
            T = np.eye(4)
            T[:3, 3] = inst["bed_offset"]
            out[inst["label"]] = {"transform": T, "inverse": np.linalg.inv(T), "stl": obj.get("stl"),
                                  "print_pose": obj.get("print_pose")}
    return out


_COPY = re.compile(r"(.*) \(Instance (\d+)\)")


def entry(placement: Dict[str, Dict], label: Optional[str]) -> Optional[Dict]:
    """The placement of an object as the sliced file names it, or None. Where a plate holds copies of a part, a
    slicer names them "NAME (Instance 1)", "NAME (Instance 2)", in the order the job lists them, and the sidecar
    "NAME", "NAME (2)"."""
    found = placement.get(label or "")
    copy = _COPY.fullmatch(label or "")
    if found is None and copy:
        name, k = copy[1], int(copy[2])
        found = placement.get(name if k == 1 else f"{name} ({k})")
    return found


@lru_cache(maxsize=256)
def _sha256(path: str, _mtime: int, _size: int) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def find_stl(placed: Dict, where) -> Tuple[Optional[Path], Optional[str]]:
    """(the STL a placement was made from, None), or (None, why it was not found). ``where``: a folder, or several
    folders and STL files, looked through in order. A file whose content is not what the placement recorded is
    another shape: rays across it would judge a part that was not printed, so it is not taken."""
    changed = None
    places = [Path(where)] if isinstance(where, (str, Path)) else [Path(w) for w in where]
    for place in places:
        f = place / placed["stl"] if place.is_dir() else place
        if f.name != Path(placed["stl"]).name or not f.is_file():
            continue
        st = f.stat()
        if placed.get("sha256") in (None, _sha256(str(f), st.st_mtime_ns, st.st_size)):
            return f, None
        changed = changed or f
    if changed:
        return None, f"{changed} is not the STL that was placed (it changed since): no region check"
    folders = " or ".join(str(p) for p in places if p.is_dir()) or "?"
    return None, f"STL not found under {folders}: no region check; pass --stl-root"


def to_part(entry: Dict, point) -> List[float]:
    """A bed point in the placed part's own frame."""
    import numpy as np
    return [float(v) for v in (entry["inverse"] @ np.append(np.asarray(point, dtype=float), 1.0))[:3]]


def in_object_frame(band: "Band", placement: Dict[str, Dict]) -> Optional[Dict]:
    """The band's extent in its object's STL frame (the corners of its bed box carried back through the
    placement), or None when the object has no placement: never guessed."""
    p = entry(placement, band.object)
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
    p = entry(placement, band.object)
    if not p or not band.cells:
        return None
    step = max(1, len(band.cells) // samples)
    votes: Dict[str, int] = {}
    for cell in band.cells[::step]:
        v = enclosure(to_part(p, cell), mesh, axes=p["inverse"][:3, :3].T)
        votes[v] = votes.get(v, 0) + 1
    return votes


def _bed_axes(axes):
    import numpy as np
    return np.eye(3) if axes is None else np.asarray(axes, float)[:3]


class Rays:
    """First hits of rays on a mesh. A curved part has thousands of small strips of contact and each asks for rays all
    the way round: this locator takes 4 microseconds a ray where the mesh's own ``ray_trace`` takes 70."""

    def __init__(self, mesh):
        import vtk

        self.bounds = mesh.bounds
        self._mesh = mesh if mesh.is_all_triangles else mesh.triangulate()
        self._locator = vtk.vtkStaticCellLocator()
        self._locator.SetDataSet(self._mesh)
        self._locator.BuildLocator()
        self._known_shells = None
        self._at, self._cell, self._sub = vtk.reference(0.0), vtk.reference(0), vtk.reference(0)

    @staticmethod
    def of(mesh) -> "Rays":
        return mesh if isinstance(mesh, Rays) else Rays(mesh)

    def first(self, start, end) -> Optional[Tuple[float, float, float]]:
        """Where the way from ``start`` to ``end`` first meets the mesh, or None."""
        x, local = [0.0] * 3, [0.0] * 3
        hit = self._locator.IntersectWithLine(start, end, 1e-5, self._at, x, local, self._sub, self._cell)
        return tuple(x) if hit else None

    def sealed(self, point, up, near: float = 2.0) -> bool:
        """Whether the surface within ``near`` mm above a contact point is that of a room with no opening at all: a
        closed shell of its own, inside the part, that faces the other way than its outside. What is printed in there stays."""
        end = [a + near * b for a, b in zip(point, up)]
        if self.first(point, end) is None:
            return False
        shell_of, inward = self._shells()
        return int(shell_of[self._cell.get()]) in inward

    def _shells(self):
        """(the shell each triangle belongs to, the closed shells that face inward), worked out once."""
        if self._known_shells is None:
            import numpy as np
            from scipy.sparse import coo_matrix
            from scipy.sparse.csgraph import connected_components

            corners, tri = np.asarray(self._mesh.points, float), self._mesh.faces.reshape(-1, 4)[:, 1:].astype(np.int64)
            if len(corners) > len(tri):                           # each triangle has corners of its own: join them
                corners, at = np.unique(corners.round(5), axis=0, return_inverse=True)
                tri = at.reshape(-1)[tri]
            n = len(corners)
            links = coo_matrix((np.ones(2 * len(tri)), (tri[:, [0, 1]].ravel(), tri[:, [1, 2]].ravel())), shape=(n, n))
            shell_of = connected_components(links, directed=False)[1][tri[:, 0]]
            a, b, c = (corners[tri[:, k]] - corners.mean(axis=0) for k in range(3))
            volume = np.bincount(shell_of, np.einsum("ij,ij->i", a, np.cross(b, c)) / 6)
            edges = np.sort(tri[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
            _, first, uses = np.unique(edges[:, 0] * n + edges[:, 1], return_index=True, return_counts=True)
            open_shells = set(shell_of[first[uses % 2 == 1] // 3].tolist())
            low, high = np.full((len(volume), 3), np.inf), np.full((len(volume), 3), -np.inf)
            np.minimum.at(low, np.repeat(shell_of, 3), corners[tri.ravel()])
            np.maximum.at(high, np.repeat(shell_of, 3), corners[tri.ravel()])
            outside = volume[int(np.argmax(np.where(np.isfinite(low), high - low, 0).prod(axis=1)))]    # the way the largest shell faces
            solid = volume * outside > 0                          # and a room lies inside one of these: a body turned inside
            self._known_shells = shell_of, {                      # out beside the part, or a hole that crosses its wall, doesn't
                k for k, v in enumerate(volume) if v * outside < 0 and k not in open_shells
                and (solid & (low < low[k]).all(axis=1) & (high > high[k]).all(axis=1)).any()}
        return self._known_shells


def _rays_out(point, mesh, axes, reach: float):
    """Along the bed in ``DIRECTIONS`` directions, the four axes first: where each ray first meets the part, or None."""
    import numpy as np

    p = np.asarray(point, float)
    x, y = axes[:2]
    quarter = DIRECTIONS // 4
    for k in sorted(range(DIRECTIONS), key=lambda k: (k % quarter, k)):
        t = 2 * math.pi * k / DIRECTIONS
        yield mesh.first(p, p + reach * (math.cos(t) * x + math.sin(t) * y))


def enclosure(point, mesh, reach: float = 200.0, axes=None) -> str:
    """Where a contact point sits relative to a part mesh in the same frame: "cavity" when rays along the bed (its axes
    in the mesh's frame are the rows of ``axes``; without it the mesh's own) all hit the part, whichever way they go
    (the support is walled in on every side: a bore or pocket), else "outside". Many directions, not two axes: a bore
    open at both ends is open however the part is turned on the bed.
    Only "does each ray hit" is used. A contact point is the top of a support, under the part, never inside it."""
    return "outside" if any(h is None for h in _rays_out(point, Rays.of(mesh), _bed_axes(axes), reach)) else "cavity"


def free_below(point, mesh, axes=None, reach: float = 200.0) -> bool:
    """Whether nothing of the part lies between a contact point and the bed."""
    import numpy as np

    p = np.asarray(point, float)
    return Rays.of(mesh).first(p, p - reach * _bed_axes(axes)[2]) is None


def width_below(point, mesh, axes=None, reach: float = 200.0) -> float:
    """How wide (mm) the way down to the bed is from a walled-in contact point: 0 when the part lies below it.

    The width is that of the opening, or of the narrowest place on the way there: a screw hole in the ceiling of a wide
    lid is as narrow as the hole. Close under the contact only a place at least a quarter as deep as it is wide counts,
    since a domed ceiling is narrow at its top and hides nothing."""
    import numpy as np

    p, axes, mesh = np.asarray(point, float), _bed_axes(axes), Rays.of(mesh)
    x, y, z = axes
    if not free_below(p, mesh, axes, reach):
        return 0.0
    corners = np.array([[a, b, c] for a in mesh.bounds[:2] for b in mesh.bounds[2:4] for c in mesh.bounds[4:]])
    height = float(p @ z - (corners @ z).min())
    depths, d = [0.0], 0.5
    while d < height:
        depths.append(d)
        d += max(0.5, d / 4)
    depths.append(max(0.0, height - 0.1))
    turns = [math.pi * k / 36 for k in range(36)]
    ways = np.array([math.cos(t) * x + math.sin(t) * y for t in turns])
    widths = []                                              # (depth, width) wherever it is still walled in
    for d in depths:
        hits = []
        for h in _rays_out(p - d * z, mesh, axes, reach):
            if h is None:
                break
            hits.append(h)
        else:
            across = np.asarray(hits) @ ways.T
            widths.append((d, float((across.max(axis=0) - across.min(axis=0)).min())))
    if not widths:
        return reach
    return min([widths[-1][1]] + [w for d, w in widths if d >= w / 4])


def under_part(points, mesh, axes=None, near: float = 2.0, beside: float = 0.5) -> bool:
    """Whether contact points lie under the part, as they must: nine in ten have it within ``near`` mm above, straight
    up or ``beside`` mm to a side. A support's outer line runs along the part's edge with half of it outside, which under
    a thin ledge is half of all contacts. Where they don't, the part was printed somewhere else than its placement says."""
    import numpy as np

    (x, y, z), mesh = _bed_axes(axes), Rays.of(mesh)
    aside = [0 * x] + [beside * (math.cos(k * math.pi / 4) * x + math.sin(k * math.pi / 4) * y) for k in range(8)]
    found = [any(mesh.first(q + a - 0.3 * z, q + a + near * z) is not None for a in aside)
             for q in (np.asarray(p, float) for p in points)]
    return sum(found) >= 0.9 * len(found)


class WaysDown:
    """``width_below`` for the thousands of strips a dome is touched in: contacts within ``cube`` mm share one width when
    nothing of the part lies between them, so a screw hole, or a pocket behind a thin wall, never takes its
    neighbour's."""

    def __init__(self, mesh, axes=None, cube: float = 3.0):
        self.mesh, self.axes, self.cube = Rays.of(mesh), axes, cube
        self._known: Dict[Tuple[int, ...], List[Tuple[Tuple[float, ...], float]]] = {}

    def width(self, point) -> float:
        known = self._known.setdefault(tuple(int(v // self.cube) for v in point), [])
        for other, wide in known:
            if self.mesh.first(point, other) is None:
                return wide
        known.append((tuple(point), width_below(point, self.mesh, self.axes)))
        return known[-1][1]
