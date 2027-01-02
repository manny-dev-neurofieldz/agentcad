"""Subprocess worker for the VoxelCAD engine.

Usage: python -m maceff_agentcad.engines.voxelcad_worker JOB_JSON

The engine writes a job file, runs this module with a timeout
(``maceff_agentcad.engines.subprocess_worker``), and reads the result file the job
names. Everything that allocates a voxel grid happens here, so an oversize
grid or an out-of-memory kill is reported as an error in the parent and
never takes the CLI down.

The job is a dict with:
    mode:         "render" | "export"
    source_path:  file to execute
    defines:      {name: str} overrides
    result_path:  where to write the result JSON
    resolution:   {voxel_size: float|None, grid: int, warn_voxels: int}
    surface:      {method, lowpass_cutoff, lowpass_order, mc_stride, only_largest_component, exact}
                  the surface pipeline for renders and export alike
                  voxel_size None means "size the grid from the model's extent
                  so its longest side spans `grid` voxels"
    render:       {output_dir, stem, image_size, views: [{name, eye, up,
                  orthographic, distance}], color, background}
    export:       {output_path, fmt}

The result is a dict with errors, warnings, images {view: path},
output_path, facet_count and metadata (measured facts about the model).

Resolution. VoxelCAD primitives take their voxel size from
``voxelcad.environment.voxel_size`` at construction, and a model's grid
limits are known before any volume is rendered. So the grid target is
applied in two passes: the source is executed once at a coarse probe size
to read the extent, the voxel size is derived from it, and the source is
executed again at that size. A boolean's rendered grid can differ from its
pre-render grid, so one corrective rebuild follows when the rendered grid
overshoots the target by more than a quarter. An explicit voxel size skips
all of that.

The source is therefore executed two or three times per build, and each execution calls the
program's ``maceff_agentcad.annotate`` declarations again. ``_execute`` clears the registry before it
runs the source, so what is left when the build is done is the final pass's declarations alone;
they are reported as ``metadata["qc_annotations"]``. The mesh's resolution, the voxel edge times
the marching-cubes stride of the pipeline that ran, is reported as ``metadata["resolution_mm"]``
for QC to leave unmeasured the walls the mesh is too coarse to show.

What the program and VoxelCAD warn about (``warnings.warn``) is kept from the last pass alone, for the
same reason, and because the probe's voxels are coarse on purpose. It goes into the result's
``warnings`` as text and into ``metadata["build_warnings"]`` as records; a record whose ``about`` is
"mesh" says that the mesh is not all of the part (a wall that vanished, a gap that closed).
"""

import inspect
import json
import math
import os
import struct
import sys
import time
import traceback
import warnings
from typing import Any, Dict, List, Optional

_PROBE_VOXEL = 1.0          # coarse first pass: only the grid limits are read
_PROBE_MIN_CELLS = 4        # below this many cells the probe is re-run finer


def _last_line(exc: BaseException) -> str:
    return traceback.format_exception_only(type(exc), exc)[-1].strip()


# --- source execution and harvest ---------------------------------------------

def _execute(source_path: str) -> Dict[str, Any]:
    """Run a program's module code. A build executes the source more than once (a probe pass, the
    sized pass, sometimes a corrective rebuild) and each pass declares the program's features again,
    so the annotation registry is cleared here, at the start of every pass: a feature is declared
    once, by the pass that built the model."""
    from maceff_agentcad import annotate, carried
    from maceff_agentcad.textfile import read_utf8
    annotate.reset()
    modules = str(carried.folder_of(source_path))              # a session's copy has its modules in a folder of its own
    if os.path.isdir(modules) and modules not in sys.path:
        sys.path.insert(0, modules)
    code = read_utf8(source_path)
    namespace: Dict[str, Any] = {"__file__": source_path, "__name__": "__maceff_agentcad_source__"}
    exec(compile(code, source_path, "exec"), namespace)
    return namespace


def _harvest(namespace: Dict[str, Any], defines: Dict[str, str], warnings: List[str], *, report: bool):
    """The model a source produced: build(**params) first, else the module-level ``model``.

    ``report`` controls whether the ignored-overrides warning is emitted, so a
    two-pass execution warns once.
    """
    from maceff_agentcad.params import coerce_defines

    build = namespace.get("build")
    if callable(build):
        params = coerce_defines(defines, build)
        model = build(**params)
        return _a_model(model, "build() returned")
    if defines and report:
        warnings.append(f"Overrides {sorted(defines)} ignored: source defines no build(**params)")
    model = namespace.get("model")
    if model is None:
        raise ValueError(
            "Script must define build(**params) returning the model, or assign it to a "
            "variable named 'model'. Example: model = Sphere(r=5) & Cube(size=8, center=True)"
        )
    return _a_model(model, "'model' is")


def _a_model(model, said: str):
    if not hasattr(model, "grid"):                # what every VoxelCAD model has, and all this worker needs to begin
        raise TypeError(f"{said} {'None' if model is None else type(model).__name__}, not a VoxelCAD model")
    return model


def _extent(model) -> List[float]:
    g = model.grid
    return [float(g.xlim[1] - g.xlim[0]), float(g.ylim[1] - g.ylim[0]), float(g.zlim[1] - g.zlim[0])]


def _build_at_resolution(job: Dict[str, Any], out: Dict[str, Any], caught: Optional[List[Any]] = None):
    """Execute the source at the resolved voxel size; returns (model, resolved_voxel_size).
    ``caught`` collects the warnings raised; each pass drops those of the pass before it."""
    import voxelcad.environment as ENV

    caught = [] if caught is None else caught
    before = len(caught)

    def build(voxel_size: float, *, report: bool):
        del caught[before:]
        ENV.voxel_size = voxel_size
        return _harvest(_execute(source), defines, out["warnings"], report=report)

    spec = job.get("resolution") or {}
    explicit = spec.get("voxel_size")
    grid_target = int(spec.get("grid") or 256)
    defines = job.get("defines") or {}
    source = job["source_path"]

    if explicit:
        model = build(float(explicit), report=True)
        model.render_volume()
        return model, float(explicit)

    # Pass 1: a coarse probe to read the model's extent. Refine once if the
    # model is small enough that the probe grid degenerates, or if a shape of it
    # is smaller than the probe voxel handed to it, which newer VoxelCADs refuse.
    probe = _PROBE_VOXEL
    for last in (False, False, True):
        try:
            probe_model = build(probe, report=True)
        except ValueError as e:
            if last or "voxel_size" not in str(e):
                raise
            probe /= 100.0
            continue
        # Primitives pad their grid by one voxel per side; at the probe size
        # that padding is a large fraction of a small part, so remove it
        # before deriving the cell size from the geometry's own extent.
        longest = max(_extent(probe_model)) - 2.0 * probe
        if longest / probe >= _PROBE_MIN_CELLS:
            break
        probe /= 100.0
    if longest <= 0:
        raise ValueError("model has zero extent; cannot size a grid from it")
    voxel = longest / grid_target
    # Pass 2: the real build at the derived size.
    model = build(voxel, report=False)
    model.render_volume()
    # A boolean's grid before rendering reports one operand's extent while the
    # rendered volume lands on the operands' union grid, so only the rendered
    # grid is trustworthy. When it overshoots the target by more than a
    # quarter, rebuild once at the size the rendered extent implies; the
    # overshoot costs one extra volume at most twice the intended size.
    longest_cells = max(int(v) for v in model.grid.res_vector)
    if longest_cells > 1.25 * grid_target:
        actual = max(_extent(model)) - 2.0 * voxel
        voxel = actual / grid_target
        model = build(voxel, report=False)
        model.render_volume()
        again = max(int(v) for v in model.grid.res_vector)
        if again > 1.25 * grid_target:
            out["warnings"].append(f"the program's own voxel_size sets the grid: {again} voxels along the longest "
                                   f"side, not the grid = {grid_target} asked for")
        else:
            out["warnings"].append("grid sized twice: the boolean's rendered extent differed from its probe extent")
    return model, voxel


# --- measurement --------------------------------------------------------------

def _measure(model, voxel: float, spec: Dict[str, Any]) -> Dict[str, Any]:
    """Measured facts about a rendered model. Every item is best effort with an
    error sibling, so one failed measurement never hides the others."""
    import numpy as np

    md: Dict[str, Any] = {}
    grid = getattr(model, "grid", None)
    if grid is None:
        md["grid_error"] = "model has no grid"
        return md
    try:
        res = [int(v) for v in grid.res_vector]
        vsv = [float(v) for v in grid.voxel_size_vector]
        md["grid_resolution"] = res
        md["voxel_size"] = vsv
        md["grid_target"] = int(spec.get("grid") or 256)
        md["bbox_min"] = [float(grid.xlim[0]), float(grid.ylim[0]), float(grid.zlim[0])]
        md["bbox_size"] = _extent(model)
        md["bbox"] = [list(map(float, grid.xlim)), list(map(float, grid.ylim)), list(map(float, grid.zlim))]
    except (AttributeError, TypeError, ValueError) as e:
        md["grid_error"] = _last_line(e)
        return md

    try:
        total = int(np.prod(res))
        bits = np.unpackbits(model.voxel_data)[:total]
        occupied = int(bits.sum())
        md["occupied_voxels"] = occupied
        md["volume"] = occupied * float(np.prod(vsv))
    except (AttributeError, TypeError, ValueError) as e:
        md["volume_error"] = _last_line(e)
        return md

    # Packed bits are stored Fortran-ordered so Z-slices are contiguous.
    vol = bits.reshape(tuple(res), order="F")
    if occupied:
        # The box of the part: the grid has room around it, and may hold all that a cutter reaches.
        box = []
        for axis, (low, extent) in enumerate(zip(md["bbox_min"], md["bbox_size"])):
            filled = np.flatnonzero(vol.any(axis=tuple(a for a in range(3) if a != axis)))
            edge = extent / res[axis]
            box.append([round(low + n * edge, 9) for n in (int(filled[0]), int(filled[-1]) + 1)])
        md["bbox"] = box
        md["bbox_min"] = [low for low, _ in box]
        md["bbox_size"] = [round(high - low, 9) for low, high in box]

    try:
        from scipy import ndimage
        md["voxel_pieces"] = int(ndimage.label(vol)[1])
    except ImportError as e:
        md["voxel_pieces_error"] = f"scipy unavailable for connectivity: {e}"
    except (TypeError, ValueError) as e:
        md["voxel_pieces_error"] = _last_line(e)
    return md


# --- render -------------------------------------------------------------------

def _render(model, job: Dict[str, Any], out: Dict[str, Any]) -> None:
    import pyvista as pv
    pv.OFF_SCREEN = True

    spec = job["render"]
    output_dir = spec["output_dir"]
    os.makedirs(output_dir, exist_ok=True)
    size = int(spec.get("image_size", 1024))

    t0 = time.time()
    mesh = model.render_surface_mesh(**_surface_kwargs(job, model))
    out["metadata"]["surface"] = _surface_record(job, model, triangles=int(mesh.n_cells), seconds=round(time.time() - t0, 3))
    from maceff_agentcad.meshmeasure import mesh_counts
    try:                # the bodies of the mesh: what the file holds and a printer builds, not the voxels' pieces
        out["metadata"]["counts"] = mesh_counts(mesh.points.astype(float), mesh.faces.reshape(-1, 4)[:, 1:])
    except (ImportError, TypeError, ValueError, MemoryError) as e:
        out["metadata"]["counts_error"] = _last_line(e)
    if not mesh.n_cells:
        out["errors"].append("the mesh is empty: nothing of the part is left to draw")
        return
    xmin, xmax, ymin, ymax, zmin, zmax = mesh.bounds
    center = ((xmin + xmax) / 2, (ymin + ymax) / 2, (zmin + zmax) / 2)
    radius = max(0.5 * math.sqrt((xmax - xmin) ** 2 + (ymax - ymin) ** 2 + (zmax - zmin) ** 2), 1e-9)

    for view in spec["views"]:
        name = view["name"]
        path = os.path.join(output_dir, f"{spec['stem']}_{name}.png")
        plotter = pv.Plotter(off_screen=True, window_size=[size, size])
        plotter.set_background(spec.get("background", "white"))
        plotter.add_mesh(mesh, color=spec.get("color", "steelblue"), smooth_shading=True)
        d = view.get("distance") or 0.0
        d = d if d > 0 else radius * 2.5
        eye = view["eye"]
        position = (center[0] + eye[0] * d, center[1] + eye[1] * d, center[2] + eye[2] * d)
        plotter.camera_position = [position, center, tuple(view["up"])]
        if view.get("orthographic"):
            plotter.enable_parallel_projection()
        plotter.reset_camera()
        plotter.screenshot(path)
        plotter.close()
        if os.path.exists(path) and os.path.getsize(path) > 0:
            out["images"][name] = path
        else:
            out["errors"].append(f"{name}: screenshot produced no file")


# --- the surface pipeline -------------------------------------------------------

def _has_exact(model) -> bool:
    """Whether the installed VoxelCAD can move a mesh onto the part's shapes: asked of it, not of its version."""
    return "exact" in inspect.signature(model.render_surface_mesh).parameters


def _surface_kwargs(job: Dict[str, Any], model) -> Dict[str, Any]:
    """Keyword arguments for render_surface_mesh() and export() from the job's surface settings,
    so the picture and the file come from the same pipeline. ``exact`` is passed on only when it is asked
    for; a VoxelCAD without it makes the usual mesh, with a warning."""
    spec = job.get("surface") or {}
    kw: Dict[str, Any] = {}
    if spec.get("method"):
        kw["method"] = spec["method"]
    for key in ("lowpass_cutoff", "lowpass_order", "mc_stride", "only_largest_component"):
        if key in spec:
            kw[key] = spec[key]
    if spec.get("exact"):
        if _has_exact(model):
            kw["exact"] = True
        else:
            warnings.warn("exact (--exact) is ignored: the installed VoxelCAD has no exact faces, so this is the "
                          "usual mesh, with edges a little round")
    return kw


def _surface_record(job: Dict[str, Any], model, **extra) -> Dict[str, Any]:
    """Which pipeline actually ran. VoxelCAD's export() takes the fused streaming path (packed bits
    to STL, no intermediate volumes) when the Cython kernel exists, the method is auto or
    fast_smooth, the isovalue is zero, and only_largest_component and exact are off; otherwise it builds the
    surface mesh (fast_smooth or cdt) and saves it. The decision is reproduced here so the record
    says what happened rather than what was asked for."""
    spec = job.get("surface") or {}
    method = spec.get("method", "auto")
    try:
        from voxelcad._kernels import fused_stl_export
        fused = fused_stl_export is not None
    except Exception:  # noqa: BLE001 - an absent kernel is a fact about the pipeline, recorded below
        fused = False
    if method == "auto":
        method = "fast_smooth" if fused else "cdt"
    exact = bool(spec.get("exact")) and _has_exact(model)
    streaming = fused and method == "fast_smooth" and not spec.get("only_largest_component", False) and not exact
    rec = {"method": method, "streaming": streaming, "kernels": fused,
           "lowpass_cutoff": spec.get("lowpass_cutoff", 0.25), "lowpass_order": spec.get("lowpass_order", 4),
           "mc_stride": spec.get("mc_stride", 2), "only_largest_component": bool(spec.get("only_largest_component", False)),
           "exact": exact}
    rec.update(extra)
    return rec


# --- export -------------------------------------------------------------------

def _stl_facets(path: str) -> int:
    with open(path, "rb") as f:
        head = f.read(84)
    size = os.path.getsize(path)
    if len(head) == 84 and not head.startswith(b"solid"):
        return struct.unpack_from("<I", head, 80)[0]
    if size > 84 and head.startswith(b"solid") and (size - 84) % 50 == 0:
        return (size - 84) // 50
    with open(path, "rb") as f:
        return sum(1 for line in f if b"facet normal" in line)


def _export(model, job: Dict[str, Any], out: Dict[str, Any]) -> None:
    spec = job["export"]
    path = spec["output_path"]
    fmt = spec["fmt"]
    if fmt != "stl":
        raise ValueError(f"unsupported format {fmt!r}")
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    t0 = time.time()
    model.export(path, **_surface_kwargs(job, model))
    if os.path.exists(path) and os.path.getsize(path) > 0:
        out["facet_count"] = _stl_facets(path)
        out["metadata"]["surface"] = _surface_record(job, model, triangles=out["facet_count"], seconds=round(time.time() - t0, 3))
        from maceff_agentcad.meshmeasure import measure_stl
        stl = measure_stl(path)
        if "counts" in stl:
            out["metadata"]["counts"] = stl["counts"]
        else:
            out["metadata"]["counts_error"] = stl.get("counts_error") or stl.get("mesh_error") or "the STL was not counted"
        # a VoxelCAD that has the warning compares every mesh it exports with the voxels
        out["metadata"]["mesh_checked"] = hasattr(sys.modules.get("voxelcad"), "ThinWallWarning")
        if out["facet_count"]:
            out["output_path"] = path
        else:
            out["errors"].append("the mesh is empty: nothing of the part is left to export")
    else:
        out["errors"].append("VoxelCAD produced no STL file")


def _resolution(model, job: Dict[str, Any], out: Dict[str, Any]) -> None:
    """The finest feature the mesh can show: the largest voxel edge times the marching-cubes stride of
    the pipeline that ran (the surface record the render or export made; the job's own settings when
    it made none). A sheet or gap narrower than about this does not survive the contouring, and a width
    or a position read off the mesh is good to about this much.

    Also where the mesh is. The worker refuses a VoxelCAD that does not declare ``EXPORT_FRAME = "world"``
    (``_require_world_frame``), so every mesh it reports is where the program built the part and the
    offset is zero. The key is still written: a record that says [0, 0, 0] has measured the frame, where
    an absent key reads as an engine that never said."""
    md = out["metadata"]
    try:
        edge = max(float(v) for v in model.grid.voxel_size_vector)
    except (AttributeError, TypeError, ValueError) as e:
        md["resolution_mm_error"] = _last_line(e)
        return
    surface = md.get("surface") or _surface_record(job, model)
    # six significant digits: the grid stores float32 edges (0.1 is 0.10000000149...), and a resolution
    # of exactly half a limit should read as that, not as a hair over it
    md["resolution_mm"] = float(f"{edge * max(1, int(surface.get('mc_stride') or 1)):.6g}")
    if "bbox_min" in md:
        md["mesh_offset"] = [0.0, 0.0, 0.0]


def _require_world_frame() -> None:
    """Refuse a VoxelCAD that does not declare ``EXPORT_FRAME = "world"``. Older releases write the mesh
    from the corner of the grid, so where the part sits in the file could not be trusted; this is raised
    before anything is built, and the worker reports it as the run's error."""
    import voxelcad
    frame = getattr(voxelcad, "EXPORT_FRAME", None)
    if frame == "world":
        return
    found = "no EXPORT_FRAME declared" if frame is None else f"EXPORT_FRAME = {frame!r}"
    raise RuntimeError(
        f"this VoxelCAD has {found}; maceff_agentcad needs EXPORT_FRAME = 'world'. Without it the mesh's "
        "position could not be trusted (older releases write the mesh from the corner of the grid). Update: "
        "install VoxelCAD from https://github.com/cversek/voxelcad and rebuild its kernels with "
        "`python setup.py build_ext --inplace`")


# --- entry --------------------------------------------------------------------

#: Warnings for whoever writes a library, not for whoever builds a part with it.
_FOR_DEVELOPERS = (DeprecationWarning, PendingDeprecationWarning, FutureWarning, ImportWarning, ResourceWarning)


#: Where agentcad's user sets what VoxelCAD's texts ask to change.
_MESH_HINT = "Set it in [engine.voxelcad] of maceff-agentcad.toml: mc_stride, and voxel_size or a larger grid."
_SIZE_HINT = ("Set the voxels in one place, voxel_size or grid in [engine.voxelcad] of maceff-agentcad.toml, and give "
              "the program's shapes none: they all take it from there.")


def _warning_records(caught: List[Any], source_path: str) -> List[Dict[str, Any]]:
    """The warnings of a build as records, each once: category, message, the line of the program it points
    at (None elsewhere), what it is ``about`` ("mesh" when VoxelCAD found that the mesh is not all of the
    part, else "build"), and a ``hint``: where in the project the advice is followed."""
    lib = sys.modules.get("voxelcad")               # absent when its import is what failed
    on_mesh = tuple(c for c in (getattr(lib, name, None) for name in ("ThinWallWarning", "ClosedGapWarning")) if c)
    records: List[Dict[str, Any]] = []
    for w in caught:
        if issubclass(w.category, _FOR_DEVELOPERS) or "Deprecat" in w.category.__name__:
            continue
        text, about = str(w.message), "mesh" if issubclass(w.category, on_mesh) else "build"
        rec = {"category": w.category.__name__, "message": text,
               "line": int(w.lineno) if w.filename == source_path else None, "about": about,
               "hint": _MESH_HINT if about == "mesh" else _SIZE_HINT if "voxel_size=" in text else ""}
        if rec not in records:
            records.append(rec)
    return records


def run(job: Dict[str, Any], out: Dict[str, Any]) -> None:
    """Build the part and render or export it, and report what was warned about on the way, also when it fails."""
    from maceff_agentcad.engine import warning_text
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")            # a warning of an earlier pass must not silence the last one's
        try:
            _run(job, out, caught)
        finally:
            records = _warning_records(caught, job["source_path"])
            if records:
                out["warnings"] += [warning_text(r) for r in records]
                out["metadata"]["build_warnings"] = records


def _run(job: Dict[str, Any], out: Dict[str, Any], caught: List[Any]) -> None:
    mode = job["mode"]
    t0 = time.monotonic()
    _require_world_frame()
    model, voxel = _build_at_resolution(job, out, caught)

    spec = job.get("resolution") or {}
    try:
        cells = int(math.prod(int(v) for v in model.grid.res_vector))
    except (AttributeError, TypeError, ValueError):
        cells = 0
    warn_at = int(spec.get("warn_voxels") or 0)
    if warn_at and cells > warn_at:
        out["warnings"].append(
            f"grid of {cells:,} voxels exceeds warn_voxels={warn_at:,} at voxel_size {voxel:.4g}; "
            "raise voxel_size or lower grid to build faster"
        )

    out["metadata"] = _measure(model, voxel, spec)
    from maceff_agentcad import annotate
    notes = annotate.records()
    if notes:
        out["metadata"]["qc_annotations"] = notes
    out["metadata"]["runtime_s"] = round(time.monotonic() - t0, 3)
    if mode == "render":
        _render(model, job, out)
    elif mode == "export":
        _export(model, job, out)
    else:
        raise ValueError(f"unknown mode {mode!r}")
    _resolution(model, job, out)


def main(argv: Optional[List[str]] = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: voxelcad_worker JOB_JSON", file=sys.stderr)
        return 2
    with open(argv[0], encoding="utf-8") as f:
        job = json.load(f)
    out: Dict[str, Any] = {"errors": [], "warnings": [], "images": {}, "output_path": None,
                           "facet_count": 0, "metadata": {}}
    try:
        run(job, out)
    except Exception as e:  # the worker's whole job is to turn any failure into a result record
        hint = f" {_SIZE_HINT}" if isinstance(e, MemoryError) and "voxel_size" in str(e) else ""
        from maceff_agentcad.engines.subprocess_worker import place_in_source
        out["errors"].append(_last_line(e) + place_in_source(e, job.get("source_path")) + hint)
        out["traceback"] = traceback.format_exc()
    with open(job["result_path"], "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1, default=str)
    return 0


if __name__ == "__main__":
    from maceff_agentcad.lifeline import end_with_parent
    end_with_parent()
    sys.exit(main())
