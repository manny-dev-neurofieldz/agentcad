"""RECOVER and COMPARE: section loops, arc fits, an inventory, and a comparison.

Two exchange formats carry everything between these tools, so any probe can
feed any comparison:

``loops.json``   {"source": str, "planes": [{"plane": "y=3.2", "loops": [{"edges": [
                 {"type": "line"|"circle"|"bspline"|..., "start": [x,y,z], "end": [x,y,z],
                  "length": L, "center": [x,y,z]|null, "radius": r|null, "sweep_deg": a|null,
                  "via": [x,y,z]|null, "midpoint": [x,y,z]}],
                 "closed": bool, "n_edges": n, "length": L, "fit": {...}|null,
                 "arcs": {...}  (only with --arcs; see maceff_agentcad.curves)}]}]}
                 ``via`` is a point a quarter of the way along a circular edge: start, via, end fix the
                 direction the arc is traversed, which the two end points alone cannot for a semicircle or a
                 full circle.
                 ``midpoint`` is the point half way along any edge (the overlays draw an arc through it).
``points.json``  {"source": str, "sampler": {"kind": "tessellation", "tolerance": t}, "points": [[x,y,z], ...]}

A cap an instrument applies is printed with its value; none is silent
(a forty-loop cap once hid nineteen rack teeth). Cylindrical faces report
their axis, never their centroid (a centroid read as an axis rotated a part
by ninety degrees). B-rep sources (build123d programs, STEP) are probed
exactly; mesh sources (STL, or the other engines' exports) only in the
sampled compartment, and the output says which. The two exceptions read a
mesh's own triangles and say so: section loops of an STL (``mesh_section_plane``,
the tessellation's section) and ``maceff_agentcad.rays`` (lines through a mesh).
"""

import contextlib
import functools
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from maceff_agentcad import whole
from maceff_agentcad.extent import volume_of
from maceff_agentcad.params import BadValue, numbers
from maceff_agentcad.textfile import Damaged, FileError

# --- shapes -------------------------------------------------------------------

def _b3d():
    from maceff_agentcad.engines.build123d_worker import _bootstrap
    return _bootstrap()


@contextlib.contextmanager
def naming_the_line(path: str):
    """A program's own failure as one sentence with the file and the line it came from, not a traceback through
    the kernel; what was not raised in the program passes unchanged."""
    from maceff_agentcad.engines.build123d_worker import _last_line
    from maceff_agentcad.engines.subprocess_worker import place_in_source

    try:
        yield
    except FileError:
        raise
    except Exception as e:
        place = place_in_source(e, path)
        if not place:
            raise
        raise FileError(f"{_last_line(e)}{place}") from e


#: The kinds of file a part is read from.
PART_KINDS = (".step", ".stp", ".py", ".stl")


def part_file(source: Path) -> Path:
    """The path of a part file, or a FileError when it is no file or of no kind a part is read from."""
    source = Path(source)
    if source.is_dir():
        raise FileError(f"{source} is a folder: a part is a build123d program, a STEP file or an STL")
    if not source.is_file():
        raise FileError(f"{source}: no such file")
    if source.suffix.lower() not in PART_KINDS:
        raise FileError(f"{source}: a part is a build123d program (.py), a STEP file (.step, .stp) or an STL (.stl), "
                        "told by the end of its name")
    return source


def load_shape(source: Path, defines: Optional[Dict[str, str]] = None):
    """A build123d shape from a STEP file or a build123d program (in-process).

    Programs follow the engine contract (build(**params) or a named product);
    they run in this process because a probe is a diagnostic the caller
    watches, not a session step.
    """
    from maceff_agentcad.engines.build123d_worker import _execute, _harvest, in_source_folder
    from maceff_agentcad.engines.kernelwatch import watching
    from maceff_agentcad.engines.subprocess_worker import place_in_source

    b3d = _b3d()
    source = Path(source)
    if source.suffix.lower() in (".step", ".stp"):
        if defines:
            print(f"maceff_agentcad: -D ignored: {source.name} is a STEP file, which has no parameters", file=sys.stderr)
        return _import_step(b3d, source)
    if source.suffix.lower() == ".py":
        warnings: List[str] = []
        path = str(source.absolute())
        with in_source_folder(path), naming_the_line(path), watching(path, lambda said: print(
                f"maceff_agentcad probe: {said}", file=sys.stderr)):           # build() runs there too, as in the worker
            namespace = _execute(path)
            if defines and not callable(namespace.get("build")):
                raise FileError(f"-D {', '.join(sorted(defines))} can't change {source.name}: it defines no build(**params)")
            try:
                shape = _harvest(b3d, namespace, dict(defines or {}), warnings)
            except (LookupError, TypeError, ValueError) as e:
                if place_in_source(e, path):                                   # raised in the program: its line is named
                    raise
                raise FileError(f"{source.name}: {e}") from e                  # it ran, and left no part
        for w in warnings:
            print(f"maceff_agentcad probe: {w}", file=sys.stderr)
        if getattr(shape, "_wrapped", None) is None or not shape.vertices() and not shape.faces():
            raise FileError(f"{source.name}: it ran, and the part it gives is empty: there is no shape in it")
        return shape
    raise FileError(f"{source}: probes read STEP or build123d programs exactly (probe section and probe rays also read "
                     f"an STL); no other kind of file is read: export the part as STEP or STL")


def loose_faces(shape) -> int:
    """How many faces of the shape belong to none of its solids."""
    inside = {f for s in shape.solids() for f in s.faces()}
    return sum(f not in inside for f in shape.faces())


#: What a STEP file holds beside its lines of data: a text or a comment may have a # or a = in it.
_STEP_TEXT = re.compile(rb"'[^']*'|/\*.*?\*/", re.DOTALL)


def _import_step(b3d, source: Path):
    """The shape of a STEP file. The kernel answers a file it cannot read with an empty shape, of volume 0 and valid; one
    with lines missing in the middle, with the bodies that are left, a volume without sense, or a crash."""
    if not source.is_file():
        raise FileError(f"{source}: no such file")
    data = _STEP_TEXT.sub(b"", source.read_bytes())
    defined = set(re.findall(rb"#(\d+)\s*=", data))
    gone = set(re.findall(rb"#(\d+)", data)) - defined
    if gone and defined:
        raise Damaged(source, "STEP", f"it refers to {len(gone)} line(s) that are not in it, #{min(map(int, gone))} for one")
    shape = b3d.import_step(str(source))
    if getattr(shape, "_wrapped", None) is None or not shape.vertices():
        if b"END-ISO-10303-21" in source.read_bytes()[-200:]:
            raise FileError(f"{source}: a whole STEP file with no shape in it: what it was exported from was empty, or had "
                            "only sketches")
        raise Damaged(source, "STEP", f"nothing was found in its {source.stat().st_size:,} bytes")
    return shape


def require_solid(shape, name: str, what: str) -> None:
    """Refuse a shape that has no solid for a measurement of ``what`` it shares with another: a surface has no inside,
    so it shares nothing with anything, and a peg too thick for its hole would read as a fit. Faces beside the solids
    are named on stderr, for the same reason."""
    if not list(shape.solids()):
        raise ValueError(f"{name} has no solid, only surfaces: {what} can't be measured, and 0 would say nothing. "
                         "Close it into a solid (build123d: Solid(Shell(faces)))")
    if not volume_of(shape) > 1e-12:
        raise ValueError(f"{name} has a volume of {volume_of(shape):.3g} mm^3: {what} can't be measured on it")
    loose = loose_faces(shape)
    if loose:
        print(f"maceff_agentcad: {name} has {loose} face(s) that belong to no solid: {what} leaves them out", file=sys.stderr)


# --- planes -----------------------------------------------------------------

def plane_spec(spec: str, centre: Optional[Sequence[float]] = None) -> Tuple[str, float]:
    """'y=3.2' | 'z=mid' | 'x=-4' -> ('y', 3.2): the axis and the coordinate.

    'mid' is the centre of the part's bounding box on that axis, given as ``centre`` (x, y, z).
    """
    axis, _, value = spec.partition("=")
    axis = axis.strip().lower()
    if axis not in ("x", "y", "z") or not value:
        raise BadValue(f"plane spec {spec!r}: expected x=|y=|z= followed by a number or 'mid'")
    if value.strip() == "mid":
        if centre is None:
            raise ValueError("'mid' needs a shape")
        return axis, float(centre["xyz".index(axis)])
    return axis, numbers(value, 1, f"plane spec {spec!r}")[0]


def parse_plane(spec: str, shape=None):
    """'y=3.2' | 'z=mid' | 'x=-4' -> a build123d Plane through that coordinate.

    'mid' is the centre of the shape's bounding box on that axis.
    """
    b3d = _b3d()
    centre = None
    if shape is not None:
        c = shape.bounding_box().center()
        centre = (c.X, c.Y, c.Z)
    axis, coord = plane_spec(spec, centre)
    if axis == "x":
        return b3d.Plane(origin=(coord, 0, 0), x_dir=(0, 1, 0), z_dir=(1, 0, 0)), coord
    if axis == "y":
        return b3d.Plane(origin=(0, coord, 0), x_dir=(1, 0, 0), z_dir=(0, 1, 0)), coord
    return b3d.Plane(origin=(0, 0, coord), x_dir=(1, 0, 0), z_dir=(0, 0, 1)), coord


# --- section loops -----------------------------------------------------------

def _edge_record(b3d, e) -> Dict[str, Any]:
    kind = str(e.geom_type).split(".")[-1].lower()
    s, t, m = e.position_at(0), e.position_at(1), e.position_at(0.5)
    rec: Dict[str, Any] = {"type": kind, "start": [s.X, s.Y, s.Z], "end": [t.X, t.Y, t.Z],
                           "length": float(e.length), "center": None, "radius": None, "sweep_deg": None, "via": None,
                           "midpoint": [m.X, m.Y, m.Z]}
    if kind == "circle":
        try:
            c = e.arc_center
            rec["center"] = [c.X, c.Y, c.Z]
            rec["radius"] = float(e.radius)
            rec["sweep_deg"] = math.degrees(float(e.length) / float(e.radius)) if float(e.radius) else None
            q = e.position_at(0.25)
            rec["via"] = [q.X, q.Y, q.Z]
        except Exception:  # an arc that refuses its centre stays a plain edge
            pass
    if kind not in ("line", "circle"):
        rec["points"] = [[v.X, v.Y, v.Z] for v in (e.position_at(i / 24) for i in range(25))]
    return rec


def section_loops(shape, plane, max_loops: Optional[int] = None) -> List[Dict[str, Any]]:
    """Closed loops of exact edges where ``plane`` cuts ``shape``.

    ``max_loops`` caps the loops kept; when it applies, the cap is printed
    and recorded so it is never mistaken for the geometry's own count.
    """
    b3d = _b3d()
    cut = b3d.section(shape, section_by=plane) if hasattr(b3d, "section") else None
    faces = list(cut.faces()) if cut is not None else []
    wires = []
    for f in faces:
        wires.append(f.outer_wire())
        wires.extend(f.inner_wires())
    loops = []
    for w in wires:
        edges = [_edge_record(b3d, e) for e in w.edges()]
        loops.append({"edges": edges, "closed": bool(w.is_closed), "n_edges": len(edges),
                      "length": float(w.length), "fit": None})
    return _cap_loops(loops, max_loops)


def _cap_loops(loops: List[Dict[str, Any]], max_loops: Optional[int]) -> List[Dict[str, Any]]:
    """Longest loop first, each carrying the plane's total; a cap is printed and recorded, never silent."""
    if max_loops is not None and max_loops < 1:
        raise BadValue(f"--max-loops {max_loops}: at least 1 loop is kept")
    loops.sort(key=lambda L: -L["length"])
    total = len(loops)
    if max_loops is not None and total > max_loops:
        print(f"maceff_agentcad probe: cap max_loops={max_loops} applied: {total} loops on this plane, {max_loops} kept "
              f"(the cap is the instrument's, not the part's)", file=sys.stderr)
        loops = loops[:max_loops]
    for L in loops:
        L["total_on_plane"] = total
    return loops


# --- section loops of a mesh --------------------------------------------------------------------

def mesh_section_plane(mesh, spec: str, axis: Optional[str] = None, center: Optional[Sequence[float]] = None,
                       max_loops: Optional[int] = None) -> Dict[str, Any]:
    """Loops where a plane cuts a mesh (``meshprobe.Mesh``), as the plane record ``probe section`` writes.

    The loops are the exact loops' records (``edges`` of type ``line``, ``closed``, ``n_edges``,
    ``length``, ``fit``, ``total_on_plane``) and are polylines: the tessellation's section, not the
    part's. Each also carries ``extents``: its radial extent (nearest and farthest distance from the
    axis) and axial extent (lowest and highest position along it). The axis runs along ``axis``
    ('x', 'y' or 'z'; default the plane's own normal) through ``center`` (the two coordinates across
    the axis, ascending; default the middle of the mesh's bounding box). The plane's ``extents`` cover
    every loop on it, kept or capped.
    """
    from maceff_agentcad import meshprobe

    plane_axis, coord = plane_spec(spec, (mesh.lo + mesh.hi) / 2.0)
    loops = meshprobe.plane_loops(mesh, "xyz".index(plane_axis), coord)
    along = "xyz".index((axis or plane_axis).lower())
    across = [k for k in range(3) if k != along]
    centre = [float(c) for c in center] if center is not None else [float((mesh.lo[k] + mesh.hi[k]) / 2.0) for k in across]
    for L in loops:
        L["fit"] = fit_polyline_loop(L)
        L["extents"] = meshprobe.loop_extents(L, along, centre)
    extents = meshprobe.merge_extents([L["extents"] for L in loops])
    loops = _cap_loops(loops, max_loops)
    return {"plane": spec, "coordinate": coord, "n_loops": loops[0]["total_on_plane"] if loops else 0,
            "extents": extents, "loops": loops}


# --- arc fit ---------------------------------------------------------------------

def fit_circle(points: Sequence[Sequence[float]]) -> Optional[Dict[str, Any]]:
    """Least-squares circle through planar points (Kasa fit): centre, radius, rms residual."""
    import numpy as np

    P = np.asarray(points, dtype=float)
    if len(P) < 3:
        return None
    # project to the plane of best fit
    centroid = P.mean(axis=0)
    _, _, vt = np.linalg.svd(P - centroid, full_matrices=False)   # only vt is used; the full U is n x n
    u, v = vt[0], vt[1]
    x = (P - centroid) @ u
    y = (P - centroid) @ v
    A = np.column_stack([x, y, np.ones_like(x)])
    b = x ** 2 + y ** 2
    try:
        sol, *_ = np.linalg.lstsq(A, b, rcond=None)
    except np.linalg.LinAlgError:
        return None
    cx, cy = sol[0] / 2, sol[1] / 2
    r = math.sqrt(max(sol[2] + cx ** 2 + cy ** 2, 0.0))
    resid = np.sqrt((x - cx) ** 2 + (y - cy) ** 2) - r
    centre = centroid + cx * u + cy * v
    return {"center": [float(t) for t in centre], "radius": float(r), "rms": float(np.sqrt((resid ** 2).mean())),
            "max": float(np.abs(resid).max()), "n": int(len(P))}


def fit_polyline_loop(loop: Dict[str, Any], min_edges: int = 12) -> Optional[Dict[str, Any]]:
    """For a loop made of many short lines (a polylined arc from a mesh-converted
    body), a circle fit of its vertices; None for loops of exact curves."""
    edges = loop["edges"]
    if len(edges) < min_edges or any(e["type"] != "line" for e in edges):
        return None
    pts = [e["start"] for e in edges]
    fit = fit_circle(pts)
    if fit:
        fit["note"] = f"{len(edges)} line segments read as one circle; rms {fit['rms']:.4g}"
    return fit


# --- inventory -------------------------------------------------------------------

def inventory(shape, planes: Sequence[str] = (), max_loops: Optional[int] = None) -> Dict[str, Any]:
    """bbox, volume, face census, holes and round bodies, cylinder axes, and section loops on named planes."""
    from maceff_agentcad import holes
    from maceff_agentcad.changes import radius_of
    from maceff_agentcad.engines.build123d_worker import _face_census, _measure

    b3d = _b3d()
    md = _measure(b3d, shape)
    out: Dict[str, Any] = {k: md.get(k) for k in ("bbox_min", "bbox_size", "volume", "area", "counts", "face_census", "is_valid")}
    cylinders = []
    for f in shape.faces():
        kind = str(f.geom_type).split(".")[-1].lower()
        if kind not in ("cylinder", "cone"):
            continue
        rec: Dict[str, Any] = {"type": kind, "area": float(f.area)}
        try:
            ax = f.axis_of_rotation
            rec["axis_origin"] = [ax.position.X, ax.position.Y, ax.position.Z]
            rec["axis_direction"] = [ax.direction.X, ax.direction.Y, ax.direction.Z]
        except Exception as e:  # a face without an axis is reported as such, never by its centroid
            rec["axis_error"] = str(e).splitlines()[-1] if str(e) else type(e).__name__
        try:
            rec["radius"] = radius_of(f) if kind == "cylinder" else None
        except Exception:
            rec["radius"] = None
        cylinders.append(rec)
    out["cylinders"] = cylinders
    found = holes.read_holes(shape)
    out["holes"] = None if found is None else holes.record(found)
    out["hole_lines"] = [] if found is None else holes.hole_lines(found)
    out["census_notes"] = _census_notes(b3d, shape, out.get("face_census"))
    out["planes"] = []
    for spec in planes:
        plane, coord = parse_plane(spec, shape)
        loops = section_loops(shape, plane, max_loops=max_loops)
        for L in loops:
            L["fit"] = fit_polyline_loop(L)
        out["planes"].append({"plane": spec, "coordinate": coord, "n_loops": loops[0]["total_on_plane"] if loops else 0,
                              "loops": loops})
    return out


def _census_notes(b3d, shape, census) -> List[str]:
    """Sentences saying a zero in the census may be the representation's: the whole shape first,
    then each solid of a compound (a spline body beside an analytic one)."""
    from maceff_agentcad.engines.build123d_worker import _face_census
    from maceff_agentcad.report import census_hides_analytic

    whole = census_hides_analytic(census)
    if whole:
        return [whole]
    solids = list(shape.solids())
    if len(solids) < 2:
        return []
    notes = []
    for i, solid in enumerate(solids, 1):
        note = census_hides_analytic(_face_census(b3d, solid))
        if note:
            notes.append(f"solid {i} of {len(solids)}: {note}")
    return notes


# --- sampled points ---------------------------------------------------------------

def sample_points(source: Path, tolerance: Optional[float] = None, defines=None, shape=None) -> Dict[str, Any]:
    """Surface points of a shape (tessellation vertices) or of a mesh file. ``shape``: the source, already loaded."""
    import numpy as np

    source = Path(source)
    if source.suffix.lower() == ".stl":
        from maceff_agentcad.meshmeasure import read_stl
        V, _ = read_stl(source)
        if not len(V):
            raise FileError(f"{source}: the mesh holds no triangles, so there is no part to measure")
        pts = np.unique(np.round(V, 6), axis=0)
        return {"source": str(source), "sampler": {"kind": "stl_vertices"}, "points": pts.tolist()}
    shape = load_shape(source, defines) if shape is None else shape
    bb = shape.bounding_box()
    diag = math.sqrt(bb.size.X ** 2 + bb.size.Y ** 2 + bb.size.Z ** 2)
    tol = tolerance or diag / 1000.0
    verts, _ = shape.tessellate(tolerance=tol, angular_tolerance=0.1)
    pts = np.array([[v.X, v.Y, v.Z] for v in verts])
    return {"source": str(source), "sampler": {"kind": "tessellation", "tolerance": tol}, "points": pts.tolist()}


WORST_FRACTION = 0.05      # the share of sampled points whose location a comparison reports
_CLUSTER_CELLS = 20        # cluster cells per bounding-box diagonal
_CLUSTERS_SHOWN = 5


def deviation(a: Sequence[Sequence[float]], b: Sequence[Sequence[float]]) -> Dict[str, Any]:
    """Nearest-neighbour distances from a to b: p50, p95, max, rms, and where the worst 5% lie (needs scipy)."""
    import numpy as np
    from scipy.spatial import cKDTree

    A, B = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    d, _ = cKDTree(B).query(A)
    return deviation_stats(A, d)


def deviation_stats(A, d) -> Dict[str, Any]:
    """The summary of distances ``d`` measured at points ``A``: p50, p95, max, rms, n and the worst 5%.
    A distance under a millionth of the part's diagonal is the arithmetic's, and counts as none."""
    import numpy as np

    A, d = np.asarray(A, dtype=float), np.asarray(d, dtype=float)
    d = np.where(d < 1e-6 * float(np.linalg.norm(A.max(axis=0) - A.min(axis=0))), 0.0, d)
    return {"p50": float(np.percentile(d, 50)), "p95": float(np.percentile(d, 95)), "max": float(d.max()), "n": int(len(A)),
            "rms": float(np.sqrt((d ** 2).mean())), "worst5": worst_region(A, d)}


def worst_region(points: Sequence[Sequence[float]], dist: Sequence[float], fraction: float = WORST_FRACTION,
                 shown: int = _CLUSTERS_SHOWN) -> Dict[str, Any]:
    """Where the worst ``fraction`` of the deviations lie: their bounding box, and clusters.

    The points with the largest distances (the top ``fraction`` of them and every point tied with
    the last of them, those above zero) are
    grouped by the cubic cells they fall in, cells of 1/20 of the bounding-box diagonal of all the
    points; cells that touch (by face, edge or corner) join into one cluster. A cluster reports the
    mean of its points as its centre, its size, its worst distance and its box, and the ``shown``
    clusters with the worst distances are kept (``n_clusters`` counts all). The rule is stated in
    ``method`` so the centres are never read as a fit.
    """
    import numpy as np

    P, d = np.asarray(points, dtype=float), np.asarray(dist, dtype=float)
    pick = np.argsort(-d, kind="stable")[:max(1, math.ceil(fraction * len(d)))]
    if len(pick):
        # every point tied with the last one picked joins: equal deviations are never split by sort order
        floor = float(d[pick].min())
        pick = np.nonzero(d >= floor - 1e-9 * max(1.0, abs(floor)))[0]
    pick = pick[d[pick] > 0]
    out: Dict[str, Any] = {"fraction": fraction, "n": int(len(pick)), "of": int(len(d))}
    if not len(pick):
        out["note"] = "no deviation above zero: nothing to locate"
        return out
    worst, worst_d = P[pick], d[pick]
    lo, hi = P.min(axis=0), P.max(axis=0)
    diag = float(np.linalg.norm(hi - lo))
    cell = diag / _CLUSTER_CELLS if diag > 0 else 1.0
    clusters = _grid_clusters(worst, worst_d, lo, cell)
    clusters.sort(key=lambda c: (-c["max"], -c["n"]))
    out.update(threshold=float(worst_d.min()), bbox_min=worst.min(axis=0).tolist(), bbox_max=worst.max(axis=0).tolist(),
               cell=cell, n_clusters=len(clusters), clusters=clusters[:shown],
               method=f"the worst {fraction:.0%} of the points by distance, and every point tied with the last "
                      f"of them; occupied cells of {cell:.4g} "
                      f"(1/{_CLUSTER_CELLS} of the bounding-box diagonal) that touch form one cluster, "
                      f"centre = mean of its points")
    return out


def _grid_clusters(points, dist, origin, cell: float) -> List[Dict[str, Any]]:
    """Points grouped by the cubic cells (side ``cell`` from ``origin``) they fall in, touching cells joined."""
    import numpy as np

    keys = np.floor((points - origin) / cell).astype(np.int64)
    cells, inverse = np.unique(keys, axis=0, return_inverse=True)
    inverse = inverse.reshape(-1)
    index = {tuple(c): i for i, c in enumerate(cells.tolist())}
    parent = list(range(len(cells)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for (cx, cy, cz), i in index.items():
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    j = index.get((cx + dx, cy + dy, cz + dz))
                    if j is not None:
                        parent[find(j)] = find(i)
    roots = np.array([find(i) for i in range(len(cells))])[inverse]
    clusters = []
    for root in np.unique(roots):
        m = roots == root
        pts = points[m]
        clusters.append({"center": pts.mean(axis=0).tolist(), "n": int(m.sum()), "max": float(dist[m].max()),
                         "bbox_min": pts.min(axis=0).tolist(), "bbox_max": pts.max(axis=0).tolist()})
    return clusters


# --- compare ---------------------------------------------------------------------

def compare(original: Path, candidate: Path, planes: Sequence[str] = (), windows: Optional[Dict[str, Sequence[float]]] = None,
            out_dir: Optional[Path] = None, defines: Optional[Dict[str, str]] = None,
            max_loops: Optional[int] = None) -> Dict[str, Any]:
    """Loop counts per plane (the gate), sampled deviation both ways, overlay PNGs.

    Exact sources (STEP, build123d) are sectioned; a mesh candidate or
    original is compared in the sampled compartment only, and ``result["planes"]``
    says so instead of pretending.

    Two sampled deviations are reported. ``deviation`` is vertex to nearest vertex (its floor is the vertex
    spacing: on a large flat face it reads the spacing, not the gap). ``deviation_surface`` is point to triangle:
    the points of a lattice on one surface to the other surface's triangles (see ``fit.surface_deviation``).

    ``facts`` holds the volume, box and counts of each, ``differences`` the ones that differ as sentences, and
    ``faces`` what changed between two exact parts, face by face (``changes.face_changes``).
    """
    from maceff_agentcad import changes
    result: Dict[str, Any] = {"original": str(original), "candidate": str(candidate), "planes": [], "gate": None}
    exact = all(Path(p).suffix.lower() in (".step", ".stp", ".py") for p in (original, candidate))
    for p in (original, candidate):
        part_file(p)
    # each source is run once, whatever is read off it
    so, sc = (load_shape(p, d) if Path(p).suffix.lower() != ".stl" else None
              for p, d in ((original, None), (candidate, defines)))
    for p, shape in ((original, so), (candidate, sc)):
        if shape is not None and not shape.faces():
            raise FileError(f"{p}: it has no faces, only lines or points: there is no surface to compare")
    result["facts"] = {"original": changes.facts(Path(original) if so is None else so),
                       "candidate": changes.facts(Path(candidate) if sc is None else sc)}
    result["differences"] = changes.fact_lines(result["facts"]["original"], result["facts"]["candidate"], exact)
    if exact:
        for spec in planes:
            _refuse_missed(spec, result["facts"]["original"], result["facts"]["candidate"])
        result["faces"] = changes.face_changes(so, sc)
    if exact and planes:
        gate_ok = True
        for spec in planes:
            po, _ = parse_plane(spec, so)
            pc, _ = parse_plane(spec, sc)
            lo = section_loops(so, po, max_loops=max_loops)
            lc = section_loops(sc, pc, max_loops=max_loops)
            no = lo[0]["total_on_plane"] if lo else 0
            nc = lc[0]["total_on_plane"] if lc else 0
            entry: Dict[str, Any] = {"plane": spec, "loops_original": no, "loops_candidate": nc, "equal": no == nc}
            if max_loops is not None:                       # the gate counts every loop; the cap shapes what is drawn
                entry["kept_original"], entry["kept_candidate"] = len(lo), len(lc)
            if no != nc:
                gate_ok = False
            if windows:
                entry["windows"] = {}
                for name, (x0, y0, x1, y1) in windows.items():
                    w = _window_distance(lo, lc, spec, (x0, y0, x1, y1))
                    if out_dir is not None:
                        w["overlay"] = str(_overlay_png(lo, lc, spec, Path(out_dir), window=(x0, y0, x1, y1), name=name, stats=w))
                    entry["windows"][name] = w
            if out_dir is not None:
                entry["overlay"] = str(_overlay_png(lo, lc, spec, Path(out_dir)))
            result["planes"].append(entry)
        result["gate"] = gate_ok
    elif planes:
        result["planes_note"] = "a mesh source has no exact loops; only the sampled deviation is reported"
    try:
        po = sample_points(original, shape=so)["points"]
        pc = sample_points(candidate, shape=sc)["points"]
        result["deviation"] = {"candidate_to_original": deviation(pc, po), "original_to_candidate": deviation(po, pc)}
    except ImportError as e:
        result["deviation_error"] = f"scipy unavailable: {e}"
    try:
        from maceff_agentcad import fit as fitmod
        result["deviation_surface"] = fitmod.surface_deviation(
            *(fitmod.load_part(p, require_closed=False) if s is None else s for p, s in ((original, so), (candidate, sc))))
    except ImportError as e:
        result["deviation_surface_error"] = f"scipy unavailable: {e}"
    return result


def _refuse_missed(spec: str, *facts: Dict[str, Any]) -> None:
    """Refuse a plane that cuts neither part: no loops on both sides are equal, and would pass the gate."""
    axis, coord = plane_spec(spec, (0.0, 0.0, 0.0))
    if spec.partition("=")[2].strip() == "mid":
        return
    k = "xyz".index(axis)
    spans = [(f["bbox_min"][k], f["bbox_min"][k] + f["bbox_size"][k]) for f in facts]
    if all(coord < low - 1e-6 or coord > high + 1e-6 for low, high in spans):
        said = " and ".join(dict.fromkeys(f"{low:.6g} to {high:.6g}" for low, high in spans))
        raise BadValue(f"--planes {spec}: it cuts neither part, so it would compare nothing; they span {axis} {said}")


def plane_axes(spec: str) -> Tuple[int, int]:
    """The two coordinates kept when a section on ``spec`` is drawn flat: x= keeps (y, z), y= keeps
    (x, z), z= keeps (x, y). Overlays, arc fits and chains all use this one table, so a direction
    (clockwise or counter-clockwise) means the same thing in each."""
    axis = spec.partition("=")[0].strip().lower()
    return {"x": (1, 2), "y": (0, 2), "z": (0, 1)}[axis]


def _arc_angles(e, keep, n: int) -> List[float]:
    """Angles (radians, about the edge's centre in the section plane's axes) sampling a circle edge.

    The direction comes from the edge's midpoint: the arc runs the way that passes it. A closed circle
    (start at end, or a sweep of a full turn) is sampled once round. A record without a midpoint (a
    loops.json written before it was recorded) is read as the arc that runs counter-clockwise."""
    s, t, c = e["start"], e["end"], e["center"]
    a0 = math.atan2(s[keep[1]] - c[keep[1]], s[keep[0]] - c[keep[0]])
    a1 = math.atan2(t[keep[1]] - c[keep[1]], t[keep[0]] - c[keep[0]])
    turn = 2 * math.pi
    ccw = (a1 - a0) % turn
    full = (e.get("sweep_deg") or 0.0) >= 359.0 or min(ccw, turn - ccw) < 1e-9
    m = e.get("midpoint")
    if full:
        sweep = turn
    elif m is None or (math.atan2(m[keep[1]] - c[keep[1]], m[keep[0]] - c[keep[0]]) - a0) % turn < ccw:
        sweep = ccw
    else:
        sweep = ccw - turn
    return [a0 + sweep * i / n for i in range(n + 1)]


def _loop_points_2d(loops, spec: str, n_per_edge: int = 24):
    """Points of every loop projected to the section plane's 2D axes."""
    keep = plane_axes(spec)
    pts = []
    for L in loops:
        for e in L["edges"]:
            if e["type"] == "circle" and e["center"] and e["radius"]:
                c = e["center"]
                for a in _arc_angles(e, keep, n_per_edge):
                    pts.append((c[keep[0]] + e["radius"] * math.cos(a), c[keep[1]] + e["radius"] * math.sin(a)))
            else:
                pts += [(q[keep[0]], q[keep[1]]) for q in e.get("points") or (e["start"], e["end"])]
    return pts


def _pieces_in(loops, spec: str, window, step: float):
    """The straight pieces, at most ``step`` long, of every edge that lie in ``window``: an array (n, 2 ends, 2)."""
    import numpy as np
    x0, y0, x1, y1 = window
    out = []
    for L in loops:
        for e in L["edges"]:
            n = 24
            if e["type"] == "circle" and e["radius"]:                       # chords that stay within step^2 / 8r of the arc
                n = min(20000, max(24, math.ceil(e["length"] / step)))
            line = np.array(_loop_points_2d([{"edges": [e]}], spec, n), dtype=float)
            for a, b in zip(line, line[1:]):
                d = b - a                                                   # the part of a to b inside the window
                t0, t1 = 0.0, 1.0
                for o, v, lo, hi in ((a[0], d[0], x0, x1), (a[1], d[1], y0, y1)):
                    if abs(v) < 1e-12:
                        if not lo <= o <= hi:
                            t0, t1 = 1.0, 0.0
                        continue
                    u, w = sorted(((lo - o) / v, (hi - o) / v))
                    t0, t1 = max(t0, u), min(t1, w)
                if t1 < t0:
                    continue
                cuts = a + np.linspace(t0, t1, max(2, math.ceil((t1 - t0) * math.hypot(*d) / step) + 1))[:, None] * d
                out.append(np.stack([cuts[:-1], cuts[1:]], axis=1))
    return np.concatenate(out) if out else np.zeros((0, 2, 2))


def _window_distance(lo, lc, spec, window) -> Dict[str, Any]:
    import numpy as np
    from scipy.spatial import cKDTree

    x0, y0, x1, y1 = window
    step = max(math.hypot(x1 - x0, y1 - y0) / 1000.0, 1e-6)
    a, b = _pieces_in(lo, spec, window, step), _pieces_in(lc, spec, window, step)
    if len(a) == 0 or len(b) == 0:
        return {"note": "no geometry of one side inside the window", "n_original": int(len(a)), "n_candidate": int(len(b))}
    at = np.unique(a.reshape(-1, 2), axis=0)
    near = cKDTree(b.mean(axis=1)).query(at, k=min(8, len(b)))[1].reshape(len(at), -1)     # the pieces, none longer than step
    start, along = b[near, 0], b[near, 1] - b[near, 0]
    t = ((at[:, None] - start) * along).sum(axis=2) / np.maximum((along ** 2).sum(axis=2), 1e-300)
    d = np.linalg.norm(start + np.clip(t, 0, 1)[..., None] * along - at[:, None], axis=2).min(axis=1)
    return {"p95": float(np.percentile(d, 95)), "max": float(d.max()), "n_original": int(len(a)), "n_candidate": int(len(b))}


def _overlay_png(lo, lc, spec: str, out_dir: Path, window=None, name: Optional[str] = None,
                 stats: Optional[Dict[str, Any]] = None) -> Path:
    """The two sections over each other: the whole section, or with ``window`` (x0, y0, x1, y1 in the
    section plane's axes) zoomed to it, the curves sampled finely enough to stay smooth there."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    out_dir.mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(7, 7))
    # the original is a broad line with the candidate's thin one on it: where they agree, both are seen
    for loops, color, width, label in ((lo, "0.6", 3.0, "original"), (lc, "#e94560", 0.9, "candidate")):
        first = True
        for L in loops:
            pts = _loop_points_2d([L], spec, 24 if window is None else 400)
            if pts:
                xs, ys = zip(*pts)
                ax.plot(list(xs) + [xs[0]], list(ys) + [ys[0]], color=color, lw=width, label=label if first else None)
                first = False
    ax.set_aspect("equal")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, 0), borderaxespad=4, ncol=2)      # under the axis, never on the part
    across = {"x": ("y", "z"), "y": ("x", "z"), "z": ("x", "y")}[spec.partition("=")[0].strip().lower()]
    ax.set_xlabel(f"{across[0]} (mm)"); ax.set_ylabel(f"{across[1]} (mm)")
    stem = f"overlay_{spec.replace('=', '_').replace('.', 'p')}"
    if window is None:
        ax.set_title(f"section {spec}: {len(lo)} vs {len(lc)} loops")
    else:
        x0, y0, x1, y1 = window
        ax.set_xlim(x0, x1); ax.set_ylim(y0, y1)
        title = f"section {spec}, window {name}"
        if stats and "p95" in stats:
            title += f": p95 {stats['p95']:.3g}, max {stats['max']:.3g}"
        ax.set_title(title)
        stem += "_" + re.sub(r"[^A-Za-z0-9_.-]+", "_", str(name))
    path = out_dir / f"{stem}.png"
    with whole.writing(path) as part:
        fig.savefig(part, dpi=120, bbox_inches="tight")
    plt.close(fig)
    return path


def write_json(data: Dict[str, Any], path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return whole.write_text(path, json.dumps(data, indent=1, default=float))


# --- a fillet on the live part ------------------------------------------------

class Call:
    """One call of fillet or chamfer as a program made it: its edges (or, on a sketch, its corners) with the live part
    still attached, its size and other arguments, and how it ended."""

    def __init__(self, op: str, objects, size, extra, target=None, line: Optional[int] = None,
                 file: Optional[str] = None):
        self.op, self.objects, self.size, self.extra = op, list(objects), size, dict(extra)
        self.target, self.line = target, line             # target: the shape whose own method was called
        self.file = file                                  # the user's file the line is in, from the program's folder
        self.made, self.error = None, None

    def failure(self) -> Optional[str]:
        """Why the call built nothing usable, or None."""
        if self.error is None and self.made is not None and not self.made.is_valid:
            return "built, but not a valid shape"
        return self.error

    def attempt(self, objects, size: float) -> str:
        """"ok", or what the kernel says, for the same call on ``objects`` at another size."""
        extra = dict(self.extra)
        if isinstance(extra.get("length2"), (int, float)) and self.size:          # the other leg keeps its proportion
            extra["length2"] *= size / self.size
        try:
            if self.target is None:
                made = getattr(_b3d(), self.op)(objects, size, **extra)
            elif self.op == "fillet":
                made = self.target.fillet(size, objects)
            else:
                made = self.target.chamfer(size, extra.pop("length2", None), objects, **extra)
            return "ok" if made.is_valid else "built, but not a valid shape"
        except Exception as e:  # noqa: BLE001 - the error's name is the finding
            return _said(e)


def _said(e: BaseException) -> str:
    return f"{type(e).__name__}: {(str(e).splitlines() or [''])[0][:120]}"


def _kept(objects):
    return list(objects) if hasattr(objects, "__next__") else objects


def _bound(names, args, kwargs) -> Dict[str, Any]:
    return {**dict(zip(names, args)), **kwargs}


def record_calls(source: Path, defines: Optional[Dict[str, str]] = None) -> Tuple[List[Call], Optional[Exception], bool]:
    """Run ``source`` and return its calls of fillet and chamfer in order, the exception that ended the program, if
    one did, and whether that was in its module code, before ``defines`` were used. The calls made by ``build(**defines)`` are the ones that count; module code often calls ``build()`` too,
    at its defaults. Where the module code itself fails, its calls are returned.

    The source is never modified: build123d's ``fillet`` and ``chamfer`` are replaced for the run, so the program's own
    ``from build123d import fillet`` binds the recorder, and so are the methods of the same names on its solids; all
    are restored after. The calls are looked at where they were made, since later cuts remove the edges they selected.
    """
    import build123d as b3d_mod
    from build123d.build_common import flatten_sequence
    from build123d.topology.three_d import Mixin3D
    from maceff_agentcad.engines.build123d_worker import _execute, _harvest, in_source_folder
    from maceff_agentcad.engines.subprocess_worker import users_file

    path = str(Path(source).resolve())
    folder = str(Path(path).parent)
    calls: List[Call] = []
    state = {"on": True, "inside": False, "module": True}

    def place() -> Dict[str, Any]:
        frame = sys._getframe(2)
        while frame is not None:
            file = users_file(frame.f_code.co_filename, folder)
            if file:
                return {"file": file, "line": frame.f_lineno}
            frame = frame.f_back
        return {}

    def recorder(real, names, method: bool):
        op = real.__name__

        @functools.wraps(real)
        def wrapper(*args, **kwargs):
            if not state["on"] or state["inside"]:         # the function calls the method: one call, not two
                return real(*args, **kwargs)
            what, args = "edge_list" if method else "objects", list(args)
            if names.index(what) < len(args):              # an iterator can be read once: hand on what was read
                args[names.index(what)] = kept = _kept(args[names.index(what)])
            else:
                kwargs[what] = kept = _kept(kwargs.get(what))
            given = _bound(names, args, kwargs)
            del given[what]
            size = given.pop("radius" if op == "fillet" else "length", None)
            objects = [] if kept is None else list(flatten_sequence(kept))
            call = Call(op, objects, size, {k: v for k, v in given.items() if k != "self" and v is not None},
                        target=given.get("self"), **place())
            calls.append(call)
            state["inside"] = True
            try:
                call.made = real(*args, **kwargs)
                return call.made
            except Exception as e:
                call.error = _said(e)
                raise
            finally:
                state["inside"] = False
        return wrapper

    places = [(b3d_mod, "fillet", ("objects", "radius"), False),
              (b3d_mod, "chamfer", ("objects", "length", "length2", "angle", "reference"), False),
              (Mixin3D, "fillet", ("self", "radius", "edge_list"), True),
              (Mixin3D, "chamfer", ("self", "length", "length2", "edge_list", "face"), True)]
    originals = [(owner, name, getattr(owner, name)) for owner, name, _, _ in places]
    for (owner, name, names, method), (_, _, real) in zip(places, originals):
        setattr(owner, name, recorder(real, names, method))
    try:
        with in_source_folder(path):
            try:
                namespace = _execute(path)
                state["module"] = False
                if callable(namespace.get("build")):
                    calls.clear()
                elif defines:
                    raise FileError(f"-D {', '.join(sorted(defines))} can't change {Path(source).name}: it defines no "
                                    f"build(**params)")
                _harvest(_b3d(), namespace, dict(defines or {}), [])
            except FileError:
                raise
            except Exception as e:  # noqa: BLE001 - the program's own failure is what is looked into
                return calls, e, state["module"]
        return calls, None, False
    finally:
        state["on"] = False                                # a module that stays loaded may keep the recorder
        for owner, name, real in originals:
            setattr(owner, name, real)


def _chosen(calls: List[Call], source, at: Optional[str], index: Optional[int]) -> Tuple[Call, int]:
    """The call looked into, and its number among those of its kind: the one asked for, else the first that failed,
    else the first (a fillet before a chamfer)."""
    op = at.strip().rstrip("(") if at else None
    if op not in (None, "fillet", "chamfer"):
        raise ValueError(f"--at must be fillet or chamfer, not {at!r}")
    kind = {o: [c for c in calls if c.op == o] for o in ("fillet", "chamfer")}
    if op is None:
        failed = next((c for c in calls if c.failure()), None) if index is None else None
        op = failed.op if failed else "fillet" if kind["fillet"] or not kind["chamfer"] else "chamfer"
        if not calls:
            raise LookupError(f"{source}: no fillet or chamfer call")
    mine = kind[op]
    if index is None:
        index = next((i for i, c in enumerate(mine) if c.failure()), 0)
    if not 0 <= index < len(mine):
        raise LookupError(f"{source}: no {op} call number {index} (saw {len(mine)})")
    return mine[index], index


def capture_call(source: Path, at: str = "fillet", index: int = 0, defines: Optional[Dict[str, str]] = None) -> Call:
    """The ``index``-th call of ``at`` (``fillet`` or ``chamfer``) that ``source`` makes."""
    return _chosen(record_calls(source, defines)[0], source, at, index)[0]


def _live_part(edges):
    """The solid the selected edges belong to (an edge from shape.edges() knows its parent; one
    from a face's edges() knows the face, whose parent is the shape)."""
    for e in edges:
        p = getattr(e, "topo_parent", None)
        for _ in range(3):
            if p is None:
                break
            if p.solids():
                return p
            p = getattr(p, "topo_parent", None)
    return None


def _corner_record(live, v) -> Dict[str, Any]:
    """A corner of a sketch: where it is, and the two sides that meet there."""
    sides = sorted(float(e.length) for e in live.edges()
                   if any(abs(p - v.center()) < 1e-5 for p in (e.position_at(0), e.position_at(1))))
    c = v.center()
    return {"type": "corner", "length": sides[0] if sides else 0.0, "sides": sides, "midpoint": [c.X, c.Y, c.Z]}


def _open_edges(live) -> Dict[str, Any]:
    """Whether the live part is watertight, from a triangulation with its faces' shared points merged."""
    try:
        import numpy as np
        import pyvista as pv
    except ImportError as e:
        return {"error": f"pyvista unavailable: {e}"}
    verts, tris = live.tessellate(tolerance=0.05, angular_tolerance=0.2)
    points, faces = np.array([[v.X, v.Y, v.Z] for v in verts]), np.array(tris)
    mesh = pv.PolyData(points, np.hstack([np.full((len(faces), 1), 3), faces]).ravel()).clean(tolerance=1e-6)
    boundary = mesh.extract_feature_edges(boundary_edges=True, feature_edges=False, manifold_edges=False, non_manifold_edges=False)
    return {"boundary_edges": int(boundary.n_cells), "ok": int(boundary.n_cells) == 0}


#: The parts of its own size a failing call is tried at.
SHARES = (0.75, 0.5, 0.25, 0.1)
#: How many pairs of a failing call's edges are tried together: the nearest that don't meet, then those that do.
PAIRS = 60


def _clashes(call: Call, size: float, largest: float) -> Dict[str, Any]:
    """The pairs of a call's edges (or corners) that run into each other: each takes ``size`` alone, the two together
    don't, and they do take ``largest``, which the whole selection takes. (A pair that fails there too fails for the
    bare edges around it, which the whole selection doesn't leave.) Each has the distance between the two and about
    what they take together, measured: a sharp corner reaches farther than the radius, so the distance can't say it.
    The pair that takes least, which sets the limit, comes first."""
    from itertools import combinations
    pairs = sorted(((float(a.distance_to(b)), i, j) for (i, a), (j, b) in combinations(enumerate(call.objects), 2)),
                   key=lambda p: (p[0] < 1e-6, p))                              # those that meet are seldom the reason
    found = []
    for apart, i, j in pairs[:PAIRS]:
        both = [call.objects[i], call.objects[j]]
        if call.attempt(both, size) != "ok" and (not largest or call.attempt(both, largest) == "ok"):
            found.append({"i": i, "j": j, "apart": apart, "takes": None})
    for pair in found[:8]:
        both, low, high = [call.objects[pair["i"]], call.objects[pair["j"]]], largest, size
        for _ in range(5):
            middle = (low + high) / 2
            low, high = (middle, high) if call.attempt(both, middle) == "ok" else (low, middle)
        pair["takes"] = low or None
    found.sort(key=lambda p: (p["takes"] is None, p["takes"] or 0.0, p["apart"]))
    return {"pairs": found, "tried": min(len(pairs), PAIRS), "of": len(pairs)}


def fillet_probe(source: Path, at: Optional[str] = None, index: Optional[int] = None,
                 radii: Optional[Sequence[float]] = None, short_mm: float = 0.2,
                 defines: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Why does this fillet fail: whether the call builds at the size the program asks for, the selected chain on the
    live part, the sub-``short_mm`` edges and steps touching it, and whether the live part is watertight. For a call
    that fails also about the largest size the whole selection takes, and what each edge takes alone (at ``radii``
    instead when given, for any call).
    """
    b3d = _b3d()
    calls, ended, early = record_calls(source, defines)
    if ended is not None and not calls:                       # it failed before any call: that is the news
        with naming_the_line(str(Path(source).resolve())):
            raise ended
    cap, index = _chosen(calls, source, at, index)
    failed = cap.failure()
    numbers = {id(c): sum(d.op == c.op for d in calls[:i]) for i, c in enumerate(calls)}
    live = cap.target if cap.target is not None else _live_part(cap.objects)
    corners = bool(cap.objects) and all(isinstance(o, b3d.Vertex) for o in cap.objects)
    if live is None and corners:
        live = getattr(cap.objects[0], "topo_parent", None)
    size = float(cap.size) if isinstance(cap.size, (int, float)) else None
    out: Dict[str, Any] = {
        "source": str(source), "op": cap.op, "index": index, "file": cap.file, "line": cap.line, "size_in_source": cap.size,
        "builds": failed is None, "error": failed,
        "calls": [{"op": c.op, "index": numbers[id(c)], "file": c.file, "line": c.line, "size": c.size, "error": c.failure()} for c in calls],
        "n_selected": len(cap.objects), "live_part": None, "chain": [], "steps": [], "whole": {}, "largest": None,
        "each": [], "clashes": None, "watertight": None, "note": None}
    if early and defines:
        out["note"] = f"the module code fails before -D {', '.join(sorted(defines))} is used: this is the program at its defaults"
    if ended is not None and not any(c.failure() for c in calls):
        from maceff_agentcad.engines.build123d_worker import _last_line
        from maceff_agentcad.engines.subprocess_worker import place_in_source
        after = f"every call builds; the program fails after them: {_last_line(ended)}{place_in_source(ended, str(Path(source).resolve()))}"
        out["note"] = f"{out['note']}; {after}" if out["note"] else after
    if not cap.objects:
        out["no_part"] = "nothing was selected: the filter before this call finds no edge on the part as it is there"
        return out
    if live is None:
        out["no_part"] = "the selected edges carry no parent shape; select from part.edges() or part.faces()[i].edges()"
        return out
    solid = bool(live.solids())
    out["live_part"] = {"volume": volume_of(live) if solid else None, "area": float(live.area), "solids": len(live.solids()),
                        "faces": len(live.faces()), "edges": len(live.edges()), "is_valid": bool(live.is_valid)}

    def vkey(v):
        return (round(v.X, 4), round(v.Y, 4), round(v.Z, 4))

    if corners:
        for i, v in enumerate(cap.objects):
            rec = _corner_record(live, v)
            out["chain"].append({**rec, "i": i, "short": rec["length"] < short_mm})
    else:
        sel_keys = set()
        for i, e in enumerate(cap.objects):
            rec = _edge_record(b3d, e)
            m = e.position_at(0.5)
            rec.update({"i": i, "midpoint": [m.X, m.Y, m.Z], "short": float(e.length) < short_mm})
            out["chain"].append(rec)
            sel_keys.add((vkey(e.position_at(0.5)), round(float(e.length), 4)))
        sel_verts = {vkey(v) for e in cap.objects for v in (e.position_at(0), e.position_at(1))}
        for e in live.edges():
            key = (vkey(e.position_at(0.5)), round(float(e.length), 4))
            if key in sel_keys or float(e.length) >= short_mm:
                continue
            ends = {vkey(e.position_at(0)), vkey(e.position_at(1))}
            if ends & sel_verts:
                m = e.position_at(0.5)
                out["steps"].append({"type": _edge_record(b3d, e)["type"], "length": float(e.length), "midpoint": [m.X, m.Y, m.Z],
                                     "touches": sorted(i for i, s in enumerate(cap.objects)
                                                       if ends & {vkey(s.position_at(0)), vkey(s.position_at(1))})})

    sizes = [float(r) for r in radii] if radii else []
    own = failed is not None and size is not None and size > 0
    if own and not radii:
        sizes = [size * share for share in SHARES]
    for r in sizes:
        out["whole"][f"{r:.4g}" if not radii else str(r)] = cap.attempt(cap.objects, r)
    if own and not radii:
        takes = max((r for r, v in zip(sizes, out["whole"].values()) if v == "ok"), default=0.0)
        fails = min([r for r, v in zip(sizes, out["whole"].values()) if v != "ok" and r > takes] + [size])
        for _ in range(6 if takes else 0):                    # to within a hundredth of the gap
            middle = (takes + fails) / 2
            if cap.attempt(cap.objects, middle) == "ok":
                takes = middle
            else:
                fails = middle
        out["largest"] = takes or None
    if sizes:
        tried = sorted(set(sizes) | ({size} if own else set()) | ({out["largest"]} if out["largest"] else set()), reverse=True)
        for i, e in enumerate(cap.objects):
            row = {"i": i, "takes": None, "results": {}}
            for r in tried:
                row["results"][f"{r:.4g}"] = res = cap.attempt([e], r)
                if res == "ok":
                    row["takes"] = r
                    break
            out["each"].append(row)
        if own and not radii and len(cap.objects) > 1 and all((row["takes"] or 0) >= size for row in out["each"]):
            out["clashes"] = _clashes(cap, size, out["largest"] or 0.0)
    if solid:
        out["watertight"] = _open_edges(live)
    return out


def _mm(values) -> str:
    """Coordinates without the kernel's noise (-1e-15 is not a place)."""
    return ", ".join(f"{round(v, 3) + 0.0:.3f}" for v in values)


def render_fillet_probe(res: Dict[str, Any]) -> List[str]:
    size = res["size_in_source"]
    program = Path(res["source"]).name

    def _place(call) -> str:
        return ("" if call["file"] in (None, program) else f"{call['file']} ") + f"line {call['line']}"

    what = "corner" if res["chain"] and res["chain"][0]["type"] == "corner" else "edge"
    lines = [f"{res['op']} call {res['index']} in {res['source']}: {res['n_selected']} {what}(s) selected, size {size}"
             + (f", {_place(res)}" if res["line"] else "")
             + (": builds" if res["builds"] else f": FAILS ({res['error']})")]
    if res["note"]:
        lines.append(f"  {res['note']}")
    if len(res["calls"]) > 1:
        told = [f"{c['op']} {c['index']}" + (f" ({_place(c)})" if c["line"] else "") + (" FAILS" if c["error"] else " builds")
                for c in res["calls"]]
        lines.append(f"  the program's calls: {', '.join(told[:8])}" + (f" and {len(told) - 8} more" if len(told) > 8 else ""))
    if res.get("no_part"):
        return lines + [f"  {res['no_part']}"]
    lp = res["live_part"]
    lines.append((f"  live part: volume {lp['volume']:.4g}, {lp['solids']} solid(s), " if lp["solids"] else
                  f"  live sketch: area {lp['area']:.4g}, ") + f"{lp['faces']} faces, {lp['edges']} edges, valid {lp['is_valid']}")
    for e in res["chain"]:
        flag = "  SHORT" if e["short"] else ""
        if what == "corner":
            lines.append(f"  corner {e['i']}: at ({_mm(e['midpoint'])}), between sides of "
                         f"{' and '.join(f'{s:.3f}' for s in e['sides'])} mm{flag}")
        else:
            lines.append(f"  edge {e['i']}: {e['type']} {e['length']:.3f} mm at ({_mm(e['midpoint'])}){flag}")
    for s in res["steps"]:
        lines.append(f"  STEP {s['length']:.3f} mm ({s['type']}) at ({_mm(s['midpoint'])}) touching edge(s) {s['touches']}")
    for r, v in res["whole"].items():
        lines.append(f"  whole selection at {r}: {v}")
    if res["largest"]:
        lines.append(f"  whole selection takes up to about {res['largest']:.3g}, of the {size:g} asked for")
    alone = [row["takes"] for row in res["each"]]
    if not res["builds"] and len(alone) > 1 and all(t is not None and t >= size for t in alone):
        lines.append(f"  each {what} takes {size:g} alone: together they run into each other")
        clashes = res["clashes"] or {"pairs": [], "tried": 0, "of": 0}
        for c in clashes["pairs"][:4]:
            lines.append(f"    {what}s {c['i']} and {c['j']} fail as a pair: "
                         + (f"{c['apart']:.3f} mm apart" if c["apart"] > 1e-6 else "they meet")
                         + (f", together they take about {c['takes']:.3g}" if c["takes"] else ""))
        if len(clashes["pairs"]) > 4:
            lines.append(f"    and {len(clashes['pairs']) - 4} more pair(s)")
        if clashes["tried"] < clashes["of"]:
            lines.append(f"    tried: the nearest {clashes['tried']} of {clashes['of']} pairs")
        elif not clashes["pairs"]:
            lines.append("    no two of them set the limit: it takes more than two")
    elif len(alone) > 1 and alone[0] is not None and len(set(alone)) == 1:
        lines.append(f"  each {what} alone takes {alone[0]:.4g}")
    else:
        for row in res["each"]:
            takes = f"takes {row['takes']:.4g}" if row["takes"] is not None else "takes none of " + ", ".join(row["results"])
            lines.append(f"  {what} {row['i']} alone: {takes}")
    w = res.get("watertight")
    if w:
        lines.append(f"  watertight: {'yes' if w.get('ok') else 'NO'}" + (f" ({w['boundary_edges']} boundary edges)" if "boundary_edges" in w else f" ({w.get('error')})"))
    return lines


# --- draft: will the part leave its mold --------------------------------------------------------

def draft_analysis(shape, pull: Sequence[float] = (0.0, 0.0, 1.0), samples: int = 7,
                   perpendicular_deg: float = 1.0) -> Dict[str, Any]:
    """Face-by-face draft against a pull direction.

    The draft at a point is asin(n . d), with n the face's outward normal and d the unit pull, in
    degrees: positive means the face leans so it releases (the rule is the same for a pocket and a
    boss), zero is a vertical wall that drags, negative is an undercut that locks. Each face is sampled
    on a samples x samples grid of (u, v) inside it, so a curved face reports its range. A face whose
    normal is within ``perpendicular_deg`` of the pull everywhere (a floor, a top, a parting face) is
    reported as perpendicular and NOT given a draft: the analysis says what it cannot judge instead of
    folding it into a number.
    """
    b3d = _b3d()
    if len(pull) != 3 or not all(math.isfinite(v) for v in pull) or not any(pull):
        raise ValueError(f"the pull direction is three numbers x,y,z that are not all 0, not {tuple(pull)}")
    d = b3d.Vector(*pull).normalized()
    limit = math.cos(math.radians(perpendicular_deg))
    faces: List[Dict[str, Any]] = []
    for i, f in enumerate(shape.faces()):
        dots = []
        for a in range(samples):
            for b in range(samples):
                try:
                    dots.append(f.normal_at((a + 0.5) / samples, (b + 0.5) / samples).dot(d))
                except Exception as e:  # a degenerate patch has no normal; say so on the row
                    dots.append(float("nan"))
        c = f.center()
        row: Dict[str, Any] = {"index": i, "type": str(f.geom_type).split(".")[-1].lower(),
                               "center": [c.X, c.Y, c.Z], "area": float(f.area)}
        finite = [x for x in dots if x == x]
        if not finite:
            row.update({"class": "unmeasured"})
        elif all(abs(x) > limit for x in finite):
            row.update({"class": "perpendicular"})
        else:
            degs = [math.degrees(math.asin(max(-1.0, min(1.0, x)))) for x in finite]
            row.update({"class": "side", "min_deg": min(degs), "max_deg": max(degs)})
        faces.append(row)
    sides = [r for r in faces if r["class"] == "side"]
    return {"pull": [d.X, d.Y, d.Z], "samples": samples, "perpendicular_deg": perpendicular_deg,
            "faces": faces,
            "summary": {"side_faces": len(sides),
                        "perpendicular_faces": sum(1 for r in faces if r["class"] == "perpendicular"),
                        "unmeasured_faces": sum(1 for r in faces if r["class"] == "unmeasured"),
                        "min_deg": min((r["min_deg"] for r in sides), default=None),
                        "max_deg": max((r["max_deg"] for r in sides), default=None)}}


def draft_failures(res: Dict[str, Any], min_draft_deg: float) -> List[Dict[str, Any]]:
    """Side faces whose smallest draft is below ``min_draft_deg`` (undercuts are the negative ones)."""
    return [r for r in res["faces"] if r["class"] == "side" and r["min_deg"] < min_draft_deg - 1e-9]


def _draft_line(r: Dict[str, Any], kind: str) -> str:
    lo, hi = (round(r[k], 3) + 0.0 for k in ("min_deg", "max_deg"))            # + 0.0: no "-0.000"
    return f"  face {r['index']} {r['type']} at ({_mm(r['center'])}): {lo:+.3f} .. {hi:+.3f} deg  {kind}"


def render_draft(res: Dict[str, Any], min_draft_deg: Optional[float] = None, show: int = 12) -> List[str]:
    """What the draft says about leaving the mold. Without a minimum the faces that lock are named all the same: an
    angle in a range is easily read past."""
    s = res["summary"]
    rng = "n/a" if s["min_deg"] is None else f"{round(s['min_deg'], 3) + 0.0:+.3f} .. {round(s['max_deg'], 3) + 0.0:+.3f} deg"
    lines = [f"pull {tuple(round(v, 4) + 0.0 for v in res['pull'])}: {s['side_faces']} side face(s), draft {rng}; "
             f"{s['perpendicular_faces']} perpendicular to the pull (not judged)"
             + (f"; {s['unmeasured_faces']} unmeasured" if s["unmeasured_faces"] else "")]
    sides = [r for r in res["faces"] if r["class"] == "side"]
    kind = lambda r: "UNDERCUT" if r["min_deg"] < -1e-6 else ("no draft" if r["max_deg"] < 1e-6 else "too little")
    if min_draft_deg is None:
        locks = sorted((r for r in sides if kind(r) == "UNDERCUT"), key=lambda r: r["min_deg"])
        drags = sum(1 for r in sides if kind(r) == "no draft")
        if locks:
            lines.append(f"undercut, it locks along this pull: {len(locks)} face(s)" + (", the worst 3:" if len(locks) > 3 else ""))
            lines += [_draft_line(r, "UNDERCUT") for r in locks[:3]]
        if drags:
            lines.append(f"no draft, it drags: {drags} face(s) (--min-draft DEG lists them)")
        return lines
    bad = draft_failures(res, min_draft_deg)
    lines.append(f"minimum draft {min_draft_deg:g} deg: " + ("PASS" if not bad else f"{len(bad)} face(s) below it"))
    return lines + [_draft_line(r, kind(r)) for r in sorted(bad, key=lambda r: r["min_deg"])[:show]]
