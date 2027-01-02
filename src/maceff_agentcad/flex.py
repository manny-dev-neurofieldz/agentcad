"""The flex probe: a flat compliant part's strain, its stops and its pins, by linear plane stress on a pixel grid.

A spring arm, a pawl, a snap hook: parts whose job is to bend, whose limits are a stop they land on or a pin that
drives them. The probe cuts the part at one plane, fills the section with square cells, holds the regions the spec
names, and applies its loads: a force on a patch, a prescribed travel of a patch, or a rigid circular pin carried
along a path. Gaps between named faces close and carry force only once closed (unilateral contact, by penalty, the
contact set iterated to a fixed point). Each result is solved from two starts, every contact open and every gap
closed; a run that does not reach a fixed point, or whose two starts end in different states, is reported as
**not settled**, never as a number.

Units: mm, N, MPa. The solve is done for unit modulus and thickness; a force load scales by 1/(E t), stress is
strain times E. The limits of the model are printed with every result (``LIMITS``).

The spec is TOML; see ``maceff_agentcad policy read maceff-agentcad-probe-flex`` for its tables and a worked example.
"""
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from maceff_agentcad import whole

#: What the model is, printed with every result.
LIMITS = ("linear elastic plane stress on square cells, small displacement (gaps and pin normals are read from the "
          "displaced shape); frictionless contact by penalty; stress read as a 3x3 cell average away from loads, "
          "holds and contacts; one plane through the part, constant thickness")

#: Contact stiffness, in units of E times thickness: stiff against the cells, soft enough to stay well conditioned.
K_PEN = 50.0
#: A gap counts as closed when its closure is within this of zero (mm).
CLOSE_TOL = 1e-9
#: Two starts agree when their displacements differ by less than this fraction of the larger (or 1e-5 mm).
AGREE = 1e-3
#: How far (in cells) the pad-to-stop distance in the section may differ from a gap's stated value.
GAP_TOL = 0.6
NU_DEFAULT = 0.34


class FlexUnavailable(RuntimeError):
    """scipy or matplotlib is missing: the probe refuses by name, as an engine that is not installed does."""


def _deps():
    try:
        import numpy as np
        import scipy.sparse as sp
        import scipy.sparse.linalg as spla
        from scipy import ndimage
        from matplotlib.path import Path as MplPath
    except ImportError as e:
        raise FlexUnavailable(f"the flex probe needs scipy and matplotlib ({e.name} is not installed): "
                              f'pip install "maceff-agentcad[flex]"') from None
    return np, sp, spla, ndimage, MplPath


# --- the spec ----------------------------------------------------------------------------------------------

class SpecError(ValueError):
    """A spec entry that cannot be used; the message names the table and key."""


def _num(v, where):
    try:
        return float(v)
    except (TypeError, ValueError):
        raise SpecError(f"{where}: {v!r} is not a number") from None


def _pt(v, where):
    if not isinstance(v, (list, tuple)) or len(v) != 2:
        raise SpecError(f"{where}: expected [u, v], got {v!r}")
    return (_num(v[0], where), _num(v[1], where))


def _region(d, where):
    """``{circle = [u, v, r]}``, ``{ring = [u, v, r_in, r_out]}``, ``{box = [u0, v0, u1, v1]}`` or
    ``{segment = [[u, v], [u, v]], tol = mm}``."""
    if not isinstance(d, dict):
        raise SpecError(f"{where}: a region is a table with circle, ring, box or segment")
    if "ring" in d:
        c = d["ring"]
        if not isinstance(c, (list, tuple)) or len(c) != 4:
            raise SpecError(f"{where}.ring: expected [u, v, r_in, r_out]")
        return {"ring": tuple(_num(x, where + ".ring") for x in c)}
    if "circle" in d:
        c = d["circle"]
        if not isinstance(c, (list, tuple)) or len(c) != 3:
            raise SpecError(f"{where}.circle: expected [u, v, r]")
        return {"circle": tuple(_num(x, where + ".circle") for x in c)}
    if "box" in d:
        b = d["box"]
        if not isinstance(b, (list, tuple)) or len(b) != 4:
            raise SpecError(f"{where}.box: expected [u0, v0, u1, v1]")
        return {"box": tuple(_num(x, where + ".box") for x in b)}
    if "segment" in d:
        s = d["segment"]
        if not isinstance(s, (list, tuple)) or len(s) != 2:
            raise SpecError(f"{where}.segment: expected [[u, v], [u, v]]")
        return {"segment": (_pt(s[0], where + ".segment"), _pt(s[1], where + ".segment")),
                "tol": _num(d.get("tol", 0.0), where + ".tol")}
    raise SpecError(f"{where}: a region names circle, ring, box or segment")


PLANES = {"XY": (0, 1, 2), "XZ": (0, 2, 1), "YZ": (1, 2, 0)}


@dataclass
class Spec:
    plane: str
    offset: float
    grid: float
    thickness: float
    nu: float
    held: List[Dict[str, Any]]
    loads: Dict[str, Dict[str, Any]]
    gaps: Dict[str, Dict[str, Any]]
    pins: Dict[str, Dict[str, Any]]
    watches: Dict[str, Dict[str, Any]]
    peaks: Dict[str, Dict[str, Any]]
    materials: List[Dict[str, Any]]
    cases: Dict[str, Dict[str, Any]]
    iterations: int
    exclude: float


def parse_spec(data: Dict[str, Any]) -> Spec:
    """A spec table (from TOML) -> Spec. SpecError names the first entry that cannot be used."""
    sec = data.get("section")
    if not isinstance(sec, dict):
        raise SpecError("[section]: missing; it names the plane, the grid and the thickness")
    plane = str(sec.get("plane", "XY")).upper()
    if plane not in PLANES:
        raise SpecError(f"[section].plane: {plane!r} is not one of {', '.join(PLANES)}")
    grid = _num(sec.get("grid", 0.05), "[section].grid")
    if grid <= 0:
        raise SpecError("[section].grid: a cell size is above 0")
    if "thickness" not in sec:
        raise SpecError("[section].thickness: missing (mm, the part's extent across the plane)")
    thickness = _num(sec["thickness"], "[section].thickness")
    held = [_region(r, f"[[held]] {i + 1}") for i, r in enumerate(data.get("held", []))]
    if not held:
        raise SpecError("[[held]]: at least one held region, or the part floats")

    loads = {}
    for i, d in enumerate(data.get("load", [])):
        where = f"[[load]] {d.get('name', i + 1)}"
        if "name" not in d:
            raise SpecError(f"{where}: needs a name")
        rec = {"at": _region(d.get("at"), where + ".at")}
        if ("force" in d) == ("travel" in d):
            raise SpecError(f"{where}: give force = [Fu, Fv] (N) or travel = [du, dv] (mm), one of them")
        if "force" in d:
            rec["force"] = _pt(d["force"], where + ".force")
        else:
            rec["travel"] = _pt(d["travel"], where + ".travel")
        loads[d["name"]] = rec

    gaps = {}
    for i, d in enumerate(data.get("gap", [])):
        where = f"[[gap]] {d.get('name', i + 1)}"
        if "name" not in d:
            raise SpecError(f"{where}: needs a name")
        n = _pt(d.get("normal"), where + ".normal")
        ln = math.hypot(*n)
        if ln == 0:
            raise SpecError(f"{where}.normal: a direction is not zero")
        g = _num(d.get("gap"), where + ".gap")
        if g < 0:
            raise SpecError(f"{where}.gap: a gap is 0 or more")
        gaps[d["name"]] = {"pad": _region(d.get("pad"), where + ".pad"),
                           "stop": _region(d["stop"], where + ".stop") if "stop" in d else None,
                           "normal": (n[0] / ln, n[1] / ln), "gap": g, "name": d["name"]}

    pins = {}
    for i, d in enumerate(data.get("pin", [])):
        where = f"[[pin]] {d.get('name', i + 1)}"
        if "name" not in d:
            raise SpecError(f"{where}: needs a name")
        rec = {"centre": _pt(d.get("centre"), where + ".centre"), "r": _num(d.get("r"), where + ".r"),
               "steps": int(_num(d.get("steps", 20), where + ".steps"))}
        if "rotate" in d:
            rot = d["rotate"]
            rec["rotate"] = {"about": _pt(rot.get("about", [0, 0]), where + ".rotate.about"),
                             "deg": _num(rot.get("deg"), where + ".rotate.deg")}
        elif "translate" in d:
            rec["translate"] = _pt(d["translate"], where + ".translate")
        else:
            raise SpecError(f"{where}: give its path, rotate = {{about = [u, v], deg = D}} or translate = [du, dv]")
        if rec["steps"] < 1:
            raise SpecError(f"{where}.steps: at least 1")
        pins[d["name"]] = rec

    watches = {}
    for i, d in enumerate(data.get("watch", [])):
        where = f"[[watch]] {d.get('name', i + 1)}"
        if "name" not in d:
            raise SpecError(f"{where}: needs a name")
        rec = {"at": _region(d.get("at"), where + ".at")}
        if "radial_about" in d:
            rec["radial_about"] = _pt(d["radial_about"], where + ".radial_about")
        else:
            dd = _pt(d.get("direction"), where + ".direction")
            ln = math.hypot(*dd)
            if ln == 0:
                raise SpecError(f"{where}.direction: a direction is not zero")
            rec["direction"] = (dd[0] / ln, dd[1] / ln)
        if "clear" in d:
            rec["clear"] = _num(d["clear"], where + ".clear")
        watches[d["name"]] = rec

    peaks = {}
    for i, d in enumerate(data.get("peak", [])):
        where = f"[[peak]] {d.get('name', i + 1)}"
        if "name" not in d:
            raise SpecError(f"{where}: needs a name")
        peaks[d["name"]] = _region(d.get("in"), where + ".in")

    materials = []
    for i, d in enumerate(data.get("material", [])):
        where = f"[[material]] {d.get('name', i + 1)}"
        if "name" not in d or "E" not in d:
            raise SpecError(f"{where}: needs a name and E (MPa)")
        materials.append({"name": str(d["name"]), "E": _num(d["E"], where + ".E"),
                          "yield": _num(d["yield"], where + ".yield") if "yield" in d else None})
    if not materials:
        raise SpecError("[[material]]: at least one, with E (MPa) and yield (MPa)")

    cases = {}
    for i, d in enumerate(data.get("case", [])):
        where = f"[[case]] {d.get('name', i + 1)}"
        if "name" not in d:
            raise SpecError(f"{where}: needs a name")
        rec = {"loads": list(d.get("loads", [])), "gaps": list(d.get("gaps", list(gaps))),
               "pins": list(d.get("pins", [])), "scale": [_num(s, where + ".scale") for s in d.get("scale", [1.0])],
               "text": str(d.get("text", ""))}
        for key, table in (("loads", loads), ("gaps", gaps), ("pins", pins)):
            for name in rec[key]:
                if name not in table:
                    raise SpecError(f"{where}.{key}: {name!r} is not a [[{key[:-1]}]] of this spec")
        if not rec["loads"] and not rec["pins"]:
            raise SpecError(f"{where}: names no load and no pin")
        cases[d["name"]] = rec
    if not cases:
        raise SpecError("[[case]]: at least one")
    return Spec(plane, _num(sec.get("offset", 0.0), "[section].offset"), grid, thickness,
                _num(sec.get("nu", NU_DEFAULT), "[section].nu"), held, loads, gaps, pins, watches, peaks, materials, cases,
                int(_num(data.get("solver", {}).get("iterations", 40), "[solver].iterations")),
                _num(data.get("solver", {}).get("exclude", 0.3), "[solver].exclude"))


def load_spec(path: Path) -> Spec:
    from maceff_agentcad.config import tomllib
    from maceff_agentcad.textfile import NotUtf8, read_utf8

    if tomllib is None:
        raise SpecError(f"--spec {path}: reading TOML on this Python needs tomli (pip install tomli)")
    try:
        data = tomllib.loads(read_utf8(path))
    except OSError as e:
        raise SpecError(f"--spec {path}: {e.strerror}") from None
    except NotUtf8 as e:
        raise SpecError(f"--spec {e}") from None
    except tomllib.TOMLDecodeError as e:
        raise SpecError(f"--spec {path}: not TOML ({e})") from None
    return parse_spec(data)


# --- the section --------------------------------------------------------------------------------------------

def _chain(w, ds, axes):
    """A wire's edges sampled head to tail into one closed polygon (the edge list is not ordered)."""
    np = _deps()[0]
    segs = []
    for e in w.edges():
        n = max(4, int(e.length / ds))
        pts = []
        for i in range(n + 1):
            p = e.position_at(i / n)
            c = (p.X, p.Y, p.Z)
            pts.append((c[axes[0]], c[axes[1]]))
        segs.append(np.array(pts))
    out = [segs.pop(0)]
    while segs:
        end = out[-1][-1]
        best, how, dist = None, None, 1e9
        for k, sg in enumerate(segs):
            for rev in (False, True):
                d = float(np.hypot(*(end - (sg[-1] if rev else sg[0]))))
                if d < dist:
                    best, how, dist = k, rev, d
        if dist > 1e-3:
            raise ValueError(f"the section's loop does not chain (a gap of {dist:.4f} mm)")
        sg = segs.pop(best)
        out.append(sg[::-1] if how else sg)
    return np.vstack([sg[:-1] for sg in out])


def section(shape, plane: str, offset: float, ds: float) -> Tuple[List[Any], float]:
    """The part's section at the plane: its loops as polygons in the plane's (u, v) and its exact area."""
    from maceff_agentcad import probe

    b3d = probe._b3d()
    axes = PLANES[plane]
    normal = [0.0, 0.0, 0.0]
    normal[axes[2]] = 1.0
    origin = [0.0, 0.0, 0.0]
    origin[axes[2]] = offset
    xdir = [0.0, 0.0, 0.0]
    xdir[axes[0]] = 1.0
    cut = shape.intersect(b3d.Plane(origin=tuple(origin), x_dir=tuple(xdir), z_dir=tuple(normal)))
    faces = cut.faces() if cut is not None else []
    if not faces:
        raise ValueError(f"the plane {plane} at {offset:g} does not cut the part")
    area = sum(float(f.area) for f in faces)
    loops = []
    for f in faces:
        for w in f.wires():
            loops.append(_chain(w, ds, axes))
    return loops, area


# --- the grid and its solver -------------------------------------------------------------------------------

def _q4(h, nu):
    """Element stiffness (unit E and thickness) with the shear term at one point (no shear locking in bending),
    the material matrix, and the centre strain matrix."""
    np = _deps()[0]
    D = (1.0 / (1.0 - nu ** 2)) * np.array([[1, nu, 0], [nu, 1, 0], [0, 0, (1 - nu) / 2]])
    Dn = D.copy()
    Dn[2, 2] = 0.0
    Ds = np.zeros((3, 3))
    Ds[2, 2] = D[2, 2]

    def bmat(xi, eta):
        dN = 0.25 * np.array([[-(1 - eta), (1 - eta), (1 + eta), -(1 + eta)],
                              [-(1 - xi), -(1 + xi), (1 + xi), (1 - xi)]])
        d = dN / (h / 2.0)
        B = np.zeros((3, 8))
        B[0, 0::2] = d[0]
        B[1, 1::2] = d[1]
        B[2, 0::2] = d[1]
        B[2, 1::2] = d[0]
        return B

    g = 1.0 / math.sqrt(3.0)
    J = (h / 2.0) ** 2
    Ke = np.zeros((8, 8))
    for xi in (-g, g):
        for eta in (-g, g):
            B = bmat(xi, eta)
            Ke += B.T @ Dn @ B * J
    Bc = bmat(0.0, 0.0)
    Ke += Bc.T @ Ds @ Bc * 4 * J
    # one-point shear leaves an hourglass mode in shear alone; a small fraction of the full shear term stops it
    Kfull = np.zeros((8, 8))
    for xi in (-g, g):
        for eta in (-g, g):
            B = bmat(xi, eta)
            Kfull += B.T @ Ds @ B * J
    Ke += 0.02 * (Kfull - Bc.T @ Ds @ Bc * 4 * J)
    return Ke, D, Bc


class Grid:
    """Square cells filling the section; nodes numbered on the full lattice."""

    def __init__(self, polys, h, nu):
        np, sp, spla, ndimage, MplPath = _deps()
        allp = np.vstack(polys)
        pad = 2 * h
        self.u0, self.v0 = allp.min(0) - pad
        u1, v1 = allp.max(0) + pad
        self.nu_, self.nv = int(math.ceil((u1 - self.u0) / h)), int(math.ceil((v1 - self.v0) / h))
        cu = self.u0 + (np.arange(self.nu_) + 0.5) * h
        cv = self.v0 + (np.arange(self.nv) + 0.5) * h
        U, V = np.meshgrid(cu, cv, indexing="ij")
        pts = np.column_stack([U.ravel(), V.ravel()])
        inside = np.zeros(len(pts), dtype=bool)
        for poly in polys:                       # even-odd over every loop
            inside ^= MplPath(poly).contains_points(pts)
        mask = inside.reshape(self.nu_, self.nv)
        lab, n = ndimage.label(mask)             # cells joined by an edge
        self.islands_dropped = 0
        if n > 1:
            sizes = ndimage.sum(mask, lab, range(1, n + 1))
            keep = 1 + int(np.argmax(sizes))
            self.islands_dropped = int(mask.sum() - sizes.max())
            mask = lab == keep
        self.mask, self.h = mask, h
        self.Ke, self.D, self.Bc = _q4(h, nu)
        ii, jj = np.nonzero(mask)
        self.ii, self.jj = ii, jj
        nvp = self.nv + 1
        self.enodes = np.stack([ii * nvp + jj, (ii + 1) * nvp + jj, (ii + 1) * nvp + jj + 1, ii * nvp + jj + 1], axis=1)
        self.edof = np.empty((len(ii), 8), dtype=np.int64)
        self.edof[:, 0::2] = 2 * self.enodes
        self.edof[:, 1::2] = 2 * self.enodes + 1
        self.nodes = np.unique(self.enodes)
        self.ndof = 2 * (self.nu_ + 1) * nvp
        nn = self.ndof // 2
        self.X = np.zeros(nn)
        self.Y = np.zeros(nn)
        self.X[self.nodes] = self.u0 + (self.nodes // nvp) * h
        self.Y[self.nodes] = self.v0 + (self.nodes % nvp) * h
        cells = np.bincount(self.enodes.ravel(), minlength=nn)
        self.boundary = self.nodes[cells[self.nodes] < 4]
        self.cu = self.u0 + (ii + 0.5) * h
        self.cv = self.v0 + (jj + 0.5) * h
        ne = len(self.edof)
        rows = np.repeat(self.edof, 8, axis=1).ravel()
        cols = np.tile(self.edof, (1, 8)).ravel()
        self.K = sp.coo_matrix((np.tile(self.Ke.ravel(), ne), (rows, cols)), shape=(self.ndof, self.ndof)).tocsr()

    @property
    def area(self):
        return float(self.mask.sum()) * self.h ** 2

    def select(self, region, boundary_only=False):
        nodes = self.boundary if boundary_only else self.nodes
        return nodes[self.inside(region, self.X[nodes], self.Y[nodes])]

    def inside(self, region, x, y):
        """Which of the points (x, y) lie in the region."""
        np = _deps()[0]
        if "ring" in region:
            cu, cv, r0, r1 = region["ring"]
            d = np.hypot(x - cu, y - cv)
            sel = (d >= r0) & (d <= r1)
        elif "circle" in region:
            cu, cv, r = region["circle"]
            sel = np.hypot(x - cu, y - cv) <= r
        elif "box" in region:
            a, b, c, d = region["box"]
            sel = (x >= min(a, c)) & (x <= max(a, c)) & (y >= min(b, d)) & (y <= max(b, d))
        else:
            (pu, pv), (qu, qv) = region["segment"]
            L = math.hypot(qu - pu, qv - pv) or 1e-12
            du, dv = (qu - pu) / L, (qv - pv) / L
            t = (x - pu) * du + (y - pv) * dv
            off = np.abs(-(x - pu) * dv + (y - pv) * du)
            tol = region.get("tol") or 1.5 * self.h
            sel = (t >= -1e-9) & (t <= L + 1e-9) & (off <= tol)
        return sel

    def stress_over_E(self, u):
        """Von Mises stress over E per cell, as a 3x3 average over material cells."""
        np = _deps()[0]
        eps = u[self.edof] @ self.Bc.T
        sig = eps @ self.D.T
        sx, sy, t = sig[:, 0], sig[:, 1], sig[:, 2]
        vm = np.sqrt(np.maximum(sx ** 2 - sx * sy + sy ** 2 + 3 * t ** 2, 0.0))
        g = np.zeros(self.mask.shape)
        c = np.zeros(self.mask.shape)
        g[self.ii, self.jj] = vm
        c[self.ii, self.jj] = 1.0
        acc = np.zeros_like(g)
        cnt = np.zeros_like(g)
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                acc += np.roll(np.roll(g, di, 0), dj, 1)
                cnt += np.roll(np.roll(c, di, 0), dj, 1)
        return (acc / np.maximum(cnt, 1))[self.ii, self.jj], vm


# --- contact ------------------------------------------------------------------------------------------------

def _pairs(grid, gap):
    """Each pad node with the stop node opposite it across the gap (or the ground, when the gap has no stop)."""
    np = _deps()[0]
    pad = grid.select(gap["pad"], boundary_only=True)
    n, g = gap["normal"], gap["gap"]
    if len(pad) == 0:
        raise SpecError(f"[[gap]] {gap.get('name', '?')}.pad: its region holds no node on the section's outline")
    if gap["stop"] is None:
        return [(int(p), None, n, g) for p in pad]
    stop = grid.select(gap["stop"], boundary_only=True)
    if len(stop) == 0:
        raise SpecError(f"[[gap]] {gap.get('name', '?')}.stop: its region holds no node on the section's outline")
    out = []
    for p in pad:
        tu, tv = grid.X[p] + g * n[0], grid.Y[p] + g * n[1]
        d = np.hypot(grid.X[stop] - tu, grid.Y[stop] - tv)
        j = int(np.argmin(d))
        if d[j] <= 2.5 * grid.h:
            out.append((int(p), int(stop[j]), n, g))
    # the solve uses the spec's gap: it must be the gap the section has, or a settled result is silently wrong,
    # also when it is so far off that no node of the stop was found there.
    # The section's gap is the closest approach along the normal between a pad node and a stop node in line
    # with it, measured without the spec's value (pairing by it would pull the measure toward it).
    dx = grid.X[stop][None, :] - grid.X[pad][:, None]
    dy = grid.Y[stop][None, :] - grid.Y[pad][:, None]
    along = dx * n[0] + dy * n[1]
    across = np.abs(-dx * n[1] + dy * n[0])
    inline = (across <= 0.5 * grid.h) & (along > -0.5 * grid.h)
    if not inline.any():
        raise SpecError(f"[[gap]] {gap.get('name', '?')}: no stop node lies in line with the pad along the normal")
    measured = float(along[inline].min())
    if abs(measured - g) > GAP_TOL * grid.h:
        raise SpecError(f"[[gap]] {gap.get('name', '?')}.gap: the spec says {g:g} mm, but the pad and the stop are "
                        f"{measured:.3g} mm apart along the normal in the section (grid {grid.h:g} mm); "
                        f"give the gap the geometry has, or move the regions")
    return out


class Problem:
    """One case on one grid: holds, prescribed travels, gap pairs and pins, solved by an active-set fixed point."""

    def __init__(self, grid: Grid, held_nodes, iterations: int):
        np, sp, spla, _, _ = _deps()
        self.grid, self.iterations = grid, iterations
        self.fixed = np.zeros(grid.ndof, dtype=bool)
        self.fixed[2 * held_nodes] = True
        self.fixed[2 * held_nodes + 1] = True

    def solve(self, f, prescribed, pairs, pins, start_closed, u0=None):
        """f: unit-E forces; prescribed: {dof: value}; pairs: gap pairs; pins: [(centre, r, candidates)].
        Returns (u, record) where record holds the contact state, iterations and whether it settled."""
        np, sp, spla, _, _ = _deps()
        G = self.grid
        free = np.zeros(G.ndof, dtype=bool)
        free[2 * G.nodes] = True
        free[2 * G.nodes + 1] = True
        free &= ~self.fixed
        upre = np.zeros(G.ndof)
        for d, v in prescribed.items():
            free[d] = False
            upre[d] = v
        idx = np.nonzero(free)[0]
        red = -np.ones(G.ndof, dtype=np.int64)
        red[idx] = np.arange(len(idx))
        K0 = G.K
        u = upre.copy() if u0 is None else u0.copy()
        for d, v in prescribed.items():
            u[d] = v
        active = None                                   # first pass: every contact open, or every one closed
        settled, it, du = False, 0, float("inf")
        cons_last = []
        sizes: List[int] = []
        # each pass that does not settle changes the closed set; one that only frees nodes frees at least one, so a
        # set of n gap pairs needs at most about n passes: [solver].iterations is a floor, not a cap below that
        limit = _pass_limit(self.iterations, len(pairs))
        for it in range(1, limit + 1):
            cons = []                                   # (key, [(dof, coef)], gap): closure = sum(u*coef) - gap
            for i, (p, s, n, g) in enumerate(pairs):
                dofs = [(2 * p, n[0]), (2 * p + 1, n[1])] + ([(2 * s, -n[0]), (2 * s + 1, -n[1])] if s is not None else [])
                cons.append((("g", i), dofs, g))
            for k, (c, r, cand) in enumerate(pins):
                vx = G.X[cand] + u[2 * cand] - c[0]
                vy = G.Y[cand] + u[2 * cand + 1] - c[1]
                dist = np.hypot(vx, vy)
                for p, nx, ny, dd in zip(cand, vx / np.maximum(dist, 1e-12), vy / np.maximum(dist, 1e-12), dist):
                    if dd < r + 3 * G.h:
                        g = nx * (G.X[p] - c[0]) + ny * (G.Y[p] - c[1]) - r
                        cons.append((("p", k, int(p)), [(2 * int(p), -nx), (2 * int(p) + 1, -ny)], g))
            keys = {key for key, _, _ in cons}
            if active is None:
                if start_closed:
                    active = set(keys)
                else:                                   # what the starting shape already touches
                    active = {key for key, dofs, g in cons if sum(u[d] * cf for d, cf in dofs) - g > -CLOSE_TOL}
            else:
                active &= keys
            rows, cols, vals = [], [], []
            f_red = f[idx] - (K0 @ upre)[idx]
            for key, dofs, g in cons:
                if key not in active:
                    continue
                for da, ca in dofs:
                    if red[da] < 0:
                        continue
                    f_red[red[da]] += K_PEN * g * ca
                    for db, cb in dofs:
                        if red[db] >= 0:
                            rows.append(red[da])
                            cols.append(red[db])
                            vals.append(K_PEN * ca * cb)
                        else:
                            f_red[red[da]] -= K_PEN * ca * cb * upre[db]
            K = K0[idx][:, idx]
            if rows:
                K = K + sp.coo_matrix((vals, (rows, cols)), shape=(len(idx), len(idx))).tocsr()
            un = upre.copy()
            un[idx] = spla.spsolve(K.tocsc(), f_red)
            du = float(np.abs(un - u).max())
            u = un
            closure = {key: sum(u[d] * cf for d, cf in dofs) - g for key, dofs, g in cons}
            new = {key for key, c in closure.items() if c > -CLOSE_TOL}
            cons_last = cons
            # a fixed point: the closed set reproduces itself and the shape has stopped moving
            if new == active and du < 1e-7 + 1e-6 * max(float(np.abs(u).max()), 1e-9):
                settled = True
                break
            sizes.append(len(new) if new <= active else -1)    # -1: the set grew or changed, not only shrank
            active = new
        forces = {}
        for key, dofs, g in cons_last:
            c = sum(u[d] * cf for d, cf in dofs) - g
            if c > 0:
                forces[key] = (K_PEN * c, dofs)
        shrinking = bool(sizes) and all(x >= 0 for x in sizes[-3:])
        return u, {"settled": settled, "iterations": it, "shrinking": shrinking and not settled,
                   "last_change": du, "closure": {
            key: sum(u[d] * cf for d, cf in dofs) - g for key, dofs, g in cons_last}, "forces": forces}


def _pass_limit(iterations: int, gap_pairs: int) -> int:
    """Passes allowed: [solver].iterations, raised to the gap pairs plus ten (a closed set that only shrinks
    frees at least one pair a pass)."""
    return max(iterations, gap_pairs + 10)


def _unsettled(ra, rb) -> str:
    if ra.get("shrinking") or rb.get("shrinking"):
        return "the closed set was still shrinking when the passes ran out: raise [solver].iterations"
    return "no fixed point within [solver].iterations: the closed set changes back and forth"


def _agree(np, ua, ub):
    scale = max(float(np.abs(ua).max()), float(np.abs(ub).max()), 1e-9)
    return float(np.abs(ua - ub).max()) <= max(AGREE * scale, 1e-5)


# --- running a spec -----------------------------------------------------------------------------------------

def _watch(grid, w, u):
    np = _deps()[0]
    nodes = grid.select(w["at"])
    if len(nodes) == 0:
        return None
    px, py = grid.X[nodes].mean(), grid.Y[nodes].mean()
    ux, uy = u[2 * nodes].mean(), u[2 * nodes + 1].mean()
    rec = {"displaced_at": [round(float(px + ux), 5), round(float(py + uy), 5)]}
    if "radial_about" in w:
        a, b = w["radial_about"]
        r0 = math.hypot(px - a, py - b) or 1e-12
        er = ((px - a) / r0, (py - b) / r0)
        linear = ux * er[0] + uy * er[1]
        # a linear model turns a rotation into a tangent: across it the radius is wrong by about d^2 / r, a size it
        # cannot see; both readings of the same linear field differ by just that, so neither is a second opinion
        tangential = abs(ux * er[1] - uy * er[0])
        err = tangential ** 2 / r0
    else:
        d = w["direction"]
        linear = ux * d[0] + uy * d[1]
        err = 0.0
    rec.update(linear_mm=round(float(linear), 5), model_error_mm=round(float(err), 5))
    if "clear" in w:
        c = w["clear"]
        rec["clear_mm"] = c
        if abs(linear - c) <= err:
            rec["verdict"] = "WITHIN THE MODEL'S ERROR"
        else:
            rec["verdict"] = "CLEAR" if ((linear >= c) if c >= 0 else (linear <= c)) else "NOT CLEAR"
    return rec


def run(source: Path, spec: Spec, defines=None, only_case: Optional[str] = None, png_dir: Optional[Path] = None,
        polys=None) -> Dict[str, Any]:
    """Every case of the spec (or one), for every material and scale: the probe's record."""
    np = _deps()[0]
    if only_case is not None and only_case not in spec.cases:
        raise SpecError(f"--case {only_case}: the spec's cases are {', '.join(spec.cases)}")
    if polys is None:
        from maceff_agentcad import probe
        shape = probe.load_shape(Path(source), defines)
        polys, exact = section(shape, spec.plane, spec.offset, spec.grid / 5)
    else:
        exact = None
    grid = Grid(polys, spec.grid, spec.nu)
    holds = [grid.select(r) for r in spec.held]
    for i, nodes in enumerate(holds):
        if len(nodes) == 0:
            raise SpecError(f"[[held]] {i + 1}: its region holds no cell of the section")
    held = np.unique(np.concatenate(holds))
    for name, w in spec.watches.items():
        if len(grid.select(w["at"])) == 0:
            raise SpecError(f"[[watch]] {name}: its region holds no cell of the section")
    out: Dict[str, Any] = {"source": str(source), "plane": spec.plane, "offset": spec.offset, "grid_mm": spec.grid,
                           "thickness_mm": spec.thickness, "cells": int(grid.mask.sum()),
                           "area_mm2": round(grid.area, 4), "section_area_mm2": None if exact is None else round(exact, 4),
                           "islands_dropped_cells": grid.islands_dropped, "limits": LIMITS, "cases": {}}
    prob = Problem(grid, held, spec.iterations)
    for cname, case in spec.cases.items():
        if only_case is not None and cname != only_case:
            continue
        pairs, tags = [], []
        for gname in case["gaps"]:
            ps = _pairs(grid, spec.gaps[gname])
            pairs += ps
            tags += [gname] * len(ps)
        near = np.concatenate([held] + [grid.select(spec.loads[n]["at"]) for n in case["loads"]]
                              + [np.array([p for p, _, _, _ in pairs] + [s for _, s, _, _ in pairs if s is not None], dtype=np.int64)])
        cx, cy = grid.X[near], grid.Y[near]
        rows = []
        if case["pins"]:
            rows = _run_pins(np, grid, prob, spec, case, pairs, tags, cx, cy, png_dir, cname, polys)
        else:
            rows = _run_loads(np, grid, prob, spec, case, pairs, tags, cx, cy, png_dir, cname, polys)
        out["cases"][cname] = {"text": case["text"], "gap_pairs": {g: tags.count(g) for g in case["gaps"]}, "results": rows}
    return out


def _away_mask(np, grid, cx, cy, exclude):
    """Cells farther than `exclude` from every hold, load and contact node."""
    if len(cx) == 0:
        return np.ones(len(grid.cu), dtype=bool)
    from scipy.spatial import cKDTree
    d, _ = cKDTree(np.column_stack([cx, cy])).query(np.column_stack([grid.cu, grid.cv]))
    return d > exclude


def _named_peaks(np, grid, u, spec, E=None):
    """The peak strain inside each [[peak]] region (no exclusion: the region is where it is wanted)."""
    if not spec.peaks:
        return {}
    sm, _ = grid.stress_over_E(u)
    out = {}
    for name, region in spec.peaks.items():
        cells = grid.inside(region, grid.cu, grid.cv)
        if not cells.any():
            raise SpecError(f"[[peak]] {name}: its region holds no cell of the section")
        k = int(np.argmax(np.where(cells, sm, -1.0)))
        rec = {"strain": round(float(sm[k]), 6), "at": (round(float(grid.cu[k]), 3), round(float(grid.cv[k]), 3))}
        if E is not None:
            rec["stress_MPa"] = round(float(sm[k]) * E, 3)
        out[name] = rec
    return out


def _peak(np, grid, u, away):
    sm, raw = grid.stress_over_E(u)
    vals = np.where(away, sm, 0.0)
    k = int(np.argmax(vals))
    return float(vals[k]), (round(float(grid.cu[k]), 3), round(float(grid.cv[k]), 3))


def _cells_across(np, grid, k) -> float:
    """Cells over the half-thickness at cell k: the material along the inward normal there, halved. The normal
    points from the nearest cell outside the part to k; at a root, where an arm meets a thicker base, that line
    crosses the arm, not the base."""
    ndimage = _deps()[3]
    if getattr(grid, "_nearest_out", None) is None:
        _, grid._nearest_out = ndimage.distance_transform_edt(grid.mask, return_indices=True)
    mask = grid.mask
    i0, j0 = int(grid.ii[k]), int(grid.jj[k])
    oi, oj = grid._nearest_out[0][i0, j0], grid._nearest_out[1][i0, j0]
    di, dj = i0 - oi, j0 - oj
    ln = math.hypot(di, dj) or 1.0
    di, dj = di / ln, dj / ln
    t = 0.0
    while True:                                        # march inward in half-cell steps until the outline
        a, b = int(round(i0 + (t + 0.5) * di)), int(round(j0 + (t + 0.5) * dj))
        if not (0 <= a < mask.shape[0] and 0 <= b < mask.shape[1] and mask[a, b]):
            break
        t += 0.5
    return (t + 1.0) / 2.0                             # the line from k's outer face to the far side, halved


def _low_reading(np, grid, u, away) -> Dict[str, float]:
    """A peak at a surface is a cell average: it reads low by about one cell over the half-thickness there."""
    sm, _ = grid.stress_over_E(u)
    k = int(np.argmax(np.where(away, sm, 0.0)))
    n = _cells_across(np, grid, k)
    return {"peak_cells_half_thickness": round(n, 1), "peak_reads_low": round(1.0 / max(n, 1.0), 3)}


def _gap_state(tags, rec, pairs, Eb: Optional[float] = None):
    closed = {}
    for key, c in rec["closure"].items():
        if key[0] == "g" and c > -CLOSE_TOL:
            closed[tags[key[1]]] = closed.get(tags[key[1]], 0) + 1
    left = {}
    for key, c in rec["closure"].items():
        if key[0] == "g":
            g = tags[key[1]]
            left[g] = min(left.get(g, float("inf")), max(-c, 0.0))
    out = {g: {"closed_nodes": closed.get(g, 0), "of": tags.count(g), "gap_left_mm": round(left.get(g, 0.0), 5)}
           for g in dict.fromkeys(tags)}
    if Eb is not None:                                    # the force each gap's stop takes, in N
        for g in out:
            out[g]["reaction_N"] = round(sum(fk for key, (fk, _) in rec["forces"].items()
                                             if key[0] == "g" and tags[key[1]] == g) * Eb, 6)
    return out


def _run_loads(np, grid, prob, spec, case, pairs, tags, cx, cy, png_dir, cname, polys):
    """Force and travel loads at each scale, per material; the first gap's closing load from the linear solve."""
    away = _away_mask(np, grid, cx, cy, spec.exclude)
    rows = []
    for mat in spec.materials:
        E, b = mat["E"], spec.thickness
        def build(scale):
            f = np.zeros(grid.ndof)
            pre = {}
            for name in case["loads"]:
                L = spec.loads[name]
                nodes = grid.select(L["at"])
                if len(nodes) == 0:
                    raise SpecError(f"[[load]] {name}: its region holds no cell of the section")
                if "force" in L:
                    fu, fv = L["force"]
                    f[2 * nodes] += scale * fu / (E * b) / len(nodes)
                    f[2 * nodes + 1] += scale * fv / (E * b) / len(nodes)
                else:
                    du, dv = L["travel"]
                    for n in nodes:                     # a zero component leaves the patch free that way
                        if du:
                            pre[2 * int(n)] = scale * du
                        if dv:
                            pre[2 * int(n) + 1] = scale * dv
            return f, pre
        # the load at which the first gap closes: linear up to the first contact, so exact there
        f1, p1 = build(1.0)
        u1, _ = prob.solve(f1, p1, [], [], start_closed=False)          # no contact: the linear response
        first = None
        if pairs:
            best = None
            for i, (p, s, n, g) in enumerate(pairs):
                rate = u1[2 * p] * n[0] + u1[2 * p + 1] * n[1] - ((u1[2 * s] * n[0] + u1[2 * s + 1] * n[1]) if s is not None else 0.0)
                if rate > 1e-15:
                    k = g / rate
                    if best is None or k < best[0]:
                        best = (k, tags[i])
            if best is not None:
                first = {"gap": best[1], "at_scale": round(best[0], 6)}
        for scale in case["scale"]:
            f, pre = build(scale)
            ua, ra = prob.solve(f, pre, pairs, [], start_closed=False)
            ub, rb = prob.solve(f, pre, pairs, [], start_closed=True)
            settled = ra["settled"] and rb["settled"] and _agree(np, ua, ub)
            row = {"material": mat["name"], "scale": scale, "settled": settled, "iterations": [ra["iterations"], rb["iterations"]]}
            if not settled:
                row["why"] = (_unsettled(ra, rb) if not (ra["settled"] and rb["settled"])
                              else "the two starts end in different states")
                rows.append(row)
                continue
            strain, at = _peak(np, grid, ua, away)
            low = _low_reading(np, grid, ua, away)
            row.update({"loads": {n: _load_text(spec.loads[n], scale) for n in case["loads"]},
                        "gaps": _gap_state(tags, ra, pairs, E * spec.thickness), "peak_strain": round(strain, 6),
                        "peak_at": at, "peak_stress_MPa": round(strain * E, 3), **low})
            if mat["yield"]:
                row["of_yield"] = round(strain * E / mat["yield"], 4)
                row["of_yield_upper"] = round(strain * E / mat["yield"] / max(1.0 - low["peak_reads_low"], 0.5), 4)
            row["watch"] = {n: _watch(grid, w, ua) for n, w in spec.watches.items()}
            row["peaks"] = _named_peaks(np, grid, ua, spec, E)
            reaction = _reaction(np, grid, prob, ua, f, pre, E * spec.thickness)
            if reaction:
                row["travel_force_N"] = reaction
            if first:
                row["first_gap_closes"] = {"gap": first["gap"], "at_scale": first["at_scale"],
                                           "load": {n: _load_text(spec.loads[n], first["at_scale"]) for n in case["loads"]}}
            rows.append(row)
            if png_dir is not None:
                _figure(np, grid, ua, polys, mat, row, Path(png_dir) / f"{cname}_{mat['name']}_{scale:g}.png", spec, case)
    return rows


def _load_text(L, scale):
    if "force" in L:
        return {"force_N": [round(scale * L["force"][0], 6), round(scale * L["force"][1], 6)]}
    return {"travel_mm": [round(scale * L["travel"][0], 6), round(scale * L["travel"][1], 6)]}


def _reaction(np, grid, prob, u, f, pre, Eb):
    """The force (N) a prescribed travel needs: the residual at its dofs."""
    if not pre:
        return None
    r = grid.K @ u - f
    dofs = np.array(list(pre))
    fx = float(r[dofs[dofs % 2 == 0]].sum()) * Eb
    fy = float(r[dofs[dofs % 2 == 1]].sum()) * Eb
    return [round(fx, 6), round(fy, 6)]


def _run_pins(np, grid, prob, spec, case, pairs, tags, cx, cy, png_dir, cname, polys):
    """Each pin carried along its path in steps; at each step the state from the last one and from rest."""
    pins = [spec.pins[n] for n in case["pins"]]
    steps = max(p["steps"] for p in pins)
    away_base = (cx, cy)
    rows = []
    u_prev = np.zeros(grid.ndof)
    f0 = np.zeros(grid.ndof)
    for step in range(steps + 1):
        frac = step / steps
        placed = []
        for p in pins:
            c = p["centre"]
            if "rotate" in p:
                a, b = p["rotate"]["about"]
                th = math.radians(p["rotate"]["deg"] * frac)
                cu = a + (c[0] - a) * math.cos(th) - (c[1] - b) * math.sin(th)
                cv = b + (c[0] - a) * math.sin(th) + (c[1] - b) * math.cos(th)
            else:
                cu, cv = c[0] + p["translate"][0] * frac, c[1] + p["translate"][1] * frac
            cand = grid.boundary[np.hypot(grid.X[grid.boundary] - cu, grid.Y[grid.boundary] - cv) < p["r"] + 2.0]
            placed.append(((cu, cv), p["r"], cand))
        # both starts from the last step's shape: from rest, a pin carried along its path can sit inside the part
        ua, ra = prob.solve(f0, {}, pairs, placed, start_closed=False, u0=u_prev)
        ub, rb = prob.solve(f0, {}, pairs, placed, start_closed=True, u0=u_prev)
        settled = ra["settled"] and rb["settled"] and _agree(np, ua, ub)
        embedded = _pin_inside(np, grid, ua, placed)
        row = {"step": step, "fraction": round(frac, 4), "pins": {n: [round(pl[0][0], 4), round(pl[0][1], 4)] for n, pl in zip(case["pins"], placed)},
               "settled": settled and not embedded, "iterations": [ra["iterations"], rb["iterations"]]}
        if not row["settled"]:
            row["why"] = (_unsettled(ra, rb) if not (ra["settled"] and rb["settled"])
                          else "the two starts end in different states" if not settled
                          else f"pin {case['pins'][embedded - 1]} ends inside the part's material: a false state")
            rows.append(row)
            u_prev = ua
            continue
        pin_nodes = [k[2] for k in ra["forces"] if k[0] == "p"]
        ax_ = np.concatenate([away_base[0], grid.X[pin_nodes]]) if pin_nodes else away_base[0]
        ay_ = np.concatenate([away_base[1], grid.Y[pin_nodes]]) if pin_nodes else away_base[1]
        away = _away_mask(np, grid, ax_, ay_, spec.exclude)
        strain, at = _peak(np, grid, ua, away)
        low = _low_reading(np, grid, ua, away)
        row.update({"gaps": _gap_state(tags, ra, pairs), "peak_strain": round(strain, 6), "peak_at": at, **low,
                    "watch": {n: _watch(grid, w, ua) for n, w in spec.watches.items()},
                    "peaks": _named_peaks(np, grid, ua, spec)})
        per_mat = {}
        for mat in spec.materials:
            Eb = mat["E"] * spec.thickness
            fx = fy = tq = 0.0
            for key, (fk, dofs) in ra["forces"].items():
                if key[0] != "p":
                    continue
                k_pin, node = key[1], key[2]
                (cu, cv), r, _ = placed[k_pin]
                nx, ny = -dofs[0][1], -dofs[1][1]            # pin -> node
                fx += fk * nx
                fy += fk * ny
                p_ = pins[k_pin]
                if "rotate" in p_:
                    a, b = p_["rotate"]["about"]
                    px, py = grid.X[node] + ua[2 * node] - a, grid.Y[node] + ua[2 * node + 1] - b
                    tq += px * (fk * ny) - py * (fk * nx)
            m = {"pin_force_N": [round(fx * Eb, 6), round(fy * Eb, 6)], "peak_stress_MPa": round(strain * mat["E"], 3)}
            if any("rotate" in p for p in pins):
                m["torque_Nm"] = round(tq * Eb / 1000.0, 6)
            if mat["yield"]:
                m["of_yield"] = round(strain * mat["E"] / mat["yield"], 4)
                m["of_yield_upper"] = round(strain * mat["E"] / mat["yield"] / max(1.0 - low["peak_reads_low"], 0.5), 4)
            per_mat[mat["name"]] = m
        row["materials"] = per_mat
        rows.append(row)
        u_prev = ua
        if png_dir is not None and step == steps:
            _figure(np, grid, ua, polys, spec.materials[0], row, Path(png_dir) / f"{cname}_end.png", spec, case, placed)
    return rows


def _pin_inside(np, grid, u, placed):
    """1 + the index of the first pin whose centre has displaced material within its radius, else 0."""
    from scipy.spatial import cKDTree
    ue = u[grid.edof]
    tree = cKDTree(np.column_stack([grid.cu + ue[:, 0::2].mean(1), grid.cv + ue[:, 1::2].mean(1)]))
    for k, (c, r, _) in enumerate(placed):
        d, _ = tree.query(c)
        if d < r - 1.5 * grid.h:
            return k + 1
    return 0


def _figure(np, grid, u, polys, mat, row, path, spec, case, placed=()):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    path.parent.mkdir(parents=True, exist_ok=True)
    sm, _ = grid.stress_over_E(u)
    from matplotlib.collections import PolyCollection

    aspect = (grid.nv / max(grid.nu_, 1))
    fig, ax = plt.subplots(figsize=(9, min(max(9 * aspect + 1.6, 3.2), 9)), dpi=110)
    stress = sm * mat["E"]
    n = grid.enodes                                     # each cell drawn as its four displaced corners
    quads = np.stack([grid.X[n] + u[2 * n], grid.Y[n] + u[2 * n + 1]], axis=-1)
    sc = PolyCollection(quads, array=stress, cmap="turbo", linewidths=0, antialiaseds=False)
    sc.set_clim(0, max(float(np.percentile(stress, 99.9)), 1e-9))
    ax.add_collection(sc)
    for lp in polys:
        ax.plot(*np.vstack([lp, lp[:1]]).T, color="0.55", lw=0.6)
    ax.autoscale_view()
    for (c, r, _) in placed:
        ax.add_patch(plt.Circle(c, r, fill=True, fc="0.25", ec="k", lw=0.8, alpha=0.8))
    ax.set_aspect("equal")
    ax.set_title(f"{case['text'] or 'case'}: deformed shape at true scale, von Mises stress (MPa), {mat['name']}\n"
                 f"grey: undeformed outline; linear plane stress, {spec.grid:g} mm cells", fontsize=9)
    fig.colorbar(sc, ax=ax, shrink=0.8)
    fig.tight_layout()
    with whole.writing(path) as part:
        fig.savefig(part)
    plt.close(fig)
    row.setdefault("figures", []).append(str(path))


# --- the printed report --------------------------------------------------------------------------------------

def render(res: Dict[str, Any]) -> List[str]:
    lines = [f"{res['source']}: section {res['plane']} at {res['offset']:g}, {res['cells']} cells of {res['grid_mm']:g} mm, "
             f"area {res['area_mm2']:g} mm^2" + (f" (exact {res['section_area_mm2']:g})" if res["section_area_mm2"] else "")
             + (f"; {res['islands_dropped_cells']} cells in islands dropped" if res["islands_dropped_cells"] else "")]
    for cname, c in res["cases"].items():
        lines.append(f"case {cname}" + (f": {c['text']}" if c["text"] else "")
                     + (" | gap pairs " + ", ".join(f"{g} {n}" for g, n in c["gap_pairs"].items()) if c["gap_pairs"] else ""))
        for r in c["results"]:
            head = (f"  {r['material']} x{r['scale']:g}" if "material" in r else f"  step {r['step']} ({r['fraction']:g} of the path)")
            if not r["settled"]:
                lines.append(f"{head}: NOT SETTLED ({r['why']}; iterations {r['iterations'][0]}, {r['iterations'][1]})")
                continue
            parts = []
            if "first_gap_closes" in r:
                fg = r["first_gap_closes"]
                parts.append(f"first gap to close: {fg['gap']} at x{fg['at_scale']:g}")
            gaps = r.get("gaps", {})
            if gaps:
                parts.append("gaps " + ", ".join(f"{g} {'CLOSED' if s['closed_nodes'] else 'open'}"
                                                 + ((f" (takes {s['reaction_N']:g} N)" if "reaction_N" in s else "")
                                                    if s["closed_nodes"] else f" ({s['gap_left_mm']:g} mm left)")
                                                 for g, s in gaps.items()))
            parts.append(f"peak strain {100 * r['peak_strain']:.3g} % at {list(r['peak_at'])}"
                         + (f" (reads low by about {100 * r['peak_reads_low']:.2g} %: {r['peak_cells_half_thickness']:g} "
                            f"cells over the half-thickness)" if "peak_reads_low" in r else ""))
            if "material" in r:
                parts.append(f"{r['peak_stress_MPa']:g} MPa" + (f" ({r['of_yield']:g} of yield, up to {r['of_yield_upper']:g})"
                                                               if "of_yield" in r else ""))
                if "travel_force_N" in r:
                    parts.append(f"travel needs {r['travel_force_N']} N")
            else:
                for mn, m in r["materials"].items():
                    parts.append(f"{mn}: pin force {m['pin_force_N']} N" + (f", torque {m['torque_Nm']:g} N.m" if "torque_Nm" in m else "")
                                 + f", {m['peak_stress_MPa']:g} MPa" + (f" ({m['of_yield']:g} of yield, up to {m['of_yield_upper']:g})"
                                                                         if "of_yield" in m else ""))
            for pn, pk in (r.get("peaks") or {}).items():
                parts.append(f"{pn} peak {100 * pk['strain']:.3g} % at {list(pk['at'])}"
                             + (f" ({pk['stress_MPa']:g} MPa)" if "stress_MPa" in pk else ""))
            for wn, w in (r.get("watch") or {}).items():
                if w is None:
                    continue
                parts.append(f"{wn} {w['linear_mm']:+g} mm (linear"
                             + (f"; a linear model is off by about {w['model_error_mm']:g} mm here" if w.get("model_error_mm") else "")
                             + ")"
                             + (f" ({w['verdict']}; needs {w['clear_mm']:g})" if "verdict" in w else ""))
            lines.append(f"{head}: " + "; ".join(parts))
    figs = [f for c in res["cases"].values() for r in c["results"] for f in r.get("figures", [])]
    if figs:
        lines.append(f"figures: {len(figs)} in {Path(figs[0]).parent}")
    lines.append(f"limits: {res['limits']}")
    return lines
