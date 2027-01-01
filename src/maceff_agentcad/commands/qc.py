"""``maceff_agentcad qc`` and ``maceff_agentcad printers``: design rules judged before a print, and the
printers they are judged against."""

import json
import sys
from pathlib import Path


def _print_report(name, report):
    p = report["printer"]
    pose = report["pose"]
    stated = f"matrix {pose['matrix']}" if pose.get("matrix") else f"up {pose.get('up', [0, 0, 1])}, spin {pose.get('spin_deg', 0)}"
    print(f"{name} v{report['iteration']} against {p['label']} ({p['name']}, {p['process']}, "
          f"{' x '.join(f'{v:g}' for v in p['build_volume'])} mm; {p['source']}); "
          f"pose {stated} ({report.get('pose_from', '[qc] pose')})")
    for f in report["findings"]:
        print(f"  {f['severity'].upper() if f['severity'] == 'error' else f['severity']}: {f['rule']}: "
              f"{f['sentence']} (limit: {f['layer']})")
    for s in report.get("suppressed", []):
        print(f"  suppressed: {s['rule']} at {s['source']}, because {s['why']}: {s['finding']}")
    for item in report.get("loosened", []):
        print(f"  loosened: {item['limit']} {item['value']:g} (from {item['below']:g}) for {item['feature']!r} at "
              f"{item['source']}" + (f", because {item['why']}" if item["why"] else ", with no reason given"))
    print("  limits: " + ", ".join(f"{k} {v['value']:g} ({v['layer']})" for k, v in report["limits"].items()))
    if report.get("resolution"):
        from maceff_agentcad.qc import mm_text
        r = report["resolution"]
        made = [f"voxel {r['voxel_mm']:g} mm"] if r.get("voxel_mm") is not None else []
        made += [f"stride {r['stride']}"] if r.get("stride") is not None else []
        print(f"  mesh resolution: {mm_text(r['mm'])}" + (f" ({' x '.join(made)}{', exact faces' if r.get('exact') else ''})" if made else "") +
              "; a width is read only where the mesh resolves at most half its limit")
    if report.get("not_judged"):
        print(f"  QC {report['not_judged']}")
    if report["not_measured"]:
        print("  not measured: " + "; ".join(f"{k} ({why})" for k, why in report["not_measured"].items()))
    errors = sum(f["severity"] == "error" for f in report["findings"])
    warnings = sum(f["severity"] == "warning" for f in report["findings"])
    print(f"qc: {errors} error(s), {warnings} warning(s)" + ("; the gate is on" if report.get("gate") else ""))


def _latest_mesh(session, command):
    """The mesh to judge the latest iteration by, and what the export that wrote it said (None when unknown): the
    finalized export, else one made now. No mesh, with a line on stderr, when the export fails."""
    from maceff_agentcad import qc as qcmod

    it = session.iterations[-1]
    stl = session.own_export(it)
    mesh_md = qcmod.judged_facts(it.metadata, session.engine.MESH_FRAME)     # what the export that wrote this mesh said; None when unknown
    if stl is None or mesh_md is None:      # not finalized yet, or an export no record ties to its facts:
        # export the latest iteration for QC alone
        stl = Path(it.source_path).parent / f"{session.name}_v{it.number}_qc.stl"
        result = session.engine.export(it.source_path, stl, fmt="stl", defines=it.defines or session.defines or None)
        from maceff_agentcad.engine import warning_text
        judged = [warning_text(r) for r in result.metadata.get("build_warnings") or [] if r.get("about") == "mesh"]
        for warning in result.warnings:
            if result.success and warning in judged:
                continue                              # the report has it, as a finding of mesh_complete
            print(f"maceff_agentcad warning: v{it.number} export: {warning}", file=sys.stderr)
        if not result.success:
            print(f"maceff_agentcad {command}: no mesh of v{it.number} ({'; '.join(result.errors)}); nothing measured", file=sys.stderr)
            stl = None
        else:
            mesh_md = qcmod.export_facts(result.metadata)       # made now, with today's settings: its resolution is the one to judge by
    return stl, mesh_md


def _no_part(it):
    """The refusal of an iteration that left no part to measure, or None."""
    return it.no_part and (f"Error: v{it.number}, the latest iteration, {it.no_part[0]}, so there is nothing to measure "
                           f"({it.no_part[1]}): iterate again")


def cmd_qc(args):
    if getattr(args, "max_runs", None) is not None and args.max_runs < 1:
        print(f"Error: --max-runs {args.max_runs}: at least 1 rebuild is needed, the base's own", file=sys.stderr)
        return 2
    from maceff_agentcad import qc as qcmod
    from maceff_agentcad.cli import _engine_for, _resolve_project
    from maceff_agentcad.session import NOT_JUDGED, DesignSession

    cfg, _, project_name = _resolve_project(args.project)
    try:
        qs = qcmod.settings_with_assembly(cfg) or qcmod.QCSettings()
        session = DesignSession.load_state(project_name, engine=_engine_for(None, cfg), config=cfg)
    except (FileNotFoundError, ValueError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    if not session.iterations:
        print(f"Error: {project_name} has no iteration to judge", file=sys.stderr)
        return 2
    it = session.iterations[-1]
    if _no_part(it):
        print(_no_part(it), file=sys.stderr)
        return 2
    stl, mesh_md = _latest_mesh(session, "qc")
    if stl is None and it.unmeasured:
        print(f"Error: v{it.number}, the latest iteration, could not be measured", file=sys.stderr)
        return 2
    unjudged = mesh_md is None
    if unjudged:
        mesh_md = {}
    try:
        report = qcmod.run(cfg, stl, qs, printer_override=args.printer, annotations=it.metadata.get("qc_annotations"),
                           origin_of=it.origins(),
                           resolution_mm=mesh_md.get("resolution_mm"), grid=qcmod.mesh_facts(mesh_md),
                           no_mesh_reason=NOT_JUDGED if unjudged and stl is None else None,
                           build_warnings=mesh_md.get("build_warnings"), mesh_checked=bool(mesh_md.get("mesh_checked")))
    except (KeyError, ValueError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    report.update(iteration=it.number, mesh=str(stl) if stl else None)
    if getattr(args, "fixes", False):
        src = Path(it.source_path) if it.source_path else None
        if session.engine.name != "build123d":
            # a VoxelCAD program is a .py file too, and the sweep would rebuild it with build123d
            print(f"maceff_agentcad qc: --fixes turns the knobs of a build123d program; this project's engine is "
                  f"{session.engine.name}", file=sys.stderr)
        elif src is None or src.suffix.lower() != ".py":
            print("maceff_agentcad qc: --fixes turns the knobs of a build123d program; this iteration has none", file=sys.stderr)
        else:
            layer = float(getattr(getattr(cfg, "print", None), "layer_height", 0.2) or 0.2)
            try:
                runs = getattr(args, "max_runs", None)
                report["sensitivity"] = qcmod.sensitivity(report, src, it.defines or session.defines or None,
                                                          max_runs=16 if runs is None else runs, layer=layer)
                if not report["sensitivity"]:
                    print("maceff_agentcad qc: --fixes tries the knobs a declared feature names for an error in it, and there "
                          "is no such error; nothing was tried", file=sys.stderr)
            except (ValueError, RuntimeError) as e:
                print(f"maceff_agentcad qc: no fixes measured: {e}", file=sys.stderr)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        _print_report(session.name, report)
    return 1 if qcmod.errors(report) or (qs.gate and report.get("not_judged")) else 0


def cmd_poses(args):
    from maceff_agentcad import poses
    from maceff_agentcad import qc as qcmod
    from maceff_agentcad.cli import _engine_for, _resolve_project
    from maceff_agentcad.session import DesignSession

    cfg, _, project_name = _resolve_project(args.project)
    try:
        asked = [poses.parse_up(text) for text in args.up or []]
        qs = qcmod.settings_with_assembly(cfg) or qcmod.QCSettings()
        printer = qcmod.printer_for(cfg, qs, args.printer)
        limits = qcmod.limits(printer, qs)
        if "max_overhang_deg" not in limits:
            raise ValueError(f"{printer.label} ({printer.process}) has no overhang limit to compare poses by; "
                             f"name another with --printer, or set [qc.limits] max_overhang_deg")
        session = DesignSession.load_state(project_name, engine=_engine_for(None, cfg), config=cfg)
        if not session.iterations:
            raise ValueError(f"{project_name} has no iteration to measure")
    except (FileNotFoundError, KeyError, ValueError) as e:
        print(f"Error: {e.args[0] if isinstance(e, KeyError) else e}", file=sys.stderr)
        return 2
    it = session.iterations[-1]
    if _no_part(it):
        print(_no_part(it), file=sys.stderr)
        return 2
    stl, facts = _latest_mesh(session, "poses")
    mesh = qcmod.in_program_frame(qcmod.load_mesh(stl), qcmod.mesh_facts(facts))
    if mesh is None:
        if stl is not None:
            print(f"maceff_agentcad poses: {stl} can't be read as a mesh; nothing measured", file=sys.stderr)
        return 2
    ann = qcmod.Annotated.from_records(it.metadata.get("qc_annotations"), it.origins())
    own = ann.pose if ann.pose is not None else qs.pose
    layer = float(getattr(getattr(cfg, "print", None), "layer_height", 0.2) or 0.2)
    tol = max(0.05, 1e-4 * float(mesh.diag), float((facts or {}).get("resolution_mm") or 0.0))
    limit, source = limits["max_overhang_deg"]
    rows = poses.compare(mesh, ([dict(own or poses.parse_up("z"))] + asked) if asked else poses.candidates(own), printer,
                         limits, ann.features, layer, tol)
    if args.json:
        print(json.dumps({"iteration": it.number, "printer": printer.name, "max_overhang_deg": limit, "poses": rows}, indent=2))
        return 0
    print(f"{session.name} v{it.number} on {printer.label}: overhang is the area past {limit:g} deg from vertical "
          f"({source}), bridges left out; the first pose is the part's own; it tips when leaned that far, a brim not counted (negative: "
          "it is out of balance as it stands)")
    head = ("pose", "height mm", "on the bed mm2", "overhang mm2", "worst deg", "longest bridge mm", "starts in the air", "tips at deg")
    lines = [head] + [(row["name"], f"{row['height_mm']:.1f}" + ("" if row["fits"] else " (too large)"),
                       f"{row['bed_mm2']:.0f}", f"{row['overhang_mm2']:.0f}",
                       "-" if row["worst_deg"] is None else f"{row['worst_deg']:.0f}",
                       "-" if row["longest_bridge_mm"] is None else f"{row['longest_bridge_mm']:.1f}",
                       str(row["air_starts"]), "-" if row["tips_at_deg"] is None else f"{row['tips_at_deg']:.0f}") for row in rows]
    widths = [max(len(line[i]) for line in lines) for i in range(len(head))]
    for line, row in zip(lines, [None] + rows):
        print("  " + "  ".join(cell.ljust(w) if i == 0 else cell.rjust(w) for i, (cell, w) in enumerate(zip(line, widths))))
        for f in (row or {}).get("features", []):
            print(f"      {f['name']}: {f['bed_mm2']:.0f} mm2 on the bed, {f['overhang_mm2']:.0f} mm2 overhang")
    return 0


def cmd_printers(args):
    from maceff_agentcad import printers
    from maceff_agentcad.config import ProjectConfig
    from maceff_agentcad.textfile import FileError

    try:
        cfg = ProjectConfig.discover(Path.cwd())
    except (FileError, OSError) as e:                       # the other printers are known without this folder's project
        print(f"Warning: {e}; the printers of this project are not listed", file=sys.stderr)
        cfg = None
    reg = printers.registry(cfg)
    if args.json:
        print(json.dumps([p.to_dict() for p in reg.values()], indent=2))
        return 0
    for p in reg.values():
        nozzle = f", {p.nozzle_mm:g} mm nozzle" if p.nozzle_mm else ""
        print(f"{p.name:<10} {p.label} ({p.process}{nozzle}), {' x '.join(f'{v:g}' for v in p.build_volume)} mm; "
              f"{p.source}")
    return 0


def register(subparsers, groups):
    from maceff_agentcad.cli import _requires        # here, not at import: the CLI imports this module

    pq = subparsers.add_parser("qc", help="Judge a project's latest iteration against its printer's design rules")
    pq.add_argument("project", help="Project name (folder under designs_dir) or path")
    pq.add_argument("--printer", default=None, help="Judge against this printer instead of the project's")
    pq.add_argument("--json", action="store_true", help="Print the report as JSON")
    pq.add_argument("--fixes", action="store_true",
                    help="For each error a feature claims, turn the knobs the feature names and say what each does "
                         "(build123d projects only)")
    pq.add_argument("--max-runs", type=int, default=None, metavar="N",
                    help="Rebuilds --fixes may make, the base included (default 16)")
    _requires(pq, "--max-runs", "--fixes")      # None until given, so the default never counts as given
    pq.set_defaults(func=cmd_qc)

    po = subparsers.add_parser("poses", help="Compare print poses: overhang, bridges, bed area, height and how steady the part stands, per declared feature")
    po.add_argument("project", help="Project name (folder under designs_dir) or path")
    po.add_argument("--up", action="append", metavar="DIR",
                    help="Compare the part's own pose with this one: the part's direction that points up, an axis (z, -z) or "
                         "x,y,z; repeatable (default: the other axes)")
    po.add_argument("--printer", default=None, help="Compare for this printer instead of the project's")
    po.add_argument("--json", action="store_true", help="Print the comparison as JSON")
    po.set_defaults(func=cmd_poses)

    pp = subparsers.add_parser("printers", help="The printers QC knows: process, build volume, nozzle, defaults")
    pp.add_argument("--json", action="store_true", help="Print the registry as JSON, with each printer's defaults")
    pp.set_defaults(func=cmd_printers)
