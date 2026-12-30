"""``maceff_agentcad stage``: a finalized project's parts, or the items of a print job's ``job.toml``, posed and
placed on the bed, written by an output target."""

import os
import struct
import sys
from pathlib import Path


def bed_transform(points, pose, bed_centre):
    """The model-to-bed transform: the print pose, then the part centred on the bed in x and y with
    its lowest point at z = 0. Returns (row-major 4x4, posed extent)."""
    import numpy as np
    from maceff_agentcad import qc as qcmod
    R = qcmod.pose_rotation(pose)
    P = np.asarray(points, dtype=float) @ R.T
    lo, hi = P.min(axis=0), P.max(axis=0)
    T = np.eye(4)
    T[:3, :3] = R
    T[:3, 3] = [bed_centre[0] - (lo[0] + hi[0]) / 2.0, bed_centre[1] - (lo[1] + hi[1]) / 2.0, -lo[2]]
    return T.tolist(), (hi - lo)


def _support_need(stl, pose, part_qs, printer):
    """What one part asks of the plate's support threshold (stagecheck.support_needs), or None when the
    printer has no overhang limit or the mesh cannot be read: unsure is no warning."""
    from maceff_agentcad import qc as qcmod
    from maceff_agentcad import stagecheck
    default = qcmod.limits(printer, qcmod.QCSettings()).get("max_overhang_deg")
    limit = qcmod.limits(printer, part_qs).get("max_overhang_deg")
    mesh = qcmod.load_mesh(stl)
    if part_qs.severity.get("max_overhang") == "off" or mesh is None:
        return None
    if default is None or limit is None:
        return None
    return stagecheck.support_needs(qcmod.posed(mesh, pose), limit[0], default[0])


def _air_starts(stl, pose, part_qs, ann, first_layer):
    """Where pieces of a part start in the air in the pose it is placed in (qc.measure_air_starts), the lowest first:
    (height above the bed, whether the part itself lies under it). A start that QC doesn't report, for the rule is off
    or the program accepts it, is left out; none when the mesh cannot be read."""
    from maceff_agentcad import qc as qcmod
    from maceff_agentcad import rays
    mesh = qcmod.load_mesh(stl)
    if mesh is None or part_qs.severity.get("starts_in_air") == "off":
        return []
    part, tol = qcmod.posed(mesh, pose), 0.05
    bed, found = float(part.lo[2]), []
    for start in qcmod.measure_air_starts(part, first_layer):
        reported, _ = qcmod.check_air_starts([start], part_qs, ann, pose, tol, False, bed)
        if not qcmod._apply_suppressions(reported, ann, tol)[0]:
            continue
        x, y, z = (float(v) for v in start["at"])
        down = rays.ray_intervals(rays.MeshTarget(part), (x, y, z - 0.01), (0, 0, -1), z - 0.01 - bed)
        found.append((z - bed, down["material"] > 0.01))
    return sorted(found)


def _say_print(made, air):
    """What a person asks first of a sliced file: how long it prints and what filament it takes. And what no one would
    want to find on the bed: a piece that starts in the air (``air``: a part's name and its _air_starts) where the
    settings lay no support."""
    from maceff_agentcad.gcode import sliced
    try:
        settings, stated = sliced.settings_and_statistics(made)
    except (OSError, ValueError):                   # the check after this says what is wrong with the file
        return
    said = sliced.print_words(stated)
    if said:
        print(f"  the slicer reckons {said}")
    on = {key: settings.get(f"support_material{key}", "").strip() for key in ("", "_auto", "_buildplate_only")}
    over_part = False
    if on[""] == "0":
        why, fix = "supports are off", "supports = true in [print], "
    elif on["_auto"] == "0":
        why, fix = "supports are only where they are painted", "support_material_auto = 1, "
    elif on["_buildplate_only"] == "1":
        why, fix, over_part = "supports stand on the build plate only", "support_material_buildplate_only = 0, ", True
    else:
        return
    for name, starts in air:
        heights = [z for z, above in starts if above or not over_part]
        if not heights:
            continue
        more = f" and {len(heights) - 1} more" if len(heights) > 1 else ""
        print(f"  warning: {why}, and {name} has {len(heights)} piece{'s' * (len(heights) > 1)} starting in the air"
              f"{' over the part itself' if over_part else ''}: z {heights[0]:.2f} above the bed{more}. Fix: {fix}another "
              f"pose, or a slope under it")


def _filament_preset(base_config, target):
    """Warnings and notes from comparing the base's filament section with the preset it names (prusaslicer only).
    With no vendor bundle to read (no slicer installed and no profiles folder named), it stays quiet: staging never
    needed a slicer. Keys a preset leaves to the slicer's default are judged against the defaults shipped with the
    package, or, when another slicer version is installed, against that slicer's own (one cube slice per version,
    cached)."""
    import os
    from maceff_agentcad import stagecheck
    from maceff_agentcad.targets import TargetError
    from maceff_agentcad.targets import prusaslicer_config as pconfig
    from maceff_agentcad.targets import prusaslicer_presets as presets
    from maceff_agentcad.targets.prusaslicer import base_config_path, slicer_program
    if target.name != "prusaslicer":
        return [], []
    program = slicer_program()
    if not program and not os.environ.get(presets.PROFILES_ENV):
        return [], []
    try:
        bundle = presets.Bundle.load(presets.find_bundle(None))
    except TargetError:
        return [], [f"the base's filament settings were not compared with its named preset: no vendor bundle was "
                    f"found (put prusa-slicer on PATH, or set {presets.PROFILES_ENV} to its profiles folder)"]
    notes = []
    shipped = presets.shipped_filament_defaults()
    defaults, source = shipped["defaults"], f"the PrusaSlicer {shipped['version']} default shipped with maceff-agentcad"
    installed = presets.slicer_version(program) if program else ""
    if program and presets.version_number(installed) != presets.version_number(shipped["version"]):
        try:                                                    # another slicer version: sliced once, then cached
            defaults = presets.cached_slicer_defaults(program, installed)
            source = f"the PrusaSlicer {installed} default"
        except TargetError as e:
            notes.append(f"the installed slicer's defaults could not be read ({e}); filament keys a preset leaves to "
                         f"the default are judged against the PrusaSlicer {shipped['version']} defaults shipped "
                         f"with maceff-agentcad")
    percent = frozenset(presets.shipped_percent_keys()["keys"])
    warnings, more = stagecheck.filament_preset_drift(pconfig.load(base_config_path({"base_config": base_config})), bundle, percent, defaults=defaults,
                                                      default_source=source)
    return warnings, notes + more


def _advisories(job, written, target, intent, parts, needs, grid_parts, qc_printer, base_config=None):
    """The warning lines for the plate just written (stagecheck); notes are printed as they arise."""
    from maceff_agentcad import qc as qcmod
    from maceff_agentcad import stagecheck
    read_back = []
    overrides = stagecheck.object_overrides(job, written, notes=read_back)
    for n in read_back:
        print(f"  note: {n}", file=sys.stderr)
    warnings = stagecheck.override_warnings(overrides, target.name)
    drift, drift_notes = _filament_preset(base_config, target)
    for n in drift_notes:
        print(f"  note: {n}")
    warnings += drift
    exempt = {name for name, keys in overrides.items() if "support_material_threshold" in keys}
    if intent.get("supports") is False:
        return warnings                             # no supports asked for: QC's overhang check is the judge
    if len(parts) > 1:
        for engine, names in grid_parts.items():
            print(f"  note: {stagecheck.grid_note(names, engine)}")
        if qcmod.limits(qc_printer, qcmod.QCSettings()).get("max_overhang_deg") is None:
            print(f"  note: {stagecheck.skipped_note(qc_printer.label)}")
    return warnings + stagecheck.support_conflicts(needs, exempt)


def _own_settings(finalized, cfg, target_name):
    """One note per part of an assembly whose own [print] or slice tables state what the plate does not carry: a
    plate has one set of settings, the assembly's."""
    from maceff_agentcad import targets
    said = ("notes", "print_orientation", "target")     # no setting of the slicer
    plate, plate_native = cfg.print_intent, targets.native_tables(cfg, target_name)
    notes = []
    for name, _, part_cfg in finalized:
        if part_cfg is cfg:
            continue
        own = [f"[print] {k} = {v!r}" for k, v in part_cfg.print_intent.items() if k not in said and plate.get(k) != v]
        own += [f"[slice] {k}" for k, v in targets.native_tables(part_cfg, target_name).items() if plate_native.get(k) != v]
        if own:
            notes.append(f"{name} states settings of its own that this plate does not carry ({', '.join(own)}): the "
                         f"plate takes {cfg.name or 'the assembly'}'s; state them there, or stage {name} alone")
    return notes


def _refuse(message):
    print(f"Error: {message}", file=sys.stderr)
    return 2


def _size(printer):
    return " x ".join(f"{v:g}" for v in printer.build_volume) + " mm"


def _differs(printer, other):
    """Which of the build volume's dimensions differ between two printers, as the note prints them."""
    names = [n for n, a, b in zip(("width", "depth", "height"), printer.build_volume, other.build_volume)
             if f"{a:g}" != f"{b:g}"]
    said = ", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else "".join(names)
    return f"whose {said} {'differ' if len(names) > 1 else 'differs'}"


def _job_file(arg):
    """The job record ``arg`` names, a TOML file or a folder with a ``job.toml`` and no project file, else None."""
    from maceff_agentcad.config import CONFIG_FILENAME, OLD_CONFIG_FILENAME, default_designs_dir
    from maceff_agentcad.records import JOB_FILE
    path = default_designs_dir() / arg
    path = path if path.exists() else Path(arg)
    if path.is_dir():
        project = any((path / n).is_file() for n in (CONFIG_FILENAME, OLD_CONFIG_FILENAME))
        return path / JOB_FILE if not project and (path / JOB_FILE).is_file() else None
    return path if path.is_file() and path.suffix == ".toml" and path.name != CONFIG_FILENAME else None


def _held(name, number, metadata):
    """Why the QC gate holds a session's latest iteration back, and what to do, or None when it doesn't."""
    if not metadata.get("held_by_qc"):
        return None
    why = str(metadata.get("qc_banner") or "").strip()
    return (f"{name}: the QC gate holds v{number} back; nothing was staged. {why}{' ' if why else ''}Change the part, or accept "
            f"the finding in its program with suppress(RULE, why=...); then finalize again")


def _held_mesh(part, stl):
    """The same for a mesh a job's item names: the project whose exports folder it lies in, or the part's own project
    when the mesh is byte for byte its latest export. None for a mesh nobody can place, and for a project that can't be
    read."""
    import json
    from maceff_agentcad.cli import _project_path
    from maceff_agentcad.config import CONFIG_FILENAME
    stl = Path(stl).resolve()
    folders = [stl.parent.parent] if stl.parent.name == "exports" else []
    try:
        folders += [_project_path(str(part))] if part else []
    except (Exception, SystemExit):                 # a part of a name no project here has
        pass
    for folder in folders:
        try:
            if not (folder / CONFIG_FILENAME).is_file():
                continue
            record = json.loads((folder / "_work" / "session.json").read_text(encoding="utf-8"))
            last = record["iterations"][-1]["number"]
            said = _held(folder.name, last, record.get("project_metadata") or {})
            if said and any(e.read_bytes() == stl.read_bytes() for e in (folder / "exports").glob(f"*_v{last}.stl")):
                return said
        except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
            continue
    return None


def _unturned(part, stl):
    """A warning when a job's item gives no pose, its mesh is byte for byte an export of the part's own project, and QC
    judged that export in a pose: the mesh then lies as it was modelled. None when that isn't certain: a mesh of the
    job's own may have been turned already, and a project that cannot be read says nothing."""
    import json
    from maceff_agentcad import qc as qcmod
    from maceff_agentcad.cli import _engine_for, _project_path
    from maceff_agentcad.config import find_project
    from maceff_agentcad.session import DesignSession
    try:
        folder = _project_path(str(part))
        cfg = find_project(folder) if folder.is_dir() else None
        if cfg is None:
            return None
        session = DesignSession.load_state(folder.name, engine=_engine_for(None, cfg), config=cfg)
        data = Path(stl).read_bytes()
        for it in reversed(session.iterations):
            export = session.project.exports_dir / f"{session.name}_v{it.number}.stl"
            if not (export.is_file() and export.stat().st_size == len(data) and export.read_bytes() == data):
                continue
            ann = qcmod.Annotated.from_records(it.metadata.get("qc_annotations"), it.origins())
            settings = qcmod.settings_with_assembly(cfg)
            pose, where = (ann.pose, ann.pose_source) if ann.pose is not None else \
                (settings.pose if settings else None, f"[qc] pose of {folder.name}" if settings and settings.pose_from ==
                 "[qc] pose" else getattr(settings, "pose_from", ""))
            if pose is None or abs(qcmod.pose_rotation(pose) - qcmod.pose_rotation(None)).max() < 1e-9:
                return None
            keys = ("matrix",) if pose.get("matrix") is not None else ("up", "spin_deg")
            said = "{ " + ", ".join(f"{k} = {json.dumps(pose[k])}" for k in keys if pose.get(k)) + " }"
            return (f"{Path(stl).name} is {export.name} as it was modelled, and QC judged that in another pose ({where}); it is "
                    f"placed as modelled. Fix: pose = {said} in its [[item]]")
    except (Exception, SystemExit):                 # advisory: the job is staged as it is written
        return None
    return None


def _job_items(path):
    """What a job record stages: (its settings, [(name, stl, settings of the item)], its [stage] base_config or
    None, notes, warnings of _unturned, each item's part and mesh). The items' settings are the job's with the item's own quantity and pose. ValueError names the
    first thing that keeps the job from being staged as it is written."""
    from dataclasses import replace
    from maceff_agentcad import qc as qcmod
    from maceff_agentcad.config import ProjectConfig, read_toml
    data = read_toml(path)
    for key in ("print", "slice", "qc", "printers", "stage", "outcome"):
        if not isinstance(data.get(key, {}), dict):
            raise ValueError(f"{path}: {key} is a table, [{key}], not {data[key]!r}")
    cfg = ProjectConfig.load(path)
    items, stage, outcome = data.get("item"), data.get("stage") or {}, data.get("outcome") or {}
    if not isinstance(items, list) or not items or not all(isinstance(i, dict) for i in items):
        raise ValueError(f"{path} lists no [[item]] to stage")
    found, unturned, stems = [], [], [Path(str(i.get("stl"))).stem for i in items]
    taken = set(stems)
    for n, item in enumerate(items, 1):
        which = f"{path}: [[item]] {n} ({item.get('part') or 'no part named'})"
        stl, quantity = item.get("stl"), item.get("quantity", 1)
        if not isinstance(stl, str) or not stl.strip():
            raise ValueError(f"{which} names no mesh: state stl, an STL file, by its path from the record's folder")
        if Path(stl).suffix.lower() != ".stl" or not (path.parent / stl).is_file():
            raise ValueError(f"{which}: stl = {stl!r} is not an STL file in {path.parent}")
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1:
            raise ValueError(f"{which}: quantity = {quantity!r} is not a whole number of at least 1")
        pose = item.get("pose") or (cfg.qc or {}).get("pose")
        if pose and not isinstance(pose, dict):
            raise ValueError(f"{which}: its pose cannot be used: it is a table, {{ up = [x, y, z] }}, with spin_deg "
                             f"when wanted, not {pose!r}")
        try:
            qcmod.pose_rotation(pose)
        except (TypeError, ValueError) as e:
            raise ValueError(f"{which}: its pose cannot be used: {e}") from e
        warning = None if pose else _unturned(item.get("part"), path.parent / stl)
        unturned += [f"[[item]] {n}: {warning}"] if warning else []
        name = stems[n - 1]
        if name in stems[:n - 1]:                   # a plate names its objects apart: the next number nobody has
            number = 2
            while f"{name}_{number}" in taken:
                number += 1
            name += f"_{number}"
            taken.add(name)
        found.append((name, path.parent / stl, replace(cfg, quantity=quantity, qc={**(cfg.qc or {}), "pose": pose})))
    notes = []
    if outcome.get("verdict") in ("failed", "partial", "cancelled"):
        notes.append(f"the record's verdict on this job is {outcome['verdict']!r}: read its [outcome] before printing it again")
    if stage.get("overrides"):
        notes.append("[stage] overrides is not read: a setting is stated in [print] or in [slice.<target>]")
    return (cfg, found, stage.get("base_config") or None, notes, unturned,
            [(item.get("part"), path.parent / item["stl"]) for item in items])


def cmd_stage(args):
    try:
        return _cmd_stage(args)
    except KeyboardInterrupt:
        print("Interrupted: no file in the output folder is half written; a slice that was running was abandoned. A "
              "project that was just being moved aside is under a hidden name, which the next stage names", file=sys.stderr)
        return 130


def _cmd_stage(args):
    from maceff_agentcad import qc as qcmod
    from maceff_agentcad import targets
    from maceff_agentcad.cli import _engine_for, _resolve_project
    from maceff_agentcad.meshmeasure import read_stl
    from maceff_agentcad.session import DesignSession

    if args.copies is not None and args.copies < 1:
        return _refuse(f"--copies {args.copies}: a count of copies is at least 1; nothing was staged")
    record, items, base_config, record_notes, unturned = _job_file(args.project), [], args.base_config, [], []
    if record:
        try:
            cfg, items, stated, record_notes, unturned, meshes = _job_items(record)
        except ValueError as e:
            return _refuse(f"{e}; nothing was staged")
        for item, mesh in meshes:
            held = _held_mesh(item, mesh)
            if held:
                return _refuse(held)
        name = record.resolve().parent.name
    else:
        cfg, _, name = _resolve_project(args.project)
    try:
        target = targets.get_target(args.target)
    except ValueError as e:
        return _refuse(e)
    if "write_job" not in target.capabilities:
        return _refuse(f"target {target.name!r} does not write a job (its capabilities: "
                       f"{', '.join(sorted(target.capabilities)) or 'none'})")
    if args.slice and "slice" not in target.capabilities:
        return _refuse(f"target {target.name!r} does not slice (its capabilities: "
                       f"{', '.join(sorted(target.capabilities))}); stage without --slice and slice the project "
                       f"in the slicer")
    if args.slice and not target.available():
        return _refuse(f"{target.unavailable_reason()}; nothing was staged (stage without --slice to write the "
                       f"project alone)")
    if args.base_config and "base_config" not in target.job_options:
        return _refuse(f"target {target.name!r} takes no base configuration (--base-config); it starts from "
                       f"nothing the user supplies")
    if record and stated and "base_config" not in target.job_options:
        record_notes.append(f"[stage] base_config is not used: target {target.name!r} takes no base configuration")
    elif record and stated and not base_config:
        base_config = record.parent / str(stated)
        if not base_config.is_file():
            return _refuse(f"{record}: [stage] base_config = {str(stated)!r} is not a file in {record.parent}; correct "
                           f"it, or pass --base-config PATH; nothing was staged")
    intent = dict(cfg.print_intent)
    mapped, unmapped = {}, []
    if "map_intent" in target.capabilities:
        try:
            mapped, unmapped = target.map_intent(intent)
        except targets.TargetError as e:
            return _refuse(e)
    qs = qcmod.settings_with_assembly(cfg) or qcmod.QCSettings()
    qc_printer = qcmod.printer_for(cfg, qs)
    options = {"base_config": Path(base_config)} if base_config else {}
    folders = [] if record else cfg.part_projects() or [(Path(cfg.project_dir), cfg)]
    declared = {}                                   # what each part's program declared for QC: its pose, what it accepts
    incomplete = unturned                           # what an export's engine found missing from the mesh it wrote
    finalized = list(items)                         # the parts first: "finalize it first" before any target setting
    for folder, part_cfg in folders:
        try:
            session = DesignSession.load_state(Path(folder).name, engine=_engine_for(None, part_cfg), config=part_cfg)
        except (FileNotFoundError, ValueError) as e:
            return _refuse(e)
        it = session.iterations[-1] if session.iterations else None
        stl = session.project.exports_dir / f"{session.name}_v{it.number}.stl" if it else None
        if it is not None and it.no_part:
            return _refuse(f"v{it.number} of {session.name}, its latest iteration, {it.no_part[0]} ({it.no_part[1]}): iterate "
                           f"again and finalize first")
        if stl is None or not stl.is_file():
            return _refuse(f"{session.name} has no export of its latest iteration: finalize it first")
        held = _held(session.name, it.number, session.project.metadata)
        if held:
            return _refuse(held)
        finalized.append((session.name, stl, part_cfg))
        declared[session.name] = qcmod.Annotated.from_records(it.metadata.get("qc_annotations"), it.origins())
        incomplete += [f"{session.name}: {text}" for text in
                       qcmod.lost_from_mesh(it.metadata, qcmod.settings_with_assembly(part_cfg) or qs)]
    try:
        printer = target.job_printer(options)       # the bed the target will check, when it has one of its own
    except targets.TargetError as e:
        return _refuse(e)
    bed_from = f"its bed from {printer.source}" if printer else "the QC printer's bed"
    printer = printer or qc_printer
    centre = printer.bed_centre()
    grid_parts = {}                                 # parts of a grid engine, left out of the support check
    needs = []                                      # what each part asks of the plate's support threshold
    air = []                                        # the parts with a piece that starts in the air, and where
    placed = []                                     # each part posed and centred on the bed, with its size there
    for part_name, stl, part_cfg in finalized:
        part_qc = qcmod.settings_with_assembly(part_cfg) or qs
        try:
            V, _ = read_stl(stl)
        except (OSError, ValueError, struct.error) as e:
            return _refuse(f"{part_name}: {stl} cannot be read as an STL mesh ({e}): cut short, or another kind of "
                           f"file; nothing was staged")
        if not len(V):
            return _refuse(f"{part_name}: {stl} holds no triangles; nothing was staged")
        ann = declared.get(part_name) or qcmod.Annotated()
        # as QC judged it: the pose the program states comes before the one in the project's file
        pose = next((p for p in (ann.pose, part_qc.pose, qs.pose) if p is not None), None)
        T, extent = bed_transform(V, pose, centre)
        copies = args.copies if args.copies is not None else int(part_cfg.quantity or 1)
        placed.append((part_name, stl, T, (float(extent[0]), float(extent[1]), copies)))
        from maceff_agentcad import stagecheck
        if part_cfg.engine in stagecheck.GRID_ENGINES:
            grid_parts.setdefault(part_cfg.engine, []).append(part_name)
            need = None
        else:
            need = _support_need(stl, pose, part_qc, qc_printer)
        if need is not None:
            needs.append((part_name, need))
        if args.slice and part_cfg.engine not in stagecheck.GRID_ENGINES:
            starts = _air_starts(stl, pose, part_qc, ann, float(getattr(getattr(cfg, "print", None), "layer_height", 0.2) or 0.2))
            air += [(part_name, starts)] if starts else []
    parts = [targets.JobPart(part_name, stl, copies=size[2], transform=T) for part_name, stl, T, size in placed]
    native = targets.native_tables(cfg, target.name)
    _, conflicts = targets.layer_native(mapped, native)
    job = targets.Job(name, parts, intent=intent, native=native, options=options)
    try:
        reach = target.reach(job)                   # what the slicer lays beside the parts
    except targets.TargetError as e:
        return _refuse(e)
    from maceff_agentcad.targets.layout import arrange_with_skirt
    bed_width, bed_depth = (float(v) for v in printer.build_volume[:2])
    places, needed, skirt_fits = arrange_with_skirt([size for *_, size in placed], (bed_width, bed_depth), reach.part, reach.plate)
    if places is None:
        count = sum(copies for *_, (_, _, copies) in placed)
        return _refuse(f"{count} instance(s) of {len(placed)} part(s) take rows {needed:g} mm deep in all"
                       f"{f', with {reach.part:g} mm round each for {reach.why}' if reach.part else ''}, deeper than "
                       f"the {bed_depth:g} mm bed of {printer.label} ({bed_from}); nothing was staged (fewer copies, "
                       f"another pose, or more than one plate)")
    for part, where in zip(parts, places):
        part.places = where
    out_dir = Path(args.output) if args.output else Path(cfg.project_dir) / "exports" / f"stage_{target.name}"
    from maceff_agentcad.targets import stamp
    names = [f"{job.name}.3mf", f"{job.name}.placement.json", f"{job.name}.stamp.json"]
    names_scanned = names + [f"{job.name}.gcode", f"{job.name}.bgcode"]     # a slice's G-code is made under a hidden name
    earlier = {}
    for path in (out_dir / n for n in names_scanned[-2:]):
        try:
            if path.is_file():
                earlier[path] = path.stat().st_mtime_ns
        except OSError:                             # a folder that can't be entered: write_job says so
            pass
    try:
        written = target.write_job(job, out_dir)
    except BaseException as e:                      # everything was put back inside write_job
        _report_leftovers(stamp, out_dir, names_scanned, sys.stderr)
        if isinstance(e, targets.TargetError):
            return _refuse(e)
        raise
    if getattr(written, "kept", None):
        k = written.kept
        print(f"  note: {job.name}.3mf {written.kept_why or stamp.CHANGED}; kept as {k.name} in {k.parent}, and the "
              f"staged project is written fresh")
    _report_leftovers(stamp, out_dir, names_scanned, sys.stdout)
    print(f"staged {name} for {target.name} on {printer.label} ({bed_from}): {len(parts)} part(s), "
          f"{sum(p.copies for p in parts)} instance(s)")
    for path in written:
        print(f"  {path}")
    for note in getattr(written, "notes", ()):
        print(f"  note: {note}")
    if not record and printer is not qc_printer and _size(printer) != _size(qc_printer):
        print(f"  note: QC judged the parts against {qc_printer.label} ({_size(qc_printer)}); they are placed on "
              f"{printer.label} ({_size(printer)}), {_differs(printer, qc_printer)}")
    for note in record_notes:
        print(f"  note: {note}")
    if reach.beyond and not args.slice:
        print(f"  note: {reach.beyond}; --slice tells whether it stays on the bed")
    for note in [] if record else _own_settings(finalized, cfg, target.name):
        print(f"  note: {note}")
    for c in conflicts:
        print(f"  conflict: {c}")
    for u in unmapped:
        print(f"  not mapped: {u}")
    try:
        warnings = _advisories(job, written, target, intent, parts, needs, grid_parts, qc_printer,
                               base_config=base_config)
    except Exception as e:                          # advisory only: the files are written, the exit status is not its to change
        print(f"warning check failed: {e}", file=sys.stderr)
        warnings = []
    if not skirt_fits:
        warnings.append(f"the skirt will leave the bed: it takes {reach.plate:.1f} mm round the plate, and there is less. "
                        f"Fix: skirts = 0 in [slice.{target.name}], or fewer copies")
    for w in incomplete + warnings:
        print(f"  warning: {w}")
    status = _slice_and_read(target, written, out_dir, record or cfg.project_dir, air,
                             [Path(p.stl) for p in job.parts]) if args.slice else 0
    for path, mtime in earlier.items():
        if path.is_file() and path.stat().st_mtime_ns == mtime:
            print(f"  note: {path.name} was there before this stage, sliced from an earlier project: it does not show "
                  f"what was staged now; slice the new project before printing")
    return status


def _report_leftovers(stamp, out_dir, names, file):
    """Name, never remove, the hidden files an interrupted stage left for these names: in the output folder and
    beside a link's target (a link is written through)."""
    out_dir = Path(out_dir)
    folders = {out_dir: set(names)}
    for n in names:
        real = stamp.real_target(out_dir / n)
        folders.setdefault(real.parent, set()).add(real.name)
    for folder, finals in folders.items():
        if not folder.is_dir():
            continue
        if not os.access(folder, os.R_OK):
            print(f"  note: {folder} cannot be listed here, so leftovers of an interrupted stage were not looked "
                  f"for", file=file)
            continue
        for path, final, kind, uncertain in stamp.leftovers(folder, sorted(finals)):
            what = {"prev": f"an earlier copy of {final}; if {final} is missing, rename it back",
                    "slice": f"the working folder of an unfinished slice of {final}; delete it once no prusa-slicer "
                             f"is still running from it",
                    "tmp": f"an unfinished new copy of {final}; safe to delete"}[kind]
            if kind == "prev" and final.endswith(".3mf") and stamp.holds_an_edit(path):
                what = (f"this is a project that was EDITED, not stage's own: it was moved aside when a stage was "
                        f"killed; do not delete it; rename it to {final} to go on with it, or to "
                        f"{final[:-4]}.edited-<date>.3mf to keep it beside a fresh one")
            if uncertain:
                what += "; but the process that made it may still be running"
            shown = path.name if folder == out_dir else str(path)
            print(f"  note: leftover from an interrupted stage: {shown} ({what})", file=file)


def _slice_and_read(target, written, out_dir, intent_from, air=(), stls=()):
    """Slice the staged project headless, then read what came out as gcode check and gcode supports would:
    the settings against the intent of ``intent_from``, a project's folder or a job record (exit 1 on an error), and
    where supports touch the parts (``stls``: the STLs that were placed, to tell a contact inside a cavity).

    All of it happens on this run's own files, in a hidden folder beside the project: a copy of the project this run
    wrote and of its placement, and the G-code made from them. The G-code is given its place under the folder's lock,
    and only while the project there is still this run's, so two runs at once never read or leave each other's."""
    import shutil
    from argparse import Namespace
    from maceff_agentcad import targets
    from maceff_agentcad.cli import _supports_read, _supports_report, cmd_gcode_check
    from maceff_agentcad.targets import stamp

    out_dir = Path(out_dir)
    project = next((Path(p) for p in written if Path(p).suffix == ".3mf"), Path(written[0]))
    sidecar = next((Path(p) for p in written if str(p).endswith(".placement.json")), None)
    wrote = getattr(written, "md5", None)
    folders = {out_dir, project.parent, stamp.real_target(project).parent}

    def say(line):
        print(f"  note: {line}", file=sys.stderr)

    def no_longer_ours(path):
        try:
            if wrote is None or stamp.md5_of(path) == wrote:
                return None
            by = stamp.application_of(path)
            return f"it was replaced since, by {stamp.clean(by)}" if by else "it was replaced since"
        except OSError as e:
            return f"it cannot be read: {e.strerror or e}"

    work = stamp.unique_name(out_dir / project.name, ".slice")
    try:
        work.mkdir()
        own = work / project.name
        with stamp.locked_all(folders, shared=True, wait=stamp.LOCK_WAIT, say=say) as lk:
            if lk.busy:
                return _refuse(f"{project.name} was staged and not sliced: {out_dir} is in use by another stage")
            shutil.copyfile(project, own)
            if sidecar:
                shutil.copyfile(sidecar, work / sidecar.name)
        gone = no_longer_ours(own)
        if gone:
            print(f"Error: {project.name} is no longer the project this run wrote ({gone}); it was not sliced",
                  file=sys.stderr)
            return 1
        made = target.slice(own, work)
        with stamp.locked_all(folders, say=say):
            gone = no_longer_ours(project)
            if gone:
                print(f"Error: {project.name} is no longer the project this run wrote ({gone}); the G-code sliced "
                      f"from this run's is not kept", file=sys.stderr)
                return 1
            sliced = _give_place(made, out_dir)
        print(f"sliced: {sliced}")
        _say_print(made, air)
        checked = cmd_gcode_check(Namespace(file=str(made), project=str(intent_from), intent=None, json=False))
        # Where supports touch is advisory: a contact in a cavity is printed, not counted. A support map that cannot
        # be read at all is counted, so exit 0 still means everything that was sliced was read. Only the reading is
        # caught: a failure in the analysis after it is a bug, and surfaces as one.
        args = Namespace(file=str(made), contact_distance=None, min_area=1.0,
                         placement=str(work / sidecar.name) if sidecar else None,
                         stl_root=list(stls) or (str(sidecar.parent) if sidecar else None), png=None, json=False)
        try:
            read = _supports_read(args)
        except (OSError, ValueError) as e:          # a BGCodeError is a ValueError
            print(f"Error: the support map of {sliced} could not be read: {e}", file=sys.stderr)
            return 1
        _supports_report(args, read)
        return checked or 0
    except targets.TargetError as e:
        return _refuse(e)
    except stamp.Busy as e:
        return _refuse(f"{e.strerror or e}; {project.name} was staged, and its G-code was not kept")
    except OSError as e:
        return _refuse(f"{project.name} was staged and could not be sliced into {out_dir}: {e.strerror or e}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _give_place(made, out_dir):
    """Put a copy of the G-code beside the project; ``made`` stays, a file of its own, to be read. An earlier slice of
    the other kind goes, since it would read as this one."""
    import os
    import shutil
    from maceff_agentcad.targets import stamp
    final = Path(out_dir) / made.name
    tmp = stamp.unique_name(final)
    try:
        shutil.copyfile(made, tmp)
        os.replace(tmp, final)
    finally:
        stamp.discard([tmp])
    if final.suffix in (".gcode", ".bgcode"):
        stamp.discard([final.with_suffix(".bgcode" if final.suffix == ".gcode" else ".gcode")])
    return final


def register(subparsers, groups):
    p = subparsers.add_parser("stage", help="Write a finalized project's parts, or a print job's items, posed and placed, for an "
                                        "output target")
    p.add_argument("project", help="Project name (folder under designs_dir) or path; an assembly stages its parts. Or a print "
                                   "job: its job.toml, or the folder that holds it")
    p.add_argument("--target", required=True, help="Output target name (see maceff_agentcad targets)")
    p.add_argument("-o", "--output", default=None, help="Folder for the staged files (default: exports/stage_<target>)")
    p.add_argument("--copies", type=int, default=None,
                   help="Copies of each part (default: each part's [project] quantity, or a job item's quantity)")
    p.add_argument("--base-config", default=None,
                   help="Complete configuration a slicer target starts from: an exported .ini, a project 3MF or a "
                        "sliced .gcode/.bgcode (default: a job's [stage] base_config, else the target's entry in targets.toml in the maceff-agentcad user "
                        "config folder)")
    p.add_argument("--slice", action="store_true",
                   help="Also slice the staged project headless (targets that slice; see maceff_agentcad targets), then "
                        "check its settings against the intent and map where supports touch; exit 1 on a settings "
                        "error")
    p.set_defaults(func=cmd_stage)
