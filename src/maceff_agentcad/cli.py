"""maceff-agentcad command-line interface."""

import argparse
import errno
import importlib
import functools
import json
import math
import os
import pkgutil
import re
import shlex
import sys
from pathlib import Path

from maceff_agentcad import __version__, whole
from maceff_agentcad.camera import MULTI_VIEW_DEFAULT, STANDARD_PRESETS


# argparse reads a bare "-30,0,0:1,0,0" as an unknown option, because only a lone number counts as negative.
# A parser whose options take coordinate lists sets this as its _negative_number_matcher, so a leading
# minus sign is a number there and `--line -30,0,0:1,0,0` works as `--line=-30,0,0:1,0,0` does.
SIGNED_NUMBER_LIST = re.compile(r"^-\d*\.?\d+(?:[eE][-+]?\d+)?[-+\d.eE,:]*$")


def _requires(parser, flag, *any_of):
    """Declare that ``flag`` takes effect only beside one of ``any_of``. Given without them, :func:`main`
    names it on stderr as ignored, so a flag never does nothing in silence."""
    parser.set_defaults(_requires=[*(parser.get_default("_requires") or []), (flag, any_of)])


def _given(args, flag):
    value = getattr(args, flag.lstrip("-").replace("-", "_"), None)
    return value is not None and value is not False and value != []        # 0 is a value given


def _say_ignored(args):
    for flag, any_of in getattr(args, "_requires", None) or ():
        if _given(args, flag) and not any(_given(args, f) for f in any_of):
            print(f"maceff_agentcad: {flag} ignored: it takes effect with {' or '.join(any_of)}", file=sys.stderr)


def _parse_defines(define_list):
    """Parse ['-D', 'key=value', ...] into a dict; an entry without '=' is refused, never dropped."""
    defines = {}
    for d in define_list:
        k, eq, v = d.partition("=")
        if not eq or not k.strip():
            print(f"Error: -D {d!r}: expected VAR=VAL", file=sys.stderr)
            sys.exit(2)
        defines[k.strip()] = v
    return defines


def _check_source(engine, source, args, defines=None, flag="-D", cfg=None):
    """Refuse, before anything runs, what this engine cannot do with this source: an --engine that reads another
    kind of file, a source for another engine than the project's (``cfg``, for a session), and a -D name the source does not have (where the engine can tell)."""
    if getattr(args, "engine", None) and source.suffix.lower() != engine.file_extension:
        print(f"Error: --engine {args.engine} reads {engine.file_extension} files; {source.name} is not one",
              file=sys.stderr)
        sys.exit(2)
    if cfg is not None:                                              # a session keeps to its project's engine
        from maceff_agentcad.engines import engines_of
        able = engines_of(source)
        if cfg.engine not in able and (able or source.suffix.lower() != engine.file_extension):
            what = f"a source for {' or '.join(able)}" if able else f"a {source.suffix or 'file without an extension'}, which no engine reads"
            print(f"Error: {source.name} is {what}; this project's engine is {cfg.engine}, which reads "
                  f"{engine.file_extension} files. Nothing was run."
                  + (f" Fix: set engine = \"{able[0]}\" under [project] in {cfg.source_file}" if able else ""), file=sys.stderr)
            sys.exit(2)
    names = engine.parameters(source) if defines else None
    if defines and names is None and source.suffix.lower() == ".py":
        from maceff_agentcad.params import lacks_build
        if lacks_build(source.read_text(errors="replace", encoding="utf-8")):
            print(f"Error: {flag} {', '.join(sorted(defines))}: {source.name} has no build(), so it has no parameters. "
                  f"Fix: make the part in def build({', '.join(f'{n}=...' for n in sorted(defines))}) and return it",
                  file=sys.stderr)
            sys.exit(2)
    unknown = sorted(set(defines or ()) - set(names)) if names is not None else []
    unknown = [n for n in unknown if not n.startswith("$")]          # OpenSCAD's special variables are always there
    if unknown:
        print(f"Error: {flag} {', '.join(unknown)}: {source.name} has no such parameter "
              f"(it has: {', '.join(sorted(names)) or 'none'})", file=sys.stderr)
        sys.exit(2)


def _apply_exact(engine, args):
    """``--exact`` for this one run, over the project's setting; an engine without the setting refuses it."""
    if not getattr(args, "exact", False):
        return
    if "exact" not in engine.known_settings:
        print(f"Error: --exact: {engine.name} has no such setting; it is for a grid engine's mesh (voxelcad)",
              file=sys.stderr)
        sys.exit(2)
    engine.override_setting("exact", True)


def _engine_for(engine_name, cfg):
    """Resolve the engine: explicit flag, else the project config, else openscad.

    Settings come from the config's ``[engine.<name>]`` table when a config is
    present, so a project's tuning reaches the engine on every command path.
    """
    from maceff_agentcad.engines import get_engine

    name = engine_name or (cfg.engine if cfg else None) or "openscad"
    settings = cfg.engine_settings(name) if cfg else None
    return get_engine(name, settings=settings)


def _milliseconds(text):
    """A time limit; 0 would be none at all to the browser, and a negative one is past before it starts."""
    try:
        limit = int(text)
    except ValueError:
        limit = 0
    if limit < 1:
        raise argparse.ArgumentTypeError(f"{text!r} is not a time: a whole number of milliseconds, 1 or more")
    return limit


def _pixels(text):
    """An image size: a usage error for one that a renderer would quietly replace by its own."""
    try:
        size = int(text)
    except ValueError:
        size = 0
    if not 16 <= size <= 16384:
        raise argparse.ArgumentTypeError(f"{text!r} is not a size: one number of pixels from 16 to 16384, for a square image")
    return size


def _engine_for_source(args, cfg, source):
    """The engine for one source file: ``--engine``, else the project's when the source can be for it, else the one the
    source is for, by its extension and what it imports. A Python file is never handed to OpenSCAD."""
    from maceff_agentcad.engines import engines_of

    able = engines_of(source)
    if args.engine or (cfg and cfg.engine in able):
        return _engine_for(args.engine, cfg)
    if not able:
        from maceff_agentcad.engines import engine_extensions
        print(f"Error: no engine reads {source.name}; a source is a {' or '.join(sorted(set(engine_extensions().values())))} file",
              file=sys.stderr)
        sys.exit(2)
    if len(able) > 1:
        from maceff_agentcad.engines import imported_packages
        what = f"both {' and '.join(able)}" if imported_packages(source) & set(able) else f"neither {' nor '.join(able)}"
        print(f"Error: {source.name} imports {what}, so its engine can't be told. Fix: name it with "
              f"--engine", file=sys.stderr)
        sys.exit(2)
    if cfg:
        print(f"maceff_agentcad: {source.name} is a source for {able[0]}, so that engine is used, not the project's "
              f"{cfg.engine}", file=sys.stderr)
    return _engine_for(able[0], cfg)


def cmd_render(args):
    """Render a CAD source file to PNG images."""
    from maceff_agentcad.config import ProjectConfig

    source = Path(args.source_file)
    if not source.exists():
        print(f"Error: File not found: {source}", file=sys.stderr)
        sys.exit(1)

    cfg = ProjectConfig.discover(source.parent)
    engine = _engine_for_source(args, cfg, source)
    if not engine.available():
        print(f"Error: {engine.name} is not available.", file=sys.stderr)
        sys.exit(1)

    _apply_exact(engine, args)
    output_dir = Path(args.output_dir) if args.output_dir else source.parent / "output"
    output_dir.mkdir(parents=True, exist_ok=True)

    views = args.views if args.views else MULTI_VIEW_DEFAULT
    defines = _parse_defines(args.define) if args.define else None
    _check_source(engine, source, args, defines)
    result = engine.render(source, output_dir, views=views, image_size=args.size, defines=defines)

    rep = None
    if getattr(args, "report", False):
        from maceff_agentcad.report import feature_effect, render_lines, rules_of
        rep = feature_effect(None, result.metadata, **rules_of(engine))
    for warn in result.warnings:
        if rep is None or warn not in rep.warnings:          # the report says it below
            print(f"Warning: {warn}", file=sys.stderr)
    for err in result.errors:
        print(f"Error: {err}", file=sys.stderr)

    for view_name, img_path in result.images.items():
        print(f"  {view_name}: {img_path}")
    if rep is not None:
        print("Report:")
        for line in render_lines(rep):
            print(line, file=sys.stderr if line.lstrip().startswith("warning:") else sys.stdout)
    else:
        for key, value in result.metadata.items():
            if key != "build_warnings":                      # printed above, as warnings
                print(f"  {key}: {value}")

    if result.success:
        print(f"\nRendered {len(result.images)} view(s) in {result.render_time_ms:.0f}ms")
    else:
        sys.exit(1)


def _apart(metadata) -> str:
    """", 6 separate solids" for a part that is not in one piece: a hole wider than its plate cuts it, and nothing
    else of an export shows that."""
    solids = (metadata.get("counts") or {}).get("solids")
    return f", {solids} separate solids" if solids and solids > 1 else ""


#: What a file's extension says it holds, for the kinds an engine may write and those a CAD tool may ask for.
CAD_FILE_FORMATS = {".stl": "stl", ".step": "step", ".stp": "step", ".3mf": "3mf", ".off": "off", ".amf": "amf", ".svg": "svg",
                    ".obj": "obj", ".ply": "ply", ".iges": "iges", ".igs": "iges", ".brep": "brep", ".glb": "glb",
                    ".gltf": "gltf", ".dxf": "dxf"}


def cmd_export(args):
    """Export a CAD source file to a geometry file (STL by default)."""
    from maceff_agentcad.config import ProjectConfig

    source = Path(args.source_file)
    if not source.exists():
        print(f"Error: File not found: {source}", file=sys.stderr)
        sys.exit(1)

    cfg = ProjectConfig.discover(source.parent)
    engine = _engine_for_source(args, cfg, source)
    asked = args.format.lower() if args.format else None
    named = CAD_FILE_FORMATS.get(Path(args.output).suffix.lower()) if args.output else None
    if asked and named and asked != named:
        print(f"Error: --format {asked}, but -o {args.output} names a {named} file; nothing was written. Fix: leave out "
              f"one of the two", file=sys.stderr)
        sys.exit(2)
    fmt = asked or named or "stl"
    output = Path(args.output) if args.output else source.with_suffix(f".{fmt}")
    if output.is_dir() or (args.output or "").endswith(("/", os.sep)):
        output = output / f"{source.stem}.{fmt}"
    elif not named and output.suffix.lower() != f".{fmt}":     # `-o plate` or `-o plate.v2` names the file
        output = output.with_name(output.name + f".{fmt}")

    defines = _parse_defines(args.define) if args.define else {}
    if fmt not in engine.supported_export_formats:
        given = f"--format {fmt}" if asked else f"-o {args.output}"
        print(f"Error: {given}: {engine.name} exports {', '.join(engine.supported_export_formats)}",
              file=sys.stderr)
        sys.exit(2)
    _check_source(engine, source, args, defines)
    _apply_exact(engine, args)
    knob = (getattr(args, "variants", None) or "").partition("=")[0].strip()
    if knob:
        _check_source(engine, source, args, {knob: ""}, flag="--variants")
    if getattr(args, "variants", None):
        # One knob, several values, one file each with the value in its name:
        # a print plate that measures the material's clearance tax in one go.
        knob, _, values = args.variants.partition("=")
        values = [v for v in values.split(",") if v]
        if not knob or not values:
            print("Error: --variants expects KNOB=v1,v2,...", file=sys.stderr)
            sys.exit(2)
        failed = False
        for value in values:
            per = dict(defines); per[knob] = value
            out = output.with_name(f"{output.stem}_{knob}-{value.replace('.', 'p')}{output.suffix}")
            result = engine.export(source, out, fmt=fmt, defines=per)
            for warn in result.warnings:
                print(f"Warning: {warn}", file=sys.stderr)
            if result.success:
                vol = result.metadata.get("volume")
                print(f"Exported: {result.output_path} ({knob}={value}" + (f", volume {vol:.4g}" if vol else "")
                      + _apart(result.metadata) + ")")
            else:
                failed = True
                for err in result.errors:
                    print(f"Error ({knob}={value}): {err}", file=sys.stderr)
        if failed:
            sys.exit(1)
        return
    result = engine.export(source, output, fmt=fmt, defines=defines or None)
    for warn in result.warnings:
        print(f"Warning: {warn}", file=sys.stderr)
    if result.success:
        facets = f", {result.facet_count} facets" if result.facet_count else ""
        if (result.metadata.get("surface") or {}).get("exact"):
            facets += ", exact faces"
        facets += _apart(result.metadata)
        print(f"Exported: {result.output_path} ({fmt}{facets}, {result.render_time_ms:.0f}ms)")
    else:
        for err in result.errors:
            print(f"Error: {err}", file=sys.stderr)
        sys.exit(1)


def cmd_info(args):
    """Show engine and environment info."""
    from maceff_agentcad.engines import list_engines, get_engine

    print(f"maceff-agentcad v{__version__}")
    print(f"Registered engines: {list_engines()}")
    for name in list_engines():
        eng = get_engine(name)
        if eng.available():
            status = f"available (version {eng.version() or 'unknown'})"
        else:
            status = "not found"
        formats = ", ".join(eng.supported_export_formats)
        print(f"  {name}: {eng.name} - {status}; sources {eng.file_extension}; exports {formats}")
    print(f"\nCamera presets: {list(STANDARD_PRESETS.keys())}")


def cmd_new_project(args):
    """Create a new design project folder structure with maceff-agentcad.toml."""
    from maceff_agentcad.output import DesignProject
    from maceff_agentcad.config import OutputConfig, default_designs_dir, generate_config_template, require_folder, CONFIG_FILENAME

    if args.name in ("", ".", "..") or Path(args.name).name != args.name:
        print(f"Error: {args.name!r} is not a project name: give one folder name, and -b BASE_DIR for another place",
              file=sys.stderr)
        return 2
    from maceff_agentcad.engines import list_engines
    if args.engine and args.engine not in list_engines():
        print(f"Error: no engine {args.engine!r}: -e takes {', '.join(sorted(list_engines()))}", file=sys.stderr)
        return 2
    config = OutputConfig()
    if args.base_dir:
        config.base_dir = args.base_dir
    else:                               # where its name will be looked up
        config.base_dir, config.sub_dir = str(default_designs_dir()), "."
        require_folder(Path(config.base_dir))

    project = DesignProject(args.name, config)
    path = project.setup()

    # Generate maceff-agentcad.toml inside the project
    engine_name = args.engine or "openscad"
    config_path = path / CONFIG_FILENAME
    if config_path.exists():
        from maceff_agentcad.config import ProjectConfig
        has = ProjectConfig.load(config_path).engine
        print(f"{path} is a project already (engine: {has}); its files are as they were")
        if args.engine != has or args.description or args.base_dir:
            print(f"maceff_agentcad: to change what it declares, edit {config_path}", file=sys.stderr)
        return
    else:
        desc = args.description if args.description else ""
        whole.write_text(config_path, generate_config_template(args.name, desc, engine_name))

    from maceff_agentcad.engines import engine_extensions
    ext = engine_extensions().get(engine_name, "")
    print(f"Created project: {path}")
    print(f"  maceff-agentcad.toml - project config (engine: {engine_name})")
    print(f"  source/       - {ext or 'engine'} source files")
    print(f"  renders/      - multi-view PNGs")
    print(f"  exports/      - geometry exports (STL, ...)")
    known_as = shlex.quote(str(path) if args.base_dir else args.name)
    print(f"Next: write the part in source/, then `maceff_agentcad session start {known_as}` and "
          f"`maceff_agentcad session iterate {known_as} SOURCE`")


def cmd_projects(args):
    """List all maceff-agentcad projects."""
    from maceff_agentcad.config import DESIGNS_ENV, default_designs_dir, list_projects

    where = default_designs_dir()
    projects = list_projects(where)
    if not projects:
        print(f"No maceff-agentcad projects in {where} ({DESIGNS_ENV}, or designs_dir in the user config.toml, moves it).")
        return

    print(f"Projects in {where}:")
    print(f"{'Project':<30} {'Engine':<12} {'Description'}")
    print("-" * 70)
    for cfg in projects:
        label = cfg.name or cfg.project_dir.name
        if label != cfg.project_dir.name:           # a copied or renamed folder; commands take the folder's name
            label = f"{cfg.project_dir.name} ({label})"
        if cfg.parent_name:
            label = f"  \u2514 {label}"
        print(f"{label:<30} {cfg.engine:<12} "
              f"{cfg.description if len(cfg.description) <= 40 else cfg.description[:37].rstrip() + '...'}")


def cmd_status(args):
    """Show project status."""
    from maceff_agentcad.engines import all_export_formats

    cfg, project_path, _ = _resolve_project(args.project)
    print(cfg.show())

    # File counts
    source_dir = project_path / "source"
    renders_dir = project_path / "renders"
    exports_dir = project_path / "exports"
    print(f"\nFiles:")
    if source_dir.exists():
        sources = list(source_dir.glob("*.*"))
        print(f"  source/  : {len(sources)} files")
    if renders_dir.exists():
        renders = list(renders_dir.glob("*.png"))
        print(f"  renders/ : {len(renders)} PNGs")
    if exports_dir.exists():
        counts = {fmt: len(list(exports_dir.glob(f"*.{fmt}"))) for fmt in ["stl", *all_export_formats()]}
        print("  exports/ : " + ", ".join([f"{n} {fmt.upper()}s" for fmt, n in counts.items() if n or fmt == "stl"]
                                          + [f"{len(list(exports_dir.glob('*.json')))} manifests"]))
    if (project_path / "index.html").exists():
        print(f"  index.html : present")


def cmd_open(args):
    """Print project path for shell integration."""
    project_path = _project_path(args.project)
    if not project_path.is_dir():               # a path that isn't there would send the shell nowhere
        print(f"Error: project not found: {args.project} (no folder {project_path})", file=sys.stderr)
        sys.exit(1)
    print(project_path)


def cmd_config_init(args):
    """Create maceff-agentcad.toml in current directory."""
    from maceff_agentcad.config import generate_config_template, CONFIG_FILENAME

    path = Path.cwd() / CONFIG_FILENAME
    if path.exists() and not args.force:
        print(f"{CONFIG_FILENAME} already exists. Use --force to overwrite.")
        sys.exit(1)

    name = args.name or Path.cwd().name
    whole.write_text(path, generate_config_template(name, args.description or ""))
    print(f"Created {path}")


def cmd_config_show(args):
    """Show resolved project config."""
    from maceff_agentcad.config import ProjectConfig

    cfg = ProjectConfig.discover()
    if cfg:
        print(cfg.show())
    else:
        print("Error: no maceff-agentcad.toml found in the current directory or its parents.", file=sys.stderr)
        sys.exit(1)


def _project_path(project_arg, here="."):
    """Where a project named on the command line is: under the designs folder, at that path, or a part subproject of
    any design there. BadValue when two designs have a part of that name: a copied assembly has all of its original's,
    and the first found would be the wrong one half the time. A path that doesn't exist when there is none. One that starts with ``.`` or ``..`` is from here,
    never from the designs folder. ``here`` is the folder the command runs in, when it isn't this process's."""
    from maceff_agentcad.config import CONFIG_FILENAME, _find_or_warn, default_designs_dir

    if project_arg.split("/")[0] in (".", ".."):
        return Path(here, project_arg).resolve()
    designs = default_designs_dir()
    for path in (designs / project_arg, Path(here, project_arg)):
        if path.exists():
            return path
    found = []
    for parent in sorted(designs.iterdir()) if designs.is_dir() else []:
        parent_cfg = _find_or_warn(parent) if parent.is_dir() else None         # another design's mistake is no error here
        for pattern in parent_cfg.parts if parent_cfg else []:
            for folder in sorted(parent.glob(pattern)):
                if folder.name == project_arg and (folder / CONFIG_FILENAME).is_file() and not any(folder.samefile(f) for f in found):
                    found.append(folder)
    if len(found) > 1:
        from maceff_agentcad.params import BadValue
        raise BadValue(f"{len(found)} designs have a part {project_arg}: give its folder, "
                       + " or ".join(shlex.quote(str(folder)) for folder in found))
    return found[0] if found else designs / project_arg


def _here_or_project(arg) -> Path:
    """The file or folder at that path, else the project of that name."""
    return Path(arg) if Path(arg).exists() else _project_path(arg)


def _resolve_project(project_arg):
    """Resolve project name/path -> (ProjectConfig, project_dir, project_name).

    Returns (cfg, project_dir, project_name). Exits if project not found.
    """
    from maceff_agentcad.config import find_project

    project_path = _project_path(project_arg)
    if not project_path.exists():
        print(f"Error: project not found: {project_arg}", file=sys.stderr)
        sys.exit(1)

    cfg = find_project(project_path)
    if cfg is None:
        print(f"Error: no maceff-agentcad.toml in {project_path}. "
              f"Run `maceff_agentcad config-init` inside the project folder.", file=sys.stderr)
        sys.exit(1)
    return cfg, project_path, project_path.name


SESSION_WAIT = 600.0        # seconds a session command waits for another one on the same project


def _one_at_a_time(command):
    """Session commands on one project take turns, from reading the record to writing it: two iterations at once
    took the same number, and the record kept the measurements of one beside the source of the other."""
    @functools.wraps(command)
    def turn(args):
        from maceff_agentcad.targets.stamp import Busy, locked

        cfg, _, name = _resolve_project(args.project)
        try:
            with locked(cfg.output.designs_dir / name / "_work", wait=SESSION_WAIT, say=lambda _: print(
                    f"maceff_agentcad: another session command is running on {name}; waiting for it", file=sys.stderr)):
                return command(args)
        except Busy:
            print(f"Error: another session command has been running on {name} for {SESSION_WAIT:g} s", file=sys.stderr)
            sys.exit(1)
    return turn


@_one_at_a_time
def cmd_session_start(args):
    """Start a new design session."""
    from maceff_agentcad.session import DesignSession

    cfg, project_dir, project_name = _resolve_project(args.project)
    engine = _engine_for(args.engine, cfg)
    if not engine.available():
        print(f"Error: engine '{engine.name}' is not available.", file=sys.stderr)
        sys.exit(1)

    if args.max_iter < 1:
        print(f"Error: --max-iter {args.max_iter}: a session holds at least 1 iteration", file=sys.stderr)
        sys.exit(2)
    session = DesignSession(
        name=project_name,
        engine=engine,
        config=cfg,
        max_iterations=args.max_iter,
        defines=_parse_defines(args.define) if args.define else None,
    )

    # An existing record is never overwritten. Without --force an active
    # session refuses the start; with it the record and its working files
    # move to _work/archive_<stamp>/ (or are discarded with --no-archive).
    if session.state_file.exists():
        try:
            prior = json.loads(session.state_file.read_text(encoding="utf-8"))
            if not isinstance(prior, dict) or not isinstance(prior.get("iterations", []), list):
                raise ValueError("it holds no session")
        except (OSError, ValueError) as e:
            print(f"Warning: existing session state unreadable: {e}", file=sys.stderr)
            prior = {}
        active = not prior.get("finalized", False) and prior.get("iterations")
        if active and not args.force:
            print(f"Error: active session exists at {session.state_file} "
                  f"with {len(prior['iterations'])} iteration(s). "
                  f"Use --force to archive it and start over, `maceff_agentcad session finalize` "
                  f"to close it, or `maceff_agentcad session reopen` to continue it.",
                  file=sys.stderr)
            sys.exit(1)
        if args.force and getattr(args, "no_archive", False):
            print(f"Warning: --no-archive: discarding the previous session record at {session.state_file}",
                  file=sys.stderr)
            session.state_file.unlink()
        else:
            archive = DesignSession.archive_previous(
                project_name, config=cfg,
                reason=f"session start{' --force' if args.force else ''} with {len(prior.get('iterations', []))} prior iteration(s)",
            )
            if archive:
                print(f"  Archived previous session to {archive}")

    elif args.force:
        print(f"maceff_agentcad: --force ignored: there is no session at {session.state_file} to overwrite",
              file=sys.stderr)

    state_path = session.save_state()
    print(f"Session started for project '{project_name}' (engine: {engine.name})")
    print(f"  Project dir: {project_dir}")
    print(f"  State file:  {state_path}")
    print(f"  Max iter:    {session.max_iterations}")


@_one_at_a_time
def cmd_session_iterate(args):
    """Add an iteration to the active session."""
    from maceff_agentcad.session import DesignSession
    from maceff_agentcad.textfile import read_utf8

    cfg, project_dir, project_name = _resolve_project(args.project)
    engine = _engine_for(None, cfg)

    try:
        session = DesignSession.load_state(project_name, engine=engine, config=cfg)
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    source = Path(args.source_file)
    if not source.is_file():
        print(f"Error: {source} is a folder: name the program in it" if source.is_dir() else
              f"Error: source file not found: {source}", file=sys.stderr)
        sys.exit(1)

    code = read_utf8(source)
    defines = _parse_defines(args.define) if getattr(args, "define", None) else None
    _check_source(engine, source, args, defines, cfg=cfg)
    missed = []
    if getattr(args, "all", False):
        try:
            session.check_takes_another()                   # before the parts get an iteration this one would lack
        except RuntimeError as e:
            print(f"Error: {e}", file=sys.stderr)
            sys.exit(1)
        missed = _iterate_parts(cfg, source, code, args)
    try:
        it = session.iterate(code, defines=defines,
                             origin=source)
    except RuntimeError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    session.save_state()
    print(f"Iteration v{it.number} recorded")
    if it.modules:
        print(f"  Copied with it: {', '.join(it.modules)}")
    if it.render_result:
        shown = it.report.warnings if it.report and it.render_result.success else []
        for warn in it.render_result.warnings:
            if warn not in shown:                            # the report says it below
                print(f"  Warning: {warn}", file=sys.stderr)
    if it.render_result and it.render_result.success:
        print(f"  Rendered {len(it.image_paths)} view(s) in {it.render_result.render_time_ms:.0f}ms")
        for view, path in it.image_paths.items():
            print(f"    {view}: {path}")
        if it.report:
            from maceff_agentcad.report import render_lines
            before = session.compared_with(it.number)
            print(f"  Report v{it.number}" + (f" vs v{before.number}" if before else "") + ":")
            for line in render_lines(it.report, indent="    "):
                print(line, file=sys.stderr if line.lstrip().startswith("warning:") else sys.stdout)
    else:
        errors = it.render_result.errors if it.render_result else ["no render result"]
        for err in errors:
            print(f"  Render error: {err}", file=sys.stderr)
    if missed:
        print(f"iterate: no new iteration of {', '.join(missed)}", file=sys.stderr)
    if missed or not (it.render_result and it.render_result.success):
        sys.exit(1)


def _iterate_parts(cfg, source, code, args):
    """Run the iteration in every declared part subproject with the same source. Returns the parts that have no
    sound new iteration."""
    from maceff_agentcad.session import DesignSession
    from maceff_agentcad.report import render_lines

    parts = cfg.part_projects()
    if not parts:
        print("Warning: --all given but the project declares no parts ([project] parts = [...])", file=sys.stderr)
        return []
    missed = []
    defines = _parse_defines(args.define) if getattr(args, "define", None) else None
    for folder, part_cfg in parts:
        engine = _engine_for(None, part_cfg)
        by_name = "part" in (engine.parameters(source) or ()) and "part" not in (defines or {})
        try:
            part_session = DesignSession.load_state(folder.name, engine=engine, config=part_cfg)
        except FileNotFoundError:
            missed.append(folder.name)
            start = ["maceff_agentcad", "session", "start", str(folder)] + (["-D", f"part={folder.name}"] if by_name else [])
            print(f"  part {folder.name}: skipped, it has no session. Start it: {shlex.join(start)}", file=sys.stderr)
            continue
        except ValueError as e:
            missed.append(folder.name)
            print(f"  part {folder.name}: skipped ({e})", file=sys.stderr)
            continue
        if by_name and "part" not in part_session.defines:
            print(f"  part {folder.name}: Warning: {source.name} builds one part or another by its parameter `part`, and "
                  f"this session sets none, so this is what it builds without. Start it again with "
                  f"-D part={folder.name} (--force) if it should be that part", file=sys.stderr)
        if part_session._finalized:
            # the parent is being iterated, so its parts continue too
            part_session.reopen()
        try:
            it = part_session.iterate(code, defines=defines, origin=source)
        except RuntimeError as e:
            missed.append(folder.name)
            print(f"  part {folder.name}: {e}", file=sys.stderr)
            continue
        part_session.save_state()
        ok = it.render_result is not None and it.render_result.success
        if not ok:
            missed.append(folder.name)
            for err in it.render_result.errors if it.render_result else ["no render result"]:
                print(f"  part {folder.name}: Render error: {err}", file=sys.stderr)
        line = f"  part {folder.name}: v{it.number} {'rendered' if ok else 'FAILED'}"
        if it.report:
            counts = it.metadata.get("counts") or {}
            line += f"; volume {it.metadata.get('volume', 'n/a')}, solids {counts.get('solids', 'n/a')}"
        print(line)
        shown = it.report.warnings if it.report else []
        for w in it.render_result.warnings if it.render_result else []:
            if w not in shown:
                print(f"    warning: {w}", file=sys.stderr)
        if it.report:
            for w in it.report.warnings:
                print(f"    warning: {w}", file=sys.stderr)
    return missed


@_one_at_a_time
def cmd_session_reopen(args):
    """Continue a finalized session."""
    from maceff_agentcad.session import DesignSession

    cfg, _, project_name = _resolve_project(args.project)
    engine = _engine_for(None, cfg)
    try:
        session = DesignSession.load_state(project_name, engine=engine, config=cfg)
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    if not session._finalized:
        print(f"Session for '{project_name}' is already open ({session.iteration_count} iteration(s)).")
        return
    session.reopen()
    session.save_state()
    print(f"Session reopened for '{project_name}'; the next iteration is v{session.iteration_count + 1}.")


@_one_at_a_time
def cmd_session_tag(args):
    """Freeze the latest iteration under tags/<name>/ for a review round."""
    from maceff_agentcad.session import DesignSession

    cfg, _, project_name = _resolve_project(args.project)
    engine = _engine_for(None, cfg)
    try:
        session = DesignSession.load_state(project_name, engine=engine, config=cfg)
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    try:
        dest = session.tag(args.tag, note=args.note)
    except (RuntimeError, ValueError, FileExistsError) as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    session.save_state()
    print(f"Tagged v{session.current.number} as '{args.tag}': {dest}")


@_one_at_a_time
def cmd_session_note(args):
    """Add an analysis note to the current iteration."""
    from maceff_agentcad.session import DesignSession

    cfg, _, project_name = _resolve_project(args.project)
    engine = _engine_for(None, cfg)
    try:
        session = DesignSession.load_state(project_name, engine=engine, config=cfg)
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    try:
        session.note(args.text)
    except RuntimeError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    session.save_state()
    print(f"Note added to v{session.current.number}: {args.text}")


@_one_at_a_time
def cmd_session_finalize(args):
    """Finalize the session: STL exports, HTML viewer, print manifest."""
    from maceff_agentcad.session import DesignSession

    cfg, _, project_name = _resolve_project(args.project)
    engine = _engine_for(None, cfg)
    try:
        session = DesignSession.load_state(project_name, engine=engine, config=cfg)
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    failed = []          # parts (and the project) that a QC gate held back or that could not be finalized
    if getattr(args, "all", False) and not cfg.part_projects():
        print("Warning: --all given but the project declares no parts ([project] parts = [...])", file=sys.stderr)
    if getattr(args, "all", False):
        gathered = []
        for folder, part_cfg in cfg.part_projects():
            part_engine = _engine_for(None, part_cfg)
            try:
                part_session = DesignSession.load_state(folder.name, engine=part_engine, config=part_cfg)
                part_html = part_session.finalize(export_all=getattr(args, "export_all", False))
                part_session.save_state()
                if part_session.qc_failed or part_session.unbuilt:
                    failed.append(folder.name)
                    print(f"  part {folder.name}: {part_session.project.banner}", file=sys.stderr)
                if part_session.unbuilt:
                    continue
                print(f"  part {folder.name}: finalized ({part_session.iteration_count} iteration(s)) {part_html}")
                latest = part_session.project.variants[0] if part_session.project.variants else None
                if latest is not None and latest.stl_path and latest.stl_path.exists():
                    gathered.append((folder.name, latest.stl_path, part_cfg.quantity))
            except FileNotFoundError:
                failed.append(folder.name)
                print(f"  part {folder.name}: it has no session. Start it: "
                      f"{shlex.join(['maceff_agentcad', 'session', 'start', str(folder)])}, then iterate", file=sys.stderr)
            except (ValueError, RuntimeError) as e:
                failed.append(folder.name)
                print(f"  part {folder.name}: {e}", file=sys.stderr)
        session.part_meshes = gathered
        if gathered:
            print(f"  assembly viewer: {len(gathered)} part mesh(es) gathered")

    already = session._finalized
    try:
        html_path = session.finalize(export_all=getattr(args, "export_all", False), findings_shown=True)
    except RuntimeError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    session.save_state()
    if session.unbuilt:
        n = session.iterations[-1].number
        again = session.unbuilt[0] == "could not be measured"
        good = next((it for it in reversed(session.iterations) if not (it.failed or it.no_part or it.unmeasured)), None)
        print(f"Error: v{n}, the latest iteration, {session.unbuilt[0]}, so there is no part to finalize: {session.unbuilt[1]}", file=sys.stderr)
        print(("  Finalize again to try the export once more, or iterate." if again else "  Iterate again, then finalize.")
              + (f" To go back to v{good.number}: maceff_agentcad session iterate "
              + shlex.join([str(args.project), str(good.source_path)] + [w for k, v in (good.defines or {}).items()
                                                                         for w in ("-D", f"{k}={v}")]) if good else ""),
              file=sys.stderr)
        print(f"  HTML viewer: {html_path}")
        if failed:
            print(f"finalize: held back or failed: {', '.join(failed)}", file=sys.stderr)
        return 1
    if session.qc_failed:
        print("Session held by the QC gate: viewer written, no print manifest, not marked finalized.")
    else:
        print("Session finalized." + (" (again: variants rebuilt" + ("" if session.exports_rewritten else ", existing exports reused") + ")"
                                     if already else ""))
    # an assembly's newest variant shows its parts' meshes, and the first of those is no export of the assembly
    latest = session.project.exports_dir / f"{session.name}_v{session.iterations[-1].number}.stl"
    if latest.is_file():
        print(f"  Export:      {latest}")
    print(f"  HTML viewer: {html_path}")
    print(f"  Iterations:  {session.iteration_count}")
    if session.exports_rewritten:
        print(f"  {session.exports_rewritten} existing export(s) written again: the session holds no record of the "
              "frame their meshes were written in, and QC must read the mesh by the export that wrote it")
    if getattr(args, "export_all", False):
        if session.exports_made_again:
            print(f"  --export-all: {session.exports_made_again} existing export(s) made again")
        else:
            print("maceff_agentcad: --export-all ignored: no iteration had an export to reuse", file=sys.stderr)
    if session.partless:
        print(f"  {', '.join(f'v{n}' for n in session.partless)} left no part: no mesh in the viewer")
    if session.exports_unwritten:
        print(f"  {session.exports_unwritten} export(s) could not be written; an old file of the same program stays, "
              "another program's is renamed *.stl.old",
              file=sys.stderr)
    if session.qc_report is not None:
        if session.qc_report.get("not_judged"):
            print(f"  QC {session.qc_report['not_judged']}", file=sys.stderr)
        for f in session.qc_report["findings"]:
            print(f"  QC {f['severity']}: {f['sentence']}")
    if session.qc_failed:
        failed.append(session.name)
        print(f"  {session.project.banner}", file=sys.stderr)
    own = Path(cfg.project_dir).resolve() if cfg.project_dir else None
    before = {folder: _manifests(folder) for folder in [own, *(Path(f).resolve() for f, _ in cfg.part_projects())] if folder}
    _finalize_fits(cfg, session)
    for folder in [f for f, held in before.items() if _manifests(f) != held]:      # their pages are older than the fits
        if folder == own and session.project.banner:                              # held: the manifest is an older version's
            continue
        if folder == own:
            from maceff_agentcad.manifest import PrintManifest
            session.project._manifest = PrintManifest.load(session.project.exports_dir / f"{session.name}.print.json")
            session.project.generate_viewer()
        else:
            from maceff_agentcad.viewer import refresh
            refresh(folder)
    if failed:
        print(f"finalize: held back or failed: {', '.join(failed)}", file=sys.stderr)
        return 1


def _manifests(folder: Path) -> dict:
    """What a project's print manifests hold, to see whether a fit changed them."""
    return {p.name: p.read_bytes() for p in Path(folder).glob("exports/*.print.json")}


def _finalize_fits(cfg, session):
    """Fit every mate the project declares and record each fit in both parts' manifests."""
    from maceff_agentcad import fit as fitmod
    from maceff_agentcad import mates
    from maceff_agentcad.session import DesignSession

    project_dir = cfg.project_dir
    try:
        declared = mates.load_all(project_dir) if project_dir else {}
    except mates.MateError as e:
        print(f"  Mates: not read ({e})", file=sys.stderr)
        return
    for name, count in fitmod.forget_fits(project_dir, set(declared), [folder for folder, _ in cfg.part_projects()]).items():
        print(f"  Mates:       {name} is declared no more: its record is gone from {count} manifest(s)")
    if not declared:
        return

    def latest(sess, folder):
        it = sess.iterations[-1]
        origins.update(it.origins() or {})
        return (Path(it.source_path), dict(it.defines or sess.defines or {}), Path(folder))

    origins = {}                 # the copies kept in _work -> the files they were read from
    sources = {session.name: latest(session, project_dir)}
    parts = cfg.part_projects()
    for folder, part_cfg in parts:
        try:
            part_session = DesignSession.load_state(folder.name, engine=_engine_for(None, part_cfg), config=part_cfg)
        except (FileNotFoundError, ValueError, RuntimeError):
            continue
        if part_session.iterations:
            sources[folder.name] = latest(part_session, folder)
    print(f"  Mates:       {len(declared)} declared")
    for r in fitmod.declared_fits(project_dir, session.name, sources, assembly=bool(parts), origins=origins):
        if "skipped" in r:
            print(f"    {r['mate']}: not fitted ({r['skipped']})")
            continue
        rec = r["record"]
        line = (f"    {r['mate']} ({r['pair'][0]} / {r['pair'][1]}): {rec['verdict'].upper()}; interference "
                f"{rec['interference_mm3']:.4g} mm^3, clearance {rec['clearance_mm']:.4g} mm")
        for v in (rec.get("verdicts") or {}).values():
            if "min_mm" in v:
                line += f", window {v['min_mm']:.3g} mm against {v['nominal_mm']:.3g} +/- {v['tol_mm']:.3g}"
        for v in (rec.get("screws") or {}).values():
            from maceff_agentcad.screws import judged
            line += f", {judged(v)}"
        print(line + f"; {rec.get('contact_regions', 0)} contact region(s)")
        for note in rec.get("pose", {}).get("notes") or []:
            print(f"      pose: {note}")
        print(f"      recorded in {len(r['written'])} manifest(s)")


def cmd_session_status(args):
    """Show current session state."""
    from maceff_agentcad.session import DesignSession

    cfg, _, project_name = _resolve_project(args.project)
    engine = _engine_for(None, cfg)
    try:
        session = DesignSession.load_state(project_name, engine=engine, config=cfg)
    except FileNotFoundError:
        print(f"No active session in project '{project_name}'.")
        print(f"Start one with: maceff_agentcad session start {project_name}")
        sys.exit(1)
    print(session.summary())


def cmd_viewer(args):
    """Regenerate the HTML viewer for a project from files on disk."""
    from maceff_agentcad.viewer import regenerate_from_project_dir

    cfg, project_dir, _ = _resolve_project(args.project)
    if getattr(args, "title", None) and not getattr(args, "artifact", None):
        print("maceff_agentcad: --title ignored: it names the page --artifact writes", file=sys.stderr)
    if getattr(args, "tag", None):
        tag_dir = project_dir / "tags" / args.tag
        if not (tag_dir / "TAG.json").exists():
            print(f"Error: no tag '{args.tag}' under {project_dir / 'tags'}", file=sys.stderr)
            sys.exit(1)
        project_dir = tag_dir
    try:
        html_path = regenerate_from_project_dir(project_dir, cfg=cfg,
                                                artifact_dir=Path(args.artifact) if getattr(args, "artifact", None) else None,
                                                title=getattr(args, "title", None))
    except RuntimeError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    if getattr(args, "artifact", None):
        print(f"Artifact fragment: {html_path} (files map: {html_path.parent / 'files.json'})")
    else:
        print(f"Regenerated: {html_path}")


def _windows_arg(items, corners="x0,y0,x1,y1"):
    """``--window NAME=...``: name -> the two corners."""
    from maceff_agentcad.params import BadValue, box, numbers
    out = {}
    for item in items or []:
        name, _, nums = item.partition("=")
        said = f"--window {item!r}"
        if not name.strip() or not nums:
            raise BadValue(f"{said}: expected NAME={corners}")
        if name in out:
            raise BadValue(f"{said}: there is a window {name} already; give each its own name")
        out[name] = box(numbers(nums, corners.count(",") + 1, f"{said}: expected NAME={corners}"), said)
    return out


def _loop_line(i, L):
    kinds = {}
    for e in L["edges"]:
        kinds[e["type"]] = kinds.get(e["type"], 0) + 1
    desc = ", ".join(f"{n} {k}" for k, n in sorted(kinds.items()))
    fit = f"; fits a circle r {L['fit']['radius']:.4g} (rms {L['fit']['rms']:.2g})" if L.get("fit") else ""
    return f"  loop {i + 1}: length {L['length']:.4g}, {desc}{fit}"


def _recovery(args):
    """The arc recovery a section command asked for: (want_arcs, chain_n, tols, min_len); tols and min_len
    are None when neither --arcs nor --chain is given."""
    chain_n = getattr(args, "chain", None)
    want_arcs = getattr(args, "arcs", False)
    if not (want_arcs or chain_n is not None):
        return want_arcs, chain_n, None, None
    from maceff_agentcad import curves
    from maceff_agentcad.params import BadValue
    for name in ("min_len", "fit_tol", "tangent_tol"):
        value = getattr(args, name)
        if value is not None and value < 0:
            raise BadValue(f"--{name.replace('_', '-')} {value:g}: a distance is 0 mm or more")
    tols = {k: v for k, v in (("fit_tol", args.fit_tol), ("tangent_tol", args.tangent_tol)) if v is not None}
    return want_arcs, chain_n, tols, (args.min_len if args.min_len is not None else curves.MIN_LEN)


def _write_chain(loops, spec, coord, n_planes, chain_n, min_len):
    """Loop ``chain_n`` of a plane as a literal on stdout (the summary on stderr): 1 when an edge could not be
    drawn, else 0. Exits 2 when the plane has no such loop."""
    import re
    from maceff_agentcad import curves
    if not 1 <= chain_n <= len(loops):
        print(f"Error: {spec} has {len(loops)} loop(s); there is no loop {chain_n}", file=sys.stderr)
        sys.exit(2)
    name = "LOOP" if n_planes == 1 else "LOOP_" + re.sub(r"[^A-Za-z0-9]+", "_", spec).strip("_").upper()
    result = curves.chain_literal(loops[chain_n - 1]["arcs"], name=name, min_len=min_len,
                                  header=f"loop {chain_n} of {spec} (at {coord:.4g})")
    sys.stdout.write(result["text"])
    for line in curves.chain_notes(result):
        print(line, file=sys.stderr)
    loops[chain_n - 1]["chain"] = {"name": name, "literal": result["text"], "complete": result["complete"],
                                   "slivers": result["slivers"], "min_len": result["min_len"]}
    return 0 if result["complete"] else 1                  # an edge was reported, not drawn: the chain has a gap


def _probe_section_mesh(args, source):
    """Section loops of an STL: polylines from triangle-plane intersection, with radial and axial extents."""
    from maceff_agentcad import meshprobe, probe

    if args.define:
        print("maceff_agentcad probe: -D ignored: a mesh has no parameters", file=sys.stderr)
    center = None
    if args.axis_center:
        try:
            center = [float(v) for v in args.axis_center.split(",")]
        except ValueError:
            center = []
        if len(center) != 2:
            print(f"Error: --axis-center {args.axis_center!r}: expected two numbers A,B (the coordinates across the axis, "
                  f"in x, y, z order)", file=sys.stderr)
            sys.exit(2)
    want_arcs, chain_n, tols, min_len = _recovery(args)
    out = sys.stderr if chain_n is not None else sys.stdout        # with --chain, stdout carries only the literal
    mesh = meshprobe.load_mesh(source)
    data = {"source": str(source), "kind": "mesh",
            "note": "loops are polylines from triangle-plane intersection: the tessellation's section, not exact edges",
            "planes": []}
    print(f"{source}: mesh, {mesh.n_triangles} triangles; {data['note']}", file=out)
    planes = args.planes or ["z=mid"]
    status = 0
    for spec in planes:
        rec = probe.mesh_section_plane(mesh, spec, axis=args.axis, center=center, max_loops=args.max_loops)
        total, loops = rec["n_loops"], rec["loops"]
        if tols is not None:
            from maceff_agentcad import curves
            for L in loops:
                L["arcs"] = curves.recover_loop(L, spec, **tols)
        print(f"{spec} (at {rec['coordinate']:.4g}): {total} loop(s)" + (f", {len(loops)} kept" if len(loops) != total else ""),
              file=out)
        ex = rec["extents"]
        if ex:
            print(f"  extents about axis {ex['axis']} through ({ex['center'][0]:.4g}, {ex['center'][1]:.4g}): "
                  f"radial {ex['radial'][0]:.4g} .. {ex['radial'][1]:.4g}, axial {ex['axial'][0]:.4g} .. {ex['axial'][1]:.4g}",
                  file=out)
        for i, L in enumerate(loops[: args.show]):
            x = L["extents"]
            print(_loop_line(i, L) + ("" if L["closed"] else "; open chain")
                  + f"; radial {x['radial'][0]:.4g} .. {x['radial'][1]:.4g}, axial {x['axial'][0]:.4g} .. {x['axial'][1]:.4g}",
                  file=out)
            if want_arcs:
                from maceff_agentcad import curves
                for line in curves.render_arcs(L["arcs"], show=args.show):
                    print(f"    {line}", file=out)
        if chain_n is not None:
            status = _write_chain(loops, spec, rec["coordinate"], len(planes), chain_n, min_len) or status
        data["planes"].append(rec)
    if args.output:
        print(f"loops.json: {probe.write_json(data, Path(args.output))}", file=out)
    return status or None


def _no_loop(spec, coord, shape) -> str:
    """Why a plane cuts no loop: a zero from the wrong place, or from a shape with no inside, says nothing of the part."""
    if not shape.solids():
        return ": the part has no solid, only surfaces, and a section is of a solid"
    axis = "xyz".index(spec.strip()[0].lower())
    box = shape.bounding_box()
    lo, hi = tuple(box.min)[axis], tuple(box.max)[axis]
    return "" if lo < coord < hi else f": the plane does not cut the part, which spans {'xyz'[axis]} {lo:.4g} to {hi:.4g}"


def cmd_probe_section(args):
    """Section loops of a shape on named planes, as loops.json; --arcs reads the lines and arcs in them, --chain N one loop as a literal.
    An STL's loops (polylines of its tessellation) are read the same way."""
    from maceff_agentcad import probe

    if Path(args.source).suffix.lower() == ".stl":
        return _probe_section_mesh(args, Path(args.source))
    for flag, value in (("--axis", args.axis), ("--axis-center", args.axis_center)):
        if value is not None:
            print(f"maceff_agentcad: {flag} ignored: it places an STL's radial and axial extents; {args.source} is read "
                  f"exactly", file=sys.stderr)
    shape = probe.load_shape(Path(args.source), defines=_parse_defines(args.define) if args.define else None)
    planes = args.planes or ["z=mid"]
    want_arcs, chain_n, tols, min_len = _recovery(args)
    recover = tols is not None
    out = sys.stderr if chain_n is not None else sys.stdout        # with --chain, stdout carries only the literal
    if recover:
        from maceff_agentcad import curves
    status = 0
    data = {"source": str(args.source), "planes": []}
    for spec in planes:
        plane, coord = probe.parse_plane(spec, shape)
        loops = probe.section_loops(shape, plane, max_loops=args.max_loops)
        for L in loops:
            L["fit"] = probe.fit_polyline_loop(L)
            if recover:
                L["arcs"] = curves.recover_loop(L, spec, **tols)
        total = loops[0]["total_on_plane"] if loops else 0
        print(f"{spec} (at {coord:.4g}): {total} loop(s)" + (f", {len(loops)} kept" if len(loops) != total else "")
              + ("" if total else _no_loop(spec, coord, shape)), file=out)
        for i, L in enumerate(loops[: args.show]):
            print(_loop_line(i, L), file=out)
            if want_arcs:
                for line in curves.render_arcs(L["arcs"], show=args.show):
                    print(f"    {line}", file=out)
        if chain_n is not None:
            status = _write_chain(loops, spec, coord, len(planes), chain_n, min_len) or status
        data["planes"].append({"plane": spec, "coordinate": coord, "n_loops": total, "loops": loops})
    if args.output:
        print(f"loops.json: {probe.write_json(data, Path(args.output))}", file=out)
    return status or None


def cmd_probe_inventory(args):
    """bbox, volume, census, holes, cylinder axes and section loops of a shape."""
    from maceff_agentcad import probe

    try:
        shape = probe.load_shape(Path(args.source), defines=_parse_defines(args.define) if args.define else None)
    except ValueError as e:            # a source that is not a program or a STEP file, an STL for one
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    inv = probe.inventory(shape, planes=args.planes or [], max_loops=args.max_loops)
    def mm(values):                                    # the kernel's noise (-1e-15) is not a place
        return [round(v, 6) + 0.0 for v in values] if values else values
    print(f"bbox_min {mm(inv.get('bbox_min'))}  bbox_size {mm(inv.get('bbox_size'))}")
    print(f"volume {inv.get('volume')}  area {inv.get('area')}  counts {inv.get('counts')}  valid {inv.get('is_valid')}")
    print(f"census {inv.get('face_census')}")
    notes = inv.get("census_notes") or []
    for note in notes:
        print(f"warning: {note}")
    lines = inv.get("hole_lines") or []
    if inv.get("holes") is None:
        print("holes: not told one by one, the part has too many faces")
    elif lines:
        print("holes and round bodies:")
        for line in lines[: args.show]:
            print(f"  {line}")
        if len(lines) > args.show:
            print(f"  and {len(lines) - args.show} more kinds (--show N)")
    elif not notes:
        print("holes and round bodies: none")
    cyl = inv.get("cylinders") or []
    if notes and not cyl:
        print("cylindrical/conical faces with axes: none readable (see the warning above)")
    else:
        print(f"{len(cyl)} cylindrical/conical face(s) with axes:")
    for c in cyl[: args.show]:
        if "axis_direction" in c:
            o, d = c["axis_origin"], c["axis_direction"]
            print(f"  {c['type']} r {c.get('radius')}: axis through ({o[0]:.4g}, {o[1]:.4g}, {o[2]:.4g}) along ({d[0]:.3g}, {d[1]:.3g}, {d[2]:.3g})")
        else:
            print(f"  {c['type']}: no axis ({c.get('axis_error')})")
    for p in inv.get("planes") or []:
        kept = len(p.get("loops") or [])
        print(f"{p['plane']}: {p['n_loops']} loop(s)" + (f", {kept} kept" if kept != p["n_loops"] else ""))
    if args.output:
        print(f"inventory.json: {probe.write_json(inv, Path(args.output))}")


def _numbers(flag, text):
    """The numbers of a comma-separated flag; ValueError names the flag and the word that isn't one."""
    out = []
    for word in text.split(","):
        try:
            value = float(word)
        except ValueError:
            value = math.nan
        if not math.isfinite(value):                     # float() reads nan and inf too
            raise ValueError(f"{flag} {text!r}: {word!r} is not a number")
        out.append(value)
    return out


def cmd_probe_draft(args):
    """Will the part leave its mold: draft per face against a pull direction, with an optional gate."""
    from maceff_agentcad import probe
    from maceff_agentcad.params import BadValue

    if args.samples < 1:
        raise BadValue(f"--samples {args.samples}: a face is measured in at least 1 place")
    try:
        shape = probe.load_shape(Path(args.source), defines=_parse_defines(args.define) if args.define else None)
    except ValueError as e:            # an STL, for one: draft is judged on exact faces
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    try:
        pull = _numbers("--pull", args.pull) if args.pull else [0.0, 0.0, 1.0]
        res = probe.draft_analysis(shape, pull=pull, samples=args.samples)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(2)
    print("\n".join(probe.render_draft(res, args.min_draft, show=12 if args.show is None else args.show)))
    if args.output:
        print(f"draft.json: {probe.write_json(res, Path(args.output))}")
    if args.min_draft is not None and probe.draft_failures(res, args.min_draft):
        sys.exit(1)


def cmd_probe_fillet(args):
    """Why a fillet fails: the selected chain on the live part at the step it is applied."""
    from maceff_agentcad import probe

    if Path(args.source).suffix.lower() != ".py":
        print(f"Error: probe fillet re-runs a build123d program up to its fillet or chamfer call; {args.source} is not "
              f"a program", file=sys.stderr)
        sys.exit(2)
    try:
        radii = _numbers("--radii", args.radii) if args.radii else None
        if radii and min(radii) <= 0:
            raise ValueError(f"--radii {args.radii}: a size is more than 0")
        if args.at not in (None, "fillet", "chamfer"):
            raise ValueError(f"--at must be fillet or chamfer, not {args.at!r}")
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(2)
    try:
        res = probe.fillet_probe(Path(args.source), at=args.at, index=args.index, radii=radii, short_mm=args.short,
                                 defines=_parse_defines(args.define) if args.define else None)
    except LookupError as e:                    # fewer calls than --index: a refusal with the count, not a crash
        hint = " (--index counts from 0; --at chooses fillet or chamfer)" if "number" in str(e) else ""
        print(f"Error: {e}{hint}", file=sys.stderr)
        sys.exit(2)
    print("\n".join(probe.render_fillet_probe(res)))
    if args.output:
        print(f"fillet.json: {probe.write_json(res, Path(args.output))}")


def cmd_gcode_decode(args):
    """A sliced file as plain G-code text (a .bgcode is decoded; a plain file passes through)."""
    from maceff_agentcad.gcode import bgcode

    if args.no_verify:
        print("warning: CRC checks skipped (--no-verify)", file=sys.stderr)
    text = _read_sliced(bgcode.gcode_text, Path(args.file), verify=not args.no_verify)
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        whole.write_text(args.output, text)
        print(f"{args.output}: {len(text.splitlines())} lines")
    else:
        sys.stdout.write(text)


def cmd_gcode_info(args):
    """The file header, the block table and the metadata of a .bgcode."""
    from maceff_agentcad.gcode import bgcode

    if args.no_verify:
        print("warning: CRC checks skipped (--no-verify)", file=sys.stderr)
    g = _read_sliced(bgcode.read, Path(args.file), verify=not args.no_verify)
    print(f"bgcode version {g.version}, checksums {'CRC32' if g.checksum_type == 1 else 'none'}, {len(g.blocks)} blocks")
    counts = {}
    for b in g.blocks:
        counts[b.name] = counts.get(b.name, 0) + 1
    print("  " + ", ".join(f"{n} x{k}" for n, k in counts.items()))
    for t in g.thumbnails():
        print(f"  thumbnail {t.format} {t.width}x{t.height} ({len(t.data)} bytes)")
    for section in ("printer_metadata", "print_metadata"):
        for k, v in g.metadata.get(section, {}).items():
            print(f"  {k} = {v}")
    print(f"  slicer settings: {len(g.metadata.get('slicer_metadata', {}))} keys (gcode check reads them)")


def cmd_gcode_thumbnails(args):
    """Write the thumbnails a .bgcode carries."""
    from maceff_agentcad.gcode import bgcode

    out = Path(args.output)
    stem = Path(args.file).stem
    written = 0
    for i, t in enumerate(_read_sliced(bgcode.read, Path(args.file)).thumbnails()):
        out.mkdir(parents=True, exist_ok=True)
        f = out / f"{stem}_{t.width}x{t.height}_{i}.{t.format}"
        whole.write_bytes(f, t.data)
        print(f)
        written += 1
    if not written:                       # the file carrying none is the finding
        print(f"{Path(args.file).name}: no thumbnails in this file (the slicer was set to write none); nothing written")


def _read_sliced(reader, path, *args, **kw):
    """``reader(path, ...)``, a file that is missing or damaged said in a line and not a traceback."""
    from maceff_agentcad.gcode.bgcode import BGCodeError
    try:
        return reader(path, *args, **kw)
    except BGCodeError:
        raise                                       # main says so, with its hints
    except (OSError, ValueError) as e:
        print(f"Error: {path}: {e}", file=sys.stderr)
        sys.exit(1)


def _sliced_text(path) -> str:
    """The G-code of a sliced file, a warning printed when the end of it is missing."""
    from maceff_agentcad.gcode import bgcode
    text = bgcode.gcode_text(path)
    _warn_cut(path, bgcode.cut_short(text))
    return text


def _warn_cut(path, cut):
    if cut:
        print(f"Warning: {path} is cut short: {cut}. What follows is about what is there", file=sys.stderr)


def _warn_unread(path, model):
    if model.unread:
        print(f"Warning: {path} has moves, but no filament was read from any: either it lays none, or it is written in a way "
              "not known here. The figures that follow are not about a print", file=sys.stderr)
    elif not model.paths:
        print(f"Warning: {path} prints nothing: no move in it lays filament. Is it a sliced file?", file=sys.stderr)


def cmd_gcode_summary(args):
    """Layers, filament, and extrusion by object and feature of a sliced file."""
    from maceff_agentcad.gcode import layertime, sliced

    path = Path(args.file)
    loaded = _read_sliced(sliced.load, path)
    try:
        s = sliced.summary_record(loaded, args.time_source, args.band_mm)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(2)
    _warn_cut(path, loaded.cut_short)
    _warn_unread(path, loaded.model)
    stated = loaded.stated.get(sliced.FILAMENT_KEY)
    if args.json:
        print(json.dumps(s, indent=2))
        return
    fu = s["filament_used"]
    print(f"{path.name}: {s['layers']} layers to z {s['top_z']}; filament {fu['filament_mm']} mm"
          + (f" ({fu['mass_g']} g)" if "mass_g" in fu else "")
          + (f"; the file states {stated} mm" if stated else "")
          + (f"; printing time {s['estimated_time']['text']}, as the file states it" if s["estimated_time"] else ""))
    if not s["features_known"]:
        print("  features unknown: the file carries no feature comments; totals only")
    for obj, o in s["by_object"].items():
        print(f"  {obj}: {o['filament_mm']} mm, support {100 * o['support_share']:.1f}%")
        for feat, f in sorted(o["features"].items(), key=lambda kv: -kv[1]["filament_mm"]):
            print(f"      {feat}: {f['filament_mm']} mm")
    sp = s["support"]
    if sp["first_layer"] is not None:
        print(f"  supports: {100 * sp['share']:.1f}% of extrusion, layers {sp['first_layer']}-{sp['last_layer']}"
              f" (z {sp['first_z']}-{sp['last_z']})")
    else:
        print("  supports: " + ("none" if s["features_known"] else "unknown (no feature comments)"))
    if s["unknown_features"]:
        print(f"  unclassified feature types: {s['unknown_features']}")
    print("\n".join(layertime.render_text(s["layer_time"])))


_MARK = {"error": "ERROR", "warning": "warning", "ok": "ok"}


def cmd_gcode_check(args):
    """Compare the settings a sliced file carries with the [print] and [slice] intent of a project, a job or a TOML
    file, as the slicer's target maps and layers them."""
    from maceff_agentcad.gcode import check
    from maceff_agentcad.targets import TargetError

    try:
        is_3mf = Path(args.file).is_file() and check.is_3mf(args.file)
    except OSError:
        is_3mf = False                          # the reading below names the problem
    if is_3mf:
        from maceff_agentcad.targets import stamp
        changed = stamp.changed_notice(args.file)
        if changed:
            print(f"  warning: {changed}", file=sys.stderr if args.json else sys.stdout)
    from maceff_agentcad.gcode.bgcode import BGCodeError
    try:
        cfg = check.embedded_config(Path(args.file))
    except BGCodeError:
        raise                                   # main's handler names the file and the --no-verify hint
    except OSError as e:                        # a missing, unreadable or unreachable file: a line, not a traceback
        hint = ""
        if isinstance(e, FileNotFoundError) and Path(args.file).suffix == ".3mf":
            hint = ("; if an interrupted stage removed it, a hidden .<name>.<pid>.<random>.prev file beside it "
                    "holds the earlier copy (stage names it on its next run)")
        print(f"Error: {args.file}: {e.strerror or e}{hint}", file=sys.stderr)
        return 1
    except ValueError as e:                     # a 3MF without its settings, a file with none: a sentence, not a traceback
        print(f"Error: {e}", file=sys.stderr)
        return 1
    source_path = None
    if args.project:
        source_path = Path(args.project)
        source_path = source_path / "maceff-agentcad.toml" if source_path.is_dir() else source_path
    elif args.intent:
        source_path = Path(args.intent)
    notes, conflicts = [], []
    try:
        intent, notes, conflicts, sources = check.intent_for(source_path) if source_path else ({}, [], [], {})
    except TargetError as e:
        print(f"Error: {source_path}: {e}", file=sys.stderr)
        return 2
    except (OSError, ValueError) as e:          # a missing or unreadable file, or TOML that does not parse
        flag = "--project" if args.project else "--intent"
        print(f"Error: {flag}: {e}; {flag} names a TOML file with [print] or [slice] tables", file=sys.stderr)
        return 2
    label = source_path.name if source_path else ""
    said = sys.stderr if args.json else sys.stdout          # with --json, stdout carries only the findings
    from maceff_agentcad.gcode import printer_check
    try:
        pc = printer_check.run(Path(args.file), cfg, source_path, getattr(args, "printer", None))
    except KeyError as e:
        print(f"Error: --printer: {e.args[0]}", file=sys.stderr)
        return 2
    except (OSError, ValueError) as e:                      # G-code that cannot be read costs the printer checks only
        pc = printer_check.PrinterCheck(notes=[f"printer checks: not checked: the G-code could not be read ({e})"])
    from maceff_agentcad.gcode import retraction
    try:
        rc_ = retraction.run(Path(args.file), cfg)
    except (OSError, ValueError) as e:                      # G-code that cannot be read costs the readback only
        rc_ = retraction.RetractionCheck(notes=[f"retraction: not checked: the G-code could not be read ({e})"])
    pc.findings.extend(rc_.findings)                        # advisory: ok or warning, never an error
    from maceff_agentcad.gcode import bedcheck
    try:
        on_bed = bedcheck.run(Path(args.file), cfg)
    except (OSError, ValueError) as e:
        on_bed = bedcheck.BedCheck(notes=[f"on the bed: not checked: the G-code could not be read ({e})"])
    pc.findings.extend(on_bed.findings)
    if not is_3mf:
        from maceff_agentcad.findings import Finding
        from maceff_agentcad.gcode import bgcode
        try:
            cut = bgcode.cut_short(bgcode.gcode_text(args.file))
        except (OSError, ValueError):                       # the notes above say that it can't be read
            cut = None
        if cut:
            pc.findings.insert(0, Finding("whole file", "error", cut, "a file that arrived whole", "", "the file itself",
                                          rule="whole_file", layer="the file itself",
                                          message=f"the file is cut short: {cut}.", fix="slice it again, or copy it again."))
    for n in pc.notes + rc_.notes + on_bed.notes:
        print(f"  {n}", file=said)
    for c in conflicts:
        print(f"  conflict: {c}", file=said)
    told = any(f.key == "abrasive vs material" for f in pc.findings) or any("[print] abrasive" in n for n in pc.notes)
    for n in notes:
        if told and n.startswith("abrasive:"):              # no setting, but the printer checks above answer for it
            continue
        print(f"  not checked: [print] {n}", file=said)
    if not intent:
        if args.json:
            print(json.dumps([f.to_dict() for f in pc.findings], indent=2) if pc.findings else "[]")
        else:
            for f in pc.findings:
                print(f"  {_MARK[f.severity]}: {f.sentence()}")
        print(f"{Path(args.file).name}: no print or slice intent declared" + (f" in {source_path}" if source_path else "")
              + "; the file's key settings, without a verdict:", file=said)
        for k in check.KEY_SETTINGS:
            if k in cfg:
                print(f"  {k} = {cfg[k]}", file=said)
        return 1 if any(f.severity == "error" for f in pc.findings) else 0
    findings = check.check(cfg, intent, label, sources)
    n_set = len(findings)
    findings = findings + pc.findings
    if args.json:
        print(json.dumps([f.to_dict() for f in findings], indent=2))
    else:
        for f in findings:
            print(f"  {_MARK[f.severity]}: {f.sentence()}")
        n_err = sum(f.severity == "error" for f in findings)
        n_warn = sum(f.severity == "warning" for f in findings)
        print(f"{Path(args.file).name}: {n_set} intended settings, {n_err} error(s), {n_warn} warning(s)")
    return 1 if any(f.severity == "error" for f in findings) else 0


#: What a contact's colour in the picture of ``gcode supports --png`` says, by the judged region.
CONTACT_COLOURS = {"outside": ("seagreen", "open to a side"), "below": ("orange", "wide, open only to the bed"),
                   "cavity": ("red", "walled in, hard to remove"), None: ("darkgray", "not checked")}


def _supports_png(out, bands, placement, meshes, stl_root, regions):
    """Parts (translucent, placed on the bed) with contact cells: green on an outer surface, orange in a wide cavity
    that opens towards the bed, red in any other cavity, grey where no region was checked (no placement, no STL, an STL
    that could not be read, a part that isn't where it was placed, no pyvista for the rays).
    Drawn from two opposite corners, since a band may lie behind another, with the colours it uses named in a legend.
    ``regions`` is the judgment the text and the JSON print (``_judged_bands``, by the band's id): the picture colours
    from it and judges nothing again, so the three outputs cannot disagree."""
    import numpy as np
    import pyvista as pv

    from maceff_agentcad.gcode import supports

    pl = pv.Plotter(off_screen=True, window_size=(1600, 800), shape=(1, 2), border=False)
    placed, used = set(), {}

    def add(kind, *args, **kwargs):
        for side in (0, 1):
            pl.subplot(0, side)
            getattr(pl, kind)(*args, **kwargs)

    for b in bands:
        p = supports.entry(placement, b.object)
        cells = np.array(b.cells or [], float)
        if not len(cells):
            continue
        stl = supports.find_stl(p, stl_root)[0] if p and p.get("stl") and stl_root is not None else None
        if stl is not None:
            key = str(stl)
            if key not in meshes:                   # judged bands left their STLs here: read each once
                meshes[key] = pv.read(key)
            if b.object not in placed and not isinstance(meshes[key], str):    # a string: it could not be read
                add("add_mesh", meshes[key].transform(p["transform"], inplace=False), color="lightsteelblue", opacity=0.35)
                placed.add(b.object)
        colour, says = CONTACT_COLOURS.get(regions[id(b)][2], CONTACT_COLOURS[None])
        used[says] = colour
        add("add_points", cells, color=colour, point_size=6, render_points_as_spheres=True)
    for side, corner in enumerate(((1, 1, 1), (-1, -1, 1))):
        pl.subplot(0, side)
        pl.add_axes()
        pl.view_vector(corner, viewup=(0, 0, 1))
    pl.subplot(0, 0)
    for n, (says, colour) in enumerate(used.items()):
        pl.add_text("supports here: " + says, position=(10, 770 - 24 * n), font_size=10, color=colour)
    out.parent.mkdir(parents=True, exist_ok=True)
    with whole.writing(out) as part:
        pl.screenshot(str(part))


#: The names a picture may have: what pyvista writes.
PICTURES = (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff")


def cmd_gcode_supports(args):
    """Where supports touch each object, as contact bands in the bed frame."""
    if args.png:
        if not Path(args.png).suffix:                    # the picture's writer adds one, and the line said another name
            args.png += ".png"
        if Path(args.png).suffix.lower() not in PICTURES:
            print(f"Error: --png {args.png}: a picture is named {', '.join(PICTURES)}", file=sys.stderr)
            sys.exit(2)
        # The bands are listed without pyvista (the region check says why it was skipped); the picture is not,
        # so asking for it without pyvista is a usage error, refused before anything is read or printed.
        try:
            import pyvista  # noqa: F401
        except ImportError:
            print("Error: --png needs pyvista (the build123d extra installs it)", file=sys.stderr)
            sys.exit(2)
    from maceff_agentcad.gcode.bgcode import BGCodeError
    try:
        read = _supports_read(args)
    except BGCodeError:
        raise                                       # main says so, with its hints
    except (OSError, ValueError) as e:              # a setting or a placement that cannot be read: a sentence
        print(f"Error: {args.file}: {e}", file=sys.stderr)
        sys.exit(1)
    return _supports_report(args, read)


def _contact_distance_arg(raw: str) -> float:
    """--contact-distance: a usage error (exit 2) for a value that is not a distance."""
    from maceff_agentcad.gcode import supports
    try:
        return supports.contact_distance(raw)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from None


def _file_contact_distance(path) -> float:
    """The sliced file's own support_material_contact_distance (0.25 when it states none); a value that is not
    a distance makes the file one that cannot be read (ValueError naming the setting)."""
    from maceff_agentcad.gcode import supports
    from maceff_agentcad.gcode.check import embedded_config
    return supports.contact_distance_from(embedded_config(path))


def _supports_read(args):
    """(path, contact distance, parsed model, placement) of a support map: every step that reads a file, so a caller
    can tell a file that cannot be read from a failure in the analysis after it. The contact distance, unless given,
    is the sliced file's own setting, and a value that is not a distance is a file that cannot be read."""
    from maceff_agentcad.gcode import model, supports

    path = Path(args.file)
    placement = supports.load_placement(Path(args.placement)) if args.placement else {}
    cd = args.contact_distance if args.contact_distance is not None else _file_contact_distance(path)
    return path, cd, model.parse(_sliced_text(path)), placement


def _supports_report(args, read):
    from maceff_agentcad.gcode import supports

    path, cd, parsed, placement = read
    _warn_unread(path, parsed)
    stl_root = _stl_places(args)
    meshes = {}
    # judged before either output is written, so --json and the text agree on the region of each contact and on the
    # exit status
    every, regions = [], {}
    for b, region in _judged_bands(parsed, cd, placement, stl_root, meshes):
        every.append(b)
        regions[id(b)] = region
    every.sort(key=lambda b: (b.object or "", b.z[0]))
    bands = [b for b in every if b.area_mm2 >= args.min_area]
    small = [b for b in every if b.area_mm2 < args.min_area]
    hidden = (f"{len(small)} contact band(s) under {args.min_area:g} mm2 are not listed, about {sum(b.area_mm2 for b in small):.0f} mm2 "
              f"in all (--min-area 0 lists them)") if small else ""
    in_cavity = sum(1 for b in bands if regions[id(b)][2] == "cavity")
    if args.json:
        print(json.dumps([dict(b.__dict__, object_frame=regions[id(b)][0], region=regions[id(b)][2],
                               region_votes=regions[id(b)][3], region_note=regions[id(b)][4],
                               open_below_mm=regions[id(b)][5] and round(regions[id(b)][5], 1),
                               sealed=regions[id(b)][6]) for b in bands],
                         indent=2))
        if args.png:
            _supports_png(Path(args.png), bands, placement, meshes, stl_root, regions)
            print(f"render: {args.png}", file=sys.stderr)
        return 1 if in_cavity else None
    if not bands and not parsed.features_known:
        print(f"{path.name}: whether support touches a part isn't known: the file has no feature comments "
              f"(;TYPE:) (contact distance {cd} mm)")
        return
    if not bands:
        print(f"{path.name}: {hidden or 'no support touches a part'} (contact distance {cd} mm)")
        return
    print(f"{path.name}: {len(bands)} contact band(s), about {sum(b.area_mm2 for b in bands):.0f} mm2 in all "
          f"(contact distance {cd} mm; bed frame)")
    if hidden:
        print(f"  {hidden}")
    for b in sorted(bands, key=lambda b: -b.area_mm2):
        print(f"  {b.sentence()}")
        if args.placement:
            o, _, where, votes, why, wide, sealed = regions[id(b)]
            print("      in its STL frame: " + (f"x {o['x'][0]:.1f}..{o['x'][1]:.1f}, y {o['y'][0]:.1f}..{o['y'][1]:.1f}, "
                                                 f"z {o['z'][0]:.1f}..{o['z'][1]:.1f}" if o else "placement unknown"))
            if where == "cavity" and sealed:
                print(f"      ERROR: a closed room with no opening at all: supports here can never come out; block them (a "
                      f"support blocker volume), give the room an opening, or re-orient. Votes {votes}")
            elif where == "cavity":
                what = f"open only towards the bed, {wide:.0f} mm wide" if wide else "a bore or pocket"
                print(f"      ERROR: walled in on every side ({what}): supports here are hard to remove "
                      f"and foul the fit; block them (a support blocker volume) or re-orient. Votes {votes}")
            elif where == "below":
                print(f"      open towards the bed, {wide:.0f} mm wide: supports here come out from below. Votes {votes}")
            elif where:
                print(f"      open to a side: supports here can be reached. Votes {votes}")
            elif o and why:
                print(f"      ({why})")
    if args.png:
        _supports_png(Path(args.png), bands, placement, meshes, stl_root, regions)
        print(f"render: {args.png}")
    if in_cavity:
        return 1


def _stl_places(args):
    """Where the STLs of a placement are looked for: ``--stl-root`` alone when given (stage gives the very files it
    placed), else the sidecar's folder and the one above it, where a project keeps the exports that stage placed."""
    if not args.placement:
        return None
    if args.stl_root:
        return args.stl_root if isinstance(args.stl_root, (list, tuple)) else Path(args.stl_root)
    here = Path(args.placement).resolve().parent
    return [here, here.parent]


def _placed_mesh(label, placement, stl_root, meshes):
    """(the mesh, None) of an object as the sliced file names it, or (None, why there is no mesh): no placement for it,
    no STL under ``stl_root``, no pyvista to read it with, or an STL that could not be read. ``meshes`` caches the STLs read, by path, or why one could not be read (a string)."""
    from maceff_agentcad.gcode import supports

    p = supports.entry(placement, label)
    if not p:
        return None, "placement unknown"
    if not p.get("stl"):
        return None, "its placement names no STL: no region check"
    stl, why = supports.find_stl(p, stl_root)
    if stl is None:
        return None, why
    if str(stl) not in meshes:
        try:
            import pyvista as pv
        except ImportError:
            return None, "pyvista is not installed: no region check (the build123d extra installs it)"
        try:
            mesh = pv.read(str(stl))
        except (OSError, ValueError) as e:
            mesh = f"{e}"
        # A corrupt STL reads as an empty mesh (pyvista logs the error and raises nothing); the rays need triangles.
        meshes[str(stl)] = mesh if isinstance(mesh, str) or mesh.n_cells else "no triangles in it"
    if isinstance(meshes[str(stl)], str):
        return None, f"its STL {stl.name} could not be read ({meshes[str(stl)]}): no region check"
    return meshes[str(stl)], None


def _judged_bands(parsed, contact_distance, placement, stl_root, meshes):
    """[(band, (object frame, None, region, votes, why, width, sealed))] for the places supports touch, the one judgment behind
    the text, the JSON, the picture and the toolpath page. The region is "outside", "below" or "cavity" by rays across
    the placed STL: open to a side; walled in along the bed but open towards it, wide enough (``supports.WIDE``) for its
    supports to come out; or walled in, with the ``width`` of its opening towards the bed where it has one, or ``sealed`` in a room with no opening at all. It is None
    when it cannot be checked, and then ``why`` says what stopped it. Without a placement file nothing was asked, and
    ``why`` is None.

    Every strip is judged before it is joined to its neighbours, so a contact inside a bore stays a band of its own
    beside one across the wall, and a shallow screw hole beside the wide ceiling it is in. An object whose contacts don't lie under its part is not where its placement says (it
    was moved, turned or scaled in the slicer), and is not judged."""
    from maceff_agentcad.gcode import supports

    strips = supports.find_contacts(parsed, contact_distance=contact_distance)
    placed = {}
    for label in {s.object for s in strips}:
        mesh, why = (None, None) if stl_root is None else _placed_mesh(label, placement, stl_root, meshes)
        cells = [c for s in strips if s.object == label for c in s.cells or []]
        p = supports.entry(placement, label)
        axes = p["inverse"][:3, :3].T if p else None
        mesh = supports.Rays(mesh) if mesh is not None else None
        if mesh is not None and not supports.under_part(
                [supports.to_part(p, c) for c in cells[::max(1, len(cells) // 60)]], mesh, axes=axes):
            mesh, why = None, ("its supports don't lie under the part where the placement puts it (moved, turned or scaled "
                               "in the slicer?): no region check")
        placed[label] = p, axes, mesh, why, supports.WaysDown(mesh, axes) if mesh is not None else None
    judged = {}
    for s in strips:
        p, axes, mesh, _, down = placed[s.object]
        votes = supports.band_enclosure(s, placement, mesh, min(40, max(3, s.points // 10))) if mesh is not None else None
        where, wide = max(votes, key=votes.get) if votes else None, None
        if where == "cavity":
            some = [supports.to_part(p, c) for c in s.cells[::max(1, len(s.cells) // 9)]]
            if 2 * sum(supports.free_below(c, mesh, axes) for c in some) > len(some):
                wide = sorted(down.width(c) for c in some)[len(some) // 2]
                where = "below" if wide >= supports.WIDE else "narrow"
            elif 2 * sum(mesh.sealed(c, axes[2]) for c in some) > len(some):
                where = "sealed"
        judged.setdefault((s.object, where), []).append((s, votes, wide))
    out = []
    for (label, where), found in judged.items():
        why = placed[label][3]
        for b in supports.join([s for s, _, _ in found]):
            cells = set(b.cells or [])
            own = [(v, w) for s, v, w in found if v and cells.issuperset(s.cells or [])]
            votes, widths = [v for v, _ in own], sorted(w for _, w in own if w)
            total = {k: sum(v.get(k, 0) for v in votes) for k in sorted({k for v in votes for k in v})}
            out.append((b, (supports.in_object_frame(b, placement), None, "cavity" if where in ("narrow", "sealed") else where,
                            total or None, why, widths[len(widths) // 2] if widths else None, where == "sealed")))
    return out


def cmd_gcode_view(args):
    """Write a standalone page showing a sliced file's toolpaths."""
    from maceff_agentcad.gcode import model, view

    path = Path(args.file)
    out = (Path(args.artifact) / "index.html" if getattr(args, "artifact", None)
           else Path(args.output) if args.output else path.with_suffix(".toolpaths.html"))
    if out.suffix.lower() in (".png", ".jpg", ".jpeg", ".svg", ".gif", ".webp", ".pdf"):
        print(f"Error: -o {args.output}: gcode view writes a page (.html), not a picture", file=sys.stderr)
        sys.exit(2)
    if out.suffix.lower() not in (".html", ".htm"):      # a page is opened by its extension
        out = out.with_name(out.name + ".html")
    m = model.parse(_read_sliced(_sliced_text, path))
    _warn_unread(path, m)
    contacts = []
    if args.placement:
        from maceff_agentcad.gcode import supports
        try:
            cd = _file_contact_distance(path)
        except ValueError as e:
            print(f"Error: {args.file}: {e}", file=sys.stderr)
            sys.exit(1)
        placement = supports.load_placement(Path(args.placement))
        root = _stl_places(args)
        read = {}                                        # each STL once, however many contacts
        why = {}
        for b, region in _judged_bands(m, cd, placement, root, read):
            contacts += [(x, y, z, region[2] or "unchecked") for x, y, z in (b.cells or [])]
            if region[4]:
                why[f"{b.object or 'the part'}: {region[4]}"] = None
        for line in why:
            print(line, file=sys.stderr)
    meshes = []
    if args.placement:
        import numpy as np
        for label, p in placement.items():
            mesh, _ = _placed_mesh(label, placement, root, read)
            if mesh is not None:
                mesh = mesh.triangulate()
                bed = np.c_[np.asarray(mesh.points), np.ones(len(mesh.points))] @ np.asarray(p["transform"]).T
                meshes.append((bed[:, :3], mesh.faces.reshape(-1, 4)[:, 1:]))
    try:
        view.write_page(m, out, title=path.stem, budget_mb=args.budget_mb, contacts=contacts, meshes=meshes,
                        fragment=bool(getattr(args, "artifact", None)))
    except ValueError as e:
        print(f"Error: {args.file}: {e}", file=sys.stderr)
        sys.exit(1)
    print(f"toolpaths: {out}")


def _deviation_detail(label, d):
    """The rms and where the worst 5% of a one-way deviation lie, as one line."""
    head = f"  {label}: rms {d['rms']:.4g}; "
    w = d.get("worst5") or {}
    if not w.get("n"):
        return head + "worst 5%: " + w.get("note", "none")

    def point(v):
        return "(" + ", ".join(f"{x:.4g}" for x in v) + ")"

    clusters = "; ".join(f"{point(c['center'])} n={c['n']} max {c['max']:.4g}" for c in w["clusters"])
    more = f" (+{w['n_clusters'] - len(w['clusters'])} more)" if w["n_clusters"] > len(w["clusters"]) else ""
    return (f"{head}worst 5% ({w['n']} of {w['of']} points, from {w['threshold']:.4g}): bbox {point(w['bbox_min'])} .. "
            f"{point(w['bbox_max'])}; {w['n_clusters']} cluster(s) of cell {w['cell']:.4g}: {clusters}{more}")


def _print_changes(res, shown=12):
    """What differs between the two parts, in words: the measures, then the faces."""
    from maceff_agentcad import changes
    faces = res.get("faces") or {}
    if faces.get("same_part") and not faces["motion"]:
        print("the same part: every face of one is a face of the other, in its place to 0.005 mm")
        return
    if faces.get("same_part"):
        print(f"the same part, {faces['motion']}: every face of one is a face of the other"
              + (f"; {changes.OTHER_HAND}" if faces.get("other_hand") else ""))
        return
    lines = res.get("differences", []) + [c["sentence"] for c in faces.get("changes", [])]
    if faces.get("note"):
        lines.append(faces["note"])
    if not lines:
        print("changed: neither volume nor box" + (", and no flat or cylindrical side" if faces else ""))
        return
    print("changed, original -> candidate:")
    for line in lines[:shown + len(res.get("differences", []))]:
        print(f"  {line}")
    left = len(lines) - shown - len(res.get("differences", []))
    if left > 0:
        print(f"  and {left} more (compare.json, with -o DIR)")


def cmd_compare(args):
    """Loop-count gate per plane, sampled deviation both ways, overlay PNGs."""
    from maceff_agentcad import probe

    defines = _parse_defines(args.define) if args.define else None
    if defines and Path(args.candidate).suffix.lower() != ".py":
        what = "a mesh" if Path(args.candidate).suffix.lower() == ".stl" else "a STEP file"
        print(f"maceff_agentcad: -D ignored: it sets the parameters of a program candidate; {args.candidate} is {what}",
              file=sys.stderr)
        defines = None
    if args.planes and any(Path(p).suffix.lower() == ".stl" for p in (args.original, args.candidate)):
        for flag, value in (("--window", args.window), ("--max-loops", args.max_loops)):
            if value:
                print(f"maceff_agentcad: {flag} ignored: a mesh has no exact loops on --planes to read it on", file=sys.stderr)
    res = probe.compare(Path(args.original), Path(args.candidate), planes=args.planes or [],
                        windows=_windows_arg(args.window) or None,
                        out_dir=Path(args.output_dir) if args.output_dir else None,
                        defines=defines, max_loops=args.max_loops)
    _print_changes(res)
    for p in res.get("planes", []):
        mark = "ok" if p["equal"] else "DIFFERENT"
        kept = (f" ({p['kept_original']} and {p['kept_candidate']} kept)"
                if (p.get("kept_original"), p.get("kept_candidate")) != (p['loops_original'], p['loops_candidate'])
                and "kept_original" in p else "")
        print(f"{p['plane']}: loops {p['loops_original']} vs {p['loops_candidate']} {mark}{kept}")
        for name, w in (p.get("windows") or {}).items():
            if "p95" in w:
                print(f"  window {name}: p95 {w['p95']:.4g}, max {w['max']:.4g}")
            else:
                print(f"  window {name}: {w.get('note')}")
            if w.get("overlay"):
                print(f"    overlay: {w['overlay']}")
        if p.get("overlay"):
            print(f"  overlay: {p['overlay']}")
    if res.get("planes_note"):
        print(f"note: {res['planes_note']}")
    surf = res.get("deviation_surface")
    if surf:
        a, b = surf["candidate_to_original"], surf["original_to_candidate"]
        print(f"point-to-triangle deviation candidate->original p95 {a['p95']:.4g} max {a['max']:.4g}; "
              f"original->candidate p95 {b['p95']:.4g} max {b['max']:.4g} (lattice {surf['step_mm']:.3g} mm)")
        print(_deviation_detail("point-to-triangle candidate->original", a))
        print(_deviation_detail("point-to-triangle original->candidate", b))
    elif res.get("deviation_surface_error"):
        print(f"point-to-triangle deviation: {res['deviation_surface_error']}", file=sys.stderr)
    dev = res.get("deviation")
    if dev:
        a, b = dev["candidate_to_original"], dev["original_to_candidate"]
        print(f"nearest-vertex deviation candidate->original p95 {a['p95']:.4g} max {a['max']:.4g}; original->candidate "
              f"p95 {b['p95']:.4g} max {b['max']:.4g} (holds the spacing of the vertices)")
    elif res.get("deviation_error"):
        print(f"nearest-vertex deviation: {res['deviation_error']}", file=sys.stderr)
    if args.window and not args.output_dir:
        print("note: window images are written only with -o DIR", file=sys.stderr)
    if args.output_dir:
        print(f"compare.json: {probe.write_json(res, Path(args.output_dir) / 'compare.json')}")
    if res.get("gate") is False:
        print("loop-count gate: FAILED (a plane's loop counts differ)", file=sys.stderr)
        sys.exit(1)


def cmd_fit(args):
    """Pose two parts and measure interference, clearance, windows, contacts and insertion."""
    from maceff_agentcad import fit as fitmod
    from maceff_agentcad.overlaps import overlap_words
    from maceff_agentcad import mates

    from maceff_agentcad.params import BadValue, box, numbers

    windows = _windows_arg(args.window, "x0,y0,z0,x1,y1,z1")
    nominals = {}
    if args.sweep_steps is not None and args.sweep_steps < 1:
        raise BadValue(f"--sweep-steps {args.sweep_steps}: a sweep has at least 1 step")
    if args.travel == 0:
        raise BadValue("--travel 0: a sweep goes some way along its axis")
    if args.step is not None and args.step <= 0:
        raise BadValue(f"--step {args.step:g}: a spacing is above 0 mm")
    if args.allow is not None and args.allow < 0:
        raise BadValue(f"--allow {args.allow:g}: a volume is 0 mm^3 or more")
    change = None
    if args.printed is not None:
        from maceff_agentcad import records
        try:
            change = records.printed_change(args.printed, args.printer or "", args.material or "")
        except (FileNotFoundError, ValueError) as e:
            raise BadValue(f"--printed {args.printed}: {e}") from None
    if args.screw is not None:
        from maceff_agentcad import hardware
        try:
            hardware.find(args.screw), hardware.length(args.screw)
        except ValueError as e:
            raise BadValue(f"--screw: {e}") from None
    if args.screws is not None and args.screws < 1:
        raise BadValue(f"--screws {args.screws}: a pair is held by 1 screw or more")
    if args.screws is not None and args.screw is None:
        print("maceff_agentcad: --screws ignored: it says how many, and --screw which", file=sys.stderr)
    held, held_in = {}, {}                      # the screws the mates declare: name -> (which, how many), and where
    if args.mates_from:
        mates_from = _here_or_project(args.mates_from)
        if not mates_from.exists():
            raise BadValue(f"--mates-from {args.mates_from}: no such project or file")
    for project in args.record or []:
        if not _here_or_project(project).is_dir():
            raise BadValue(f"--record {project}: no such project")
    a_defs = _parse_defines(args.a_define) if args.a_define else {}
    b_defs = _parse_defines(args.b_define) if args.b_define else {}
    for flag, part, defs in (("--a-define", args.a, a_defs), ("--b-define", args.b, b_defs)):
        if defs and Path(part).suffix.lower() != ".py":
            print(f"maceff_agentcad: {flag} ignored: {part} is not a program, so it has no parameters", file=sys.stderr)
            defs.clear()
    if args.mates_from:
        sides = {str(a_defs.get("part", "")), str(b_defs.get("part", ""))} - {""}
        for name, m in fitmod.load_mates(mates_from).items():
            windowed = isinstance(m, dict) and "window" in m and len(m["window"]) == 6
            if not windowed and not (isinstance(m, dict) and {"screw", "screws"} & set(m)):
                continue
            # a mate that names its parts (or its counterpart) is checked only on that pair;
            # a window for another pair would just read empty and say nothing
            pair = {str(x) for x in (m.get("parts") or [])}
            cp = str(m.get("counterpart", "") or "")
            if sides and ((pair and pair != sides) or (not pair and cp and cp not in sides)):
                continue
            try:
                declared = mates.screw_of(name, m)
            except mates.MateError as e:
                raise BadValue(f"--mates-from {args.mates_from}: {e}") from None
            if declared:
                held[name], held_in[name] = declared, str(mates_from)
            if not windowed:
                continue
            try:
                window = [float(v) for v in m["window"]]
            except (TypeError, ValueError):
                raise BadValue(f"--mates-from {args.mates_from}: mate {name}: the window is not six numbers") from None
            windows.setdefault(name, box(window, f"--mates-from {args.mates_from}: mate {name}: window"))
            nominals.setdefault(name, (m.get("nominal_mm"), m.get("tol_mm")))
    offset = numbers(args.offset, 3, "--offset") if args.offset else (0, 0, 0)
    transform = None
    frame = None
    pose_info = {}
    if args.mate:
        if args.map or args.offset or args.spin:
            print("Error: --mate poses B from declared datums; drop --map, --offset and --spin", file=sys.stderr)
            sys.exit(2)
        posed = []
        for name in args.mate:
            try:
                posed.append(mates.pose_for(name, Path(args.a_mates or args.a), Path(args.b_mates or args.b)))
            except mates.MateError as e:
                print(f"Error: {e}", file=sys.stderr)
                sys.exit(2)
        first = posed[0]
        transform = first["matrix"]
        a_side = first["a"]
        frame = (a_side.axis.point, a_side.key_line.direction if a_side.key_line else (1.0, 0.0, 0.0),
                 a_side.axis.direction)
        pose_info = {"mate": args.mate[0], "a_declared_in": str(first["a_path"]),
                     "b_declared_in": str(first["b_path"]), "notes": first["notes"]}
        for name, p in zip(args.mate, posed):
            if p is not first:
                diff = max(abs(p["matrix"][i][j] - transform[i][j]) for i in range(3) for j in range(4))
                if diff > 1e-6:
                    print(f"Warning: mate {name} poses B differently from {args.mate[0]} (largest entry "
                          f"difference {diff:.3g}); the pose of {args.mate[0]} is used", file=sys.stderr)
            # the window and nominal are A's side's, or else the enclosing assembly's (in A's frame)
            above = mates.enclosing(name, p["a_path"])
            side = p["a"] if p["a"].window else (above[0] if above and above[0].window else None)
            if side is not None:
                windows.setdefault(name, side.window)
            stated = [m for m in (p["a"], side, p["b"]) if m is not None and m.nominal_mm is not None]
            if side is not None and stated:
                nominals.setdefault(name, (stated[0].nominal_mm, stated[0].tol_mm))
            try:
                screwed = mates.agreed_screw(name, [(held_in.get(name), held.get(name)), (p["a_path"], p["a"].screw), (p["b_path"], p["b"].screw),
                                                    *([(above[1], above[0].screw)] if above else [])])
            except mates.MateError as e:
                print(f"Error: {e}", file=sys.stderr)
                sys.exit(2)
            if screwed:
                held[name] = screwed
        for note in first["notes"]:
            print(f"  pose: {note}")
    elif args.map:
        if args.offset or args.spin:
            print("Error: --map replaces --offset and --spin; give one or the other", file=sys.stderr)
            sys.exit(2)
        fields = dict(item.partition("=")[::2] for item in args.map)
        unknown = set(fields) - {"axis", "spin", "offset"}
        if unknown:
            print(f"Error: --map takes axis=, spin= and offset=, not {', '.join(sorted(unknown))}", file=sys.stderr)
            sys.exit(2)
        try:
            transform = mates.map_transform(fields.get("axis", "z"), numbers(fields.get("spin", "0"), 1, "--map spin")[0],
                                            numbers(fields.get("offset", "0,0,0"), 3, "--map offset"))
        except mates.MateError as e:
            print(f"Error: {e}", file=sys.stderr)
            sys.exit(2)
    if args.screw is not None and held:
        print(f"maceff_agentcad: --screw {args.screw} asked instead of what the mates declare: "
              + ", ".join(f"{name} {many} x {which}" for name, (which, many) in held.items()), file=sys.stderr)
        held = {}
    try:
        res = fitmod.fit(Path(args.a), Path(args.b), transform=transform,
                         a_defines=a_defs or None, b_defines=b_defs or None,
                         offset=offset, spin_deg=args.spin or 0.0, spin_axis=args.spin_axis or "z", windows=windows or None,
                         sweep_axis=args.sweep, sweep_travel=10.0 if args.travel is None else args.travel,
                         out_dir=Path(args.output_dir) if args.output_dir else None,
                         sweep_steps=10 if args.sweep_steps is None else args.sweep_steps, sample_step=args.step,
                         contact_mm=None if args.contact_mm < 0 else args.contact_mm, frame=frame, screw=args.screw,
                         screw_count=args.screws if args.screw is not None else None, mate_screws=held or None,
                         hole_mm=change["hole_mm"] if change and "hole" not in change["missing"] else 0.0)
    except (ValueError, FileNotFoundError) as e:     # e.g. an OpenSCAD part: fit reads exact shapes only
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(2)
    res["pose"].update(pose_info)
    if nominals and res.get("windows"):
        res["verdicts"] = fitmod.judge_windows(res["windows"], nominals)
    for side, m in (res.get("mesh_sides") or {}).items():
        print(f"  part {side.upper()} is a mesh: {m['triangles']} triangles, mean edge {m['mean_edge_mm']:.3g} mm")
    if res.get("interference_cut_failed"):
        print("  the kernel's exact cut of the two is not a valid body, so the overlap is estimated and its places are not listed")
    good_to = f" (to {res['clearance_spacing_mm']:.3g} mm)" if "clearance_spacing_mm" in res else ""
    if res.get("interference_unresolved"):
        print(f"interference UNRESOLVED (ESTIMATED: {res['interference_note']}); clearance {res['clearance_mm']:.4g} mm{good_to}")
    elif res.get("interference_estimated"):
        spacing = res.get("interference_spacing_mm")
        how = (f"columns {spacing:.3g} mm apart, uncertainty +/- {res['interference_uncertainty_mm3']:.3g} mm^3"
               if spacing else res.get("interference_note", "no overlap"))
        print(f"interference ~{res['interference_mm3']:.4g} mm^3 (ESTIMATED: {how}); clearance {res['clearance_mm']:.4g} mm{good_to}")
    else:
        print(f"interference {res['interference_mm3']:.4g} mm^3; clearance {res['clearance_mm']:.4g} mm")
        for line in overlap_words(res.get("overlaps") or [], res.get("all_inside", "")):
            print(f"  {line}")
    if "contacts" in res:
        regions = res["contacts"]
        print(f"  contacts within {res['contact_mm']:.3g} mm: {len(regions) or 'none'}"
              + (" region(s)" if regions else ""))
        for r in regions[:8]:
            c, lo, hi = r["centroid"], r["min"], r["max"]
            print(f"    at ({c[0]:.2f}, {c[1]:.2f}, {c[2]:.2f}), box ({lo[0]:.2f}, {lo[1]:.2f}, {lo[2]:.2f})"
                  f" to ({hi[0]:.2f}, {hi[1]:.2f}, {hi[2]:.2f}), closest {r['min_mm']:.3g} mm")
        if len(regions) > 8:
            print(f"    ... {len(regions) - 8} more in fit.json")
    for name, w in (res.get("windows") or {}).items():
        if "min_mm" in w:
            print(f"  window {name}: min {w['min_mm']:.4g} mm (p05 {w['p05_mm']:.4g})")
        else:
            print(f"  window {name}: {w.get('note')}")
    failed_windows = []
    for name, v in (res.get("verdicts") or {}).items():
        measured = f"{v['min_mm']:.3g} mm" if "min_mm" in v else "not measured"
        print(f"  window {name}: {v['verdict'].upper()} (clearance {measured}; nominal {v['nominal_mm']:.3g} "
              f"+/- {v['tol_mm']:.3g} mm)")
        if v["verdict"] == "fail":
            failed_windows.append(name)
    if change:
        res["as_printed"] = fitmod.as_printed(res, change)
        for line in fitmod.printed_words(res["as_printed"]):
            print(f"  {line}")
    screwed = fitmod.screw_verdicts(res)
    if "screws" in res or screwed:
        from maceff_agentcad.screws import judged, told
        for name, found in {**({"--screw": res["screws"]} if "screws" in res else {}), **screwed}.items():
            for line in told(found) if "places" in found else []:
                print(f"  {line}")
            if "verdict" in found:
                print(f"  {'' if name == '--screw' else f'mate {name}: '}{judged(found)}")
        if change:
            print("  the holes for it are judged as drawn: none was measured on those prints" if "hole" in change["missing"] else
                  "  the holes for it are judged as they come out of the printer")
    for row in res.get("insertion") or []:
        mark = "~" if row.get("estimated") else ""
        said = ("UNRESOLVED (closer than the lattice spacing)" if row.get("unresolved")
                else f"{mark}{row['interference_mm3']:.4g} mm^3")
        print(f"  insertion at {row['offset_mm']:.3g} mm out: interference {said}")
    if res.get("insertion") and fitmod.sweep_words(res["insertion"]):
        print(f"  insertion: {fitmod.sweep_words(res['insertion'])}")
    for name, path in (res.get("renders") or {}).items():
        print(f"  render {name}: {path}")
    if args.output_dir:
        print(f"fit.json: {fitmod.write_json(res, Path(args.output_dir) / 'fit.json')}")
    if args.record is not None:
        record = fitmod.fit_record(res, allow_mm3=args.allow or 0.0)
        # each part's record goes where the part is declared: the folder of its side of the mate,
        # or else the project holding its source
        homes = ((pose_info["a_declared_in"], pose_info["b_declared_in"]) if pose_info else (args.a, args.b))
        from maceff_agentcad.viewer import refresh
        projects = [_here_or_project(p) for p in args.record] or [q for q in (fitmod.project_of(Path(h)) for h in homes) if q]
        if not projects:
            print("Warning: --record found no project (maceff-agentcad.toml) above either part; name one", file=sys.stderr)
        for project in dict.fromkeys(p.resolve() for p in projects):
            written = fitmod.record_fit(project, record)
            if written:
                print(f"recorded ({record['verdict']}) in {written}")
                page = refresh(project)
                if page:
                    print(f"  its page rebuilt: {page}")
            else:
                print(f"Warning: no print manifest under {project}/exports to record into (finalize it first)",
                      file=sys.stderr)
    short = [name for name, v in screwed.items() if v["verdict"] == "fail"]
    if short:
        print("fit: NOT HELD AS DECLARED: " + "; ".join(f"{'' if name == '--screw' else f'mate {name}: '}{judged(screwed[name])}" for name in short),
              file=sys.stderr)
    if failed_windows:
        print(f"fit: BELOW NOMINAL CLEARANCE in {', '.join(failed_windows)}", file=sys.stderr)
        sys.exit(1)
    if res["interference_mm3"] and res["interference_mm3"] > (args.allow or 0.0):
        print("fit: INTERFERENCE (the bodies overlap" + (", by estimate" if res.get("interference_estimated") else "") + ")",
              file=sys.stderr)
        sys.exit(1)
    if short:
        sys.exit(1)


def cmd_gallery_build(args):
    """Build a static gallery of project viewers."""
    from maceff_agentcad.config import default_designs_dir
    from maceff_agentcad.gallery import build, collect

    folders = []
    if args.projects:
        import glob as _glob
        for pattern in args.projects:
            here = [Path(p) for p in sorted(_glob.glob(pattern)) if (Path(p) / "maceff-agentcad.toml").exists()]
            if not here:
                print(f"Warning: --projects {pattern}: no project there; left out", file=sys.stderr)
            folders += here
        folders = list({p.resolve(): p for p in reversed(folders)}.values())[::-1]      # named twice, shown once
    else:
        designs = Path(args.designs_dir) if args.designs_dir else default_designs_dir()
        folders = [p for p in sorted(designs.iterdir()) if (p / "maceff-agentcad.toml").exists()] if designs.exists() else []
    cards = collect(folders)
    if not cards:
        print("Error: no projects found", file=sys.stderr)
        sys.exit(1)
    try:
        page = build(cards, Path(args.output), title=args.title, copy=not args.no_copy, max_mb=args.max_mb)
    except (OSError, ValueError) as e:
        print(f"Error: {e.filename}: {e.strerror}" if getattr(e, "strerror", None) else f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    print(f"Gallery: {page} ({len(cards)} project(s))")


def cmd_gallery_check(args):
    """Verify a built gallery's links and images."""
    from maceff_agentcad.gallery import check

    problems = check(Path(args.gallery_dir))
    if problems:
        for p in problems:
            print(f"  {p}", file=sys.stderr)
        print(f"Gallery check: {len(problems)} problem(s)", file=sys.stderr)
        sys.exit(1)
    print("Gallery check: clean")


def cmd_check(args):
    """Check an HTML viewer page for JS console errors."""
    from maceff_agentcad import webdebug
    from maceff_agentcad.webdebug import check_html

    html_path = Path(args.html_file)
    if not html_path.is_file():                 # a project, by name or folder: its page
        folder = _project_path(args.html_file)
        html_path = folder / "index.html"
        if not html_path.exists():
            print(f"Error: no page {args.html_file}" + (f": {folder} has no index.html; `maceff_agentcad viewer "
                  f"{args.html_file}` writes it" if folder.is_dir() else ", and no project of that name"), file=sys.stderr)
            sys.exit(1)
    if html_path.suffix.lower() not in (".html", ".htm", ".xhtml"):
        print(f"Error: {html_path} is not a page (.html): a browser shows it without running anything, which says nothing",
              file=sys.stderr)
        sys.exit(1)
    problem = webdebug.browser_problem(webdebug._playwright_dir(), webdebug.browsers_cache_dir())
    if problem:
        print(f"Error: {problem}", file=sys.stderr)
        sys.exit(1)

    print(f"Checking {html_path} with headless Chromium...")
    result = check_html(html_path, timeout_ms=args.timeout)
    print(result.summary())
    sys.exit(0 if result.success else 1)


# --- the command tree -----------------------------------------------------------
#
# Each command group registers its own subparsers in a function below, and
# command modules in ``maceff_agentcad.commands`` register more without editing this
# file. ``build_parser()`` returns the whole tree so other code (tests, the
# policy contract, exporters) can walk it.

DEFINE_HELP = "Override a model parameter (repeatable)"
EXACT_HELP = ("Move the mesh onto the shapes the part is made of: flat faces, sharp edges (VoxelCAD; slower; "
              "exact in the project's [engine.voxelcad] does the same for every command)")
SLICED_FILE_HELP = "Sliced file: Prusa binary G-code (.bgcode) or plain G-code"


def _register_render_export(sub, groups):
    p_render = sub.add_parser("render", help="Render CAD source to PNG images")
    p_render.add_argument("source_file", help="Path to CAD source file")
    p_render.add_argument("-o", "--output-dir", help="Output directory (default: ./output)")
    p_render.add_argument("-v", "--views", nargs="+", action="extend", choices=list(STANDARD_PRESETS.keys()),
                          help="Camera presets to render (default: the standard multi-view set)")
    p_render.add_argument("-s", "--size", type=_pixels, default=1024, help="Image size in pixels, each way (default: 1024)")
    p_render.add_argument("-e", "--engine", default=None,
                          help="CAD engine (default: the project's when it reads the source, else the one the source is for)")
    p_render.add_argument("--report", action="store_true",
                          help="Print the measured report (the tray) instead of raw metadata")
    p_render.add_argument("--exact", action="store_true", help=EXACT_HELP)
    p_render.add_argument("-D", "--define", action="append", metavar="VAR=VAL", help=DEFINE_HELP)
    p_render.set_defaults(func=cmd_render)

    p_export = sub.add_parser("export", help="Export CAD source to STL or another format")
    p_export.add_argument("source_file", help="Path to CAD source file")
    p_export.add_argument("-o", "--output", help="Output file, or a folder for it (default: source name with the format's extension)")
    p_export.add_argument("-f", "--format", default=None,
                          help="Export format (default: what the output path's extension names, else stl; see `maceff_agentcad info` for each engine's list)")
    p_export.add_argument("-e", "--engine", default=None,
                          help="CAD engine (default: the project's when it reads the source, else the one the source is for)")
    p_export.add_argument("--variants", metavar="KNOB=v1,v2,...", default=None,
                          help="Export one file per value of KNOB, the value in each filename (a clearance plate)")
    p_export.add_argument("--exact", action="store_true", help=EXACT_HELP)
    p_export.add_argument("-D", "--define", action="append", metavar="VAR=VAL", help=DEFINE_HELP)
    p_export.set_defaults(func=cmd_export)


def _register_projects(sub, groups):
    p_info = sub.add_parser("info", help="Show engine and environment info")
    p_info.set_defaults(func=cmd_info)

    p_newproj = sub.add_parser("new-project", help="Create a design project folder")
    p_newproj.add_argument("name", help="Project name")
    p_newproj.add_argument("-b", "--base-dir", help="Override output base directory")
    p_newproj.add_argument("-d", "--description", default="", help="Project description")
    p_newproj.add_argument("-e", "--engine", default="openscad", help="CAD engine: openscad (default), build123d or voxelcad")
    p_newproj.set_defaults(func=cmd_new_project)

    p_projects = sub.add_parser("projects", help="List all maceff-agentcad projects")
    p_projects.set_defaults(func=cmd_projects)

    p_status = sub.add_parser("status", help="Show project status")
    p_status.add_argument("project", help="Project name or path")
    p_status.set_defaults(func=cmd_status)

    p_open = sub.add_parser("open", help="Print project path")
    p_open.add_argument("project", help="Project name")
    p_open.set_defaults(func=cmd_open)

    p_cinit = sub.add_parser("config-init", help="Create maceff-agentcad.toml in current dir")
    p_cinit.add_argument("-n", "--name", help="Project name (default: dir name)")
    p_cinit.add_argument("-d", "--description", default="", help="Description")
    p_cinit.add_argument("-f", "--force", action="store_true", help="Overwrite existing")
    p_cinit.set_defaults(func=cmd_config_init)

    p_cshow = sub.add_parser("config-show", help="Show resolved project config")
    p_cshow.set_defaults(func=cmd_config_show)


def _register_probe(sub, groups):
    p_probe = sub.add_parser("probe", help="RECOVER: section loops, arc fits and an inventory of a STEP or build123d source")
    sub_probe = p_probe.add_subparsers(dest="probe_cmd", required=True)
    groups["probe"] = sub_probe
    for name, func, hlp, source_help in (
            ("section", cmd_probe_section, "Closed loops of exact edges on named planes (loops.json); an STL gives polylines with extents",
             "STEP file, build123d program or STL mesh (loops from triangle-plane intersection)"),
            ("inventory", cmd_probe_inventory, "bbox, volume, census, holes (through or blind, steps), cylinder axes, loops on planes", "STEP file or build123d program")):
        pp = sub_probe.add_parser(name, help=hlp)
        pp.add_argument("source", help=source_help)
        pp.add_argument("--planes", nargs="*", action="extend", default=None, help="x=|y=|z= followed by a number or mid")
        pp.add_argument("--max-loops", type=int, default=None, help="Keep at most N loops per plane (printed when applied; default none)")
        pp.add_argument("--show", type=int, default=12, help="Lines to print per plane or face list (default 12)")
        pp.add_argument("-o", "--output", default=None, help="Write the JSON record here")
        pp.add_argument("-D", "--define", action="append", metavar="VAR=VAL", help=DEFINE_HELP)
        if name == "section":
            pp._negative_number_matcher = SIGNED_NUMBER_LIST      # --axis-center -5,0
            pp.add_argument("--axis", choices=["x", "y", "z"], default=None,
                            help="STL only: the axis the radial and axial extents are measured about (default: each plane's own normal)")
            pp.add_argument("--axis-center", default=None, metavar="A,B",
                            help="STL only: where the axis passes, as the two coordinates across it in x, y, z order "
                                 "(default: the middle of the mesh's bounding box)")
        pp.set_defaults(func=func)

    ps = sub_probe.choices["section"]
    ps.add_argument("--arcs", action="store_true",
                    help="Read each loop as lines and arcs: runs of short edges become arcs (center, radius, sweep, cw/ccw, rms) "
                         "and every joint is judged tangent or not; written to the -o record too")
    ps.add_argument("--chain", type=int, default=None, metavar="N",
                    help="Print loop N (as numbered in the listing) as a Python literal of lines and arcs to paste into a build123d "
                         "program; stdout carries only the literal, the summary goes to stderr; exit 1 if an edge could not be drawn")
    ps.add_argument("--min-len", type=float, default=None, metavar="MM",
                    help="With --chain: segments shorter than this are merged into a neighbour and listed (default 0.02)")
    ps.add_argument("--fit-tol", type=float, default=None, metavar="MM",
                    help="With --arcs or --chain: how far a vertex may lie from the line or arc it is assigned to (default 0.005)")
    ps.add_argument("--tangent-tol", type=float, default=None, metavar="MM",
                    help="With --arcs or --chain: how far the centre distance may be from the tangent one before a joint is "
                         "not tangent (default 0.01)")
    _requires(ps, "--fit-tol", "--arcs", "--chain")
    _requires(ps, "--tangent-tol", "--arcs", "--chain")
    _requires(ps, "--min-len", "--chain")
    _requires(sub_probe.choices["inventory"], "--max-loops", "--planes")

    pf = sub_probe.add_parser("fillet", help="Why a fillet or chamfer fails: the call that failed, its edges on the LIVE part, steps under 0.2 mm, the largest size that builds")
    pf.add_argument("source", help="build123d program")
    pf.add_argument("--at", default=None, help="fillet or chamfer (default: the call that fails)")
    pf.add_argument("--index", type=int, default=None, help="Which call of --at, counting from 0 (default: the first that fails, else 0)")
    pf.add_argument("--radii", default=None, help="Comma-separated sizes to try (default: parts of the size a failing call asks for)")
    pf.add_argument("--short", type=float, default=0.2, help="Edges and steps shorter than this are flagged (mm)")
    pf.add_argument("-o", "--output", default=None, help="Write the JSON record here")
    pf.add_argument("-D", "--define", action="append", metavar="VAR=VAL", help=DEFINE_HELP)
    pf.set_defaults(func=cmd_probe_fillet)

    pd = sub_probe.add_parser("draft", help="Draft per face against a pull direction: release, drag, undercut; faces along the pull reported, not judged")
    pd.add_argument("source", help="STEP file or build123d program")
    pd.add_argument("--pull", default=None, help="Pull direction x,y,z (default 0,0,1)")
    pd.add_argument("--min-draft", type=float, default=None, help="Fail (exit 1) when a side face has less draft than this, in degrees")
    pd.add_argument("--samples", type=int, default=7, help="Grid samples per face side (default 7)")
    pd.add_argument("--show", type=int, default=None, help="With --min-draft: failing faces to list (default 12)")
    _requires(pd, "--show", "--min-draft")
    pd.add_argument("-o", "--output", default=None, help="Write draft.json here")
    pd.add_argument("-D", "--define", action="append", metavar="VAR=VAL", help=DEFINE_HELP)
    pd.set_defaults(func=cmd_probe_draft)


def _band_mm_arg(raw):
    """--band-mm of gcode summary: a finite height above 0 mm (a usage error otherwise)."""
    from maceff_agentcad.gcode import layertime
    return layertime.band_mm_arg(raw)


def _register_gcode(sub, groups):
    p_gcode = sub.add_parser("gcode", help="READ what the slicer produced: decode .bgcode, block table, metadata, thumbnails")
    sub_gcode = p_gcode.add_subparsers(dest="gcode_cmd", required=True)
    groups["gcode"] = sub_gcode
    pg = sub_gcode.add_parser("decode", help="A .bgcode as plain G-code (plain files pass through)")
    pg.add_argument("file", help=SLICED_FILE_HELP)
    pg.add_argument("-o", "--output", default=None, help="Write here instead of stdout")
    pg.add_argument("--no-verify", action="store_true", help="Skip the CRC32 checks (says so on stderr)")
    pg.set_defaults(func=cmd_gcode_decode)
    pg = sub_gcode.add_parser("info", help="Header, block table, printer and print metadata, thumbnails")
    pg.add_argument("file", help=SLICED_FILE_HELP)
    pg.add_argument("--no-verify", action="store_true", help="Skip the CRC32 checks")
    pg.set_defaults(func=cmd_gcode_info)
    pg = sub_gcode.add_parser("summary", help="Layers, filament, extrusion by object and feature, where supports are")
    pg.add_argument("file", help=SLICED_FILE_HELP)
    pg.add_argument("--json", action="store_true", help="Print the summary record (schema maceff_agentcad.gcode.summary/1)")
    pg.add_argument("--time-source", choices=("auto", "m73", "estimate"), default="auto",
                    help="Where layer times come from: the slicer's M73 lines, an estimate from the moves, "
                         "or auto (M73 on a long enough print, else the estimate; default)")
    pg.add_argument("--band-mm", type=_band_mm_arg, default=None,
                    help="Height of a layer-time band in mm (default: the height over 10, rounded up to 0.1)")
    pg.set_defaults(func=cmd_gcode_summary)
    pg = sub_gcode.add_parser("check", help="Compare a sliced file's settings with the [slice] intent; exit 1 on an error")
    pg.add_argument("file", help="Sliced file (.bgcode or plain G-code), or a PrusaSlicer project 3MF whose settings to check")
    source = pg.add_mutually_exclusive_group()
    source.add_argument("--project", default=None, help="Project folder or maceff-agentcad.toml carrying the [slice] table")
    source.add_argument("--intent", default=None,
                        help="Any TOML file with [print] or [slice] tables (a job.toml, for one), read as --project reads one "
                             "(one or the other)")
    pg.add_argument("--printer", default=None,
                    help="Registry printer (see `maceff_agentcad printers`) whose nozzle, model, hardened and high-flow "
                         "fields the file's M862 lines are compared with; default: the intent's [print] printer_profile, "
                         "else the printer whose model the file carries")
    pg.add_argument("--json", action="store_true", help="Findings as JSON, each with its sentence")
    pg.set_defaults(func=cmd_gcode_check)
    pg = sub_gcode.add_parser("supports", help="Where supports touch each object: contact bands (bed frame)")
    pg.add_argument("file", help=SLICED_FILE_HELP)
    pg.add_argument("--contact-distance", type=_contact_distance_arg, default=None,
                    help="Support-to-part gap in mm (default: the file's support_material_contact_distance)")
    pg.add_argument("--min-area", type=float, default=1.0, help="Hide bands smaller than this (mm2, default 1)")
    pg.add_argument("--placement", default=None, help="Placement sidecar (maceff_agentcad.placement/1 or /2): bands in each STL's frame")
    pg.add_argument("--stl-root", default=None, help="Folder the sidecar's STL paths are relative to (default: the sidecar's)")
    pg.add_argument("--png", default=None, help="Render the parts from two corners, with contact cells (green open to a side, orange open only to the bed, red walled in, grey not checked)")
    pg.add_argument("--json", action="store_true", help="Bands as JSON")
    _requires(pg, "--stl-root", "--placement")
    pg.set_defaults(func=cmd_gcode_supports)
    pg = sub_gcode.add_parser("view", help="A standalone page of the toolpaths: feature colours, toggles, layer range")
    pg.add_argument("file", help=SLICED_FILE_HELP)
    page = pg.add_mutually_exclusive_group()
    page.add_argument("-o", "--output", default=None, help="Page path (default: <file>.toolpaths.html)")
    pg.add_argument("--budget-mb", type=float, default=8.0, help="Embedded toolpath budget; over it, every Nth layer")
    pg.add_argument("--placement", default=None, help="Placement sidecar: mark support contact cells (red in a cavity)")
    pg.add_argument("--stl-root", default=None, help="Folder the sidecar's STL paths are relative to")
    page.add_argument("--artifact", metavar="DIR", default=None,
                      help="Write DIR/index.html as a page fragment (no document shell) plus files.json, for an artifact host "
                           "(instead of -o)")
    _requires(pg, "--stl-root", "--placement")
    pg.set_defaults(func=cmd_gcode_view)
    pg = sub_gcode.add_parser("thumbnails", help="Write the thumbnails a .bgcode carries")
    pg.add_argument("file", help=SLICED_FILE_HELP)
    pg.add_argument("-o", "--output", required=True, help="Directory to write into")
    pg.set_defaults(func=cmd_gcode_thumbnails)


def _register_compare_fit(sub, groups):
    p_cmp = sub.add_parser("compare", help="COMPARE: loop counts per plane (a gate), sampled deviation, overlays")
    p_cmp.add_argument("original", help="The reference part: STEP file or build123d program")
    p_cmp.add_argument("candidate", help="The part compared with it: STEP file or build123d program")
    p_cmp.add_argument("--planes", nargs="*", action="extend", default=None,
                       help="Section planes for the loop-count gate: x=|y=|z= followed by a number or mid "
                            "(default: none, so no gate)")
    p_cmp.add_argument("--window", action="append", metavar="NAME=x0,y0,x1,y1", help="Per-window distances on the section plane, and with -o a zoomed overlay image of the window (repeatable)")
    p_cmp.add_argument("-o", "--output-dir", default=None, help="Overlay PNGs and compare.json go here")
    p_cmp.add_argument("--max-loops", type=int, default=None,
                       help="Keep at most N loops per plane (printed when applied; default none)")
    p_cmp.add_argument("-D", "--define", action="append", metavar="VAR=VAL",
                       help="Override a model parameter of the candidate, when it is a program (repeatable)")
    _requires(p_cmp, "--window", "--planes")
    _requires(p_cmp, "--max-loops", "--planes")
    p_cmp.set_defaults(func=cmd_compare)

    p_fit = sub.add_parser("fit", help="Pose two parts and measure interference, clearance, mate windows, insertion")
    p_fit._negative_number_matcher = SIGNED_NUMBER_LIST          # --offset -5,0,0
    p_fit.add_argument("a", help="First part (STEP or build123d source); the fixed one")
    p_fit.add_argument("b", help="Second part, posed by --mate, --map or --offset/--spin")
    p_fit.add_argument("--offset", default=None, metavar="X,Y,Z", help="Translation of B in mm (default 0,0,0)")
    p_fit.add_argument("--spin", type=float, default=None, help="Rotation of B in degrees about --spin-axis (default 0)")
    p_fit.add_argument("--spin-axis", default=None, choices=["x", "y", "z"], help="Axis of the --spin rotation (default z)")
    p_fit.add_argument("--map", nargs="+", action="extend", metavar="KEY=VALUE", default=None,
                       help="Pose B by axis=x|y|z spin=DEG offset=x,y,z: a turn about the axis, then the offset "
                            "(instead of --offset/--spin)")
    p_fit.add_argument("--mate", action="append", metavar="NAME", default=None,
                       help="Pose B from the datums both parts declare for this mate and measure its window "
                            "(repeatable; the first poses, the rest are checked against it)")
    p_fit.add_argument("--a-mates", default=None, metavar="PATH",
                       help="Where part A declares its mates (toml or folder; default: searched upward from A)")
    p_fit.add_argument("--b-mates", default=None, metavar="PATH",
                       help="Where part B declares its mates (toml or folder; default: searched upward from B)")
    p_fit.add_argument("--window", action="append", metavar="NAME=x0,y0,z0,x1,y1,z1", help="Mate window (repeatable)")
    p_fit.add_argument("--mates-from", default=None, metavar="PROJECT", help="Read [mates] windows from a project's maceff-agentcad.toml")
    p_fit.add_argument("--sweep", default=None, choices=["x", "y", "z"], help="Insertion sweep axis")
    p_fit.add_argument("--travel", type=float, default=None, help="With --sweep: insertion sweep travel in mm (default 10)")
    p_fit.add_argument("--sweep-steps", type=int, default=None, help="With --sweep: positions along the insertion sweep (default 10)")
    p_fit.add_argument("--screw", metavar="SIZE", default=None,
                       help="Also follow a metric screw through both parts: M3 says where their holes line up, whether it goes "
                            "through and how long it must be; M3x12 what one of that length does")
    p_fit.add_argument("--screws", type=int, default=None, metavar="N",
                       help="With --screw: how many of them hold the pair; the fit fails where fewer places take the screw and hold it")
    p_fit.add_argument("--step", type=float, default=None,
                       help="Surface sampling spacing in mm for window clearances and contacts "
                            "(default: part A's diagonal / 100)")
    p_fit.add_argument("--contact-mm", type=float, default=0.05,
                       help="Report where the surfaces come within this distance, as regions "
                            "(default 0.05; a negative value skips it)")
    p_fit.add_argument("--allow", type=float, default=0.0, help="Interference tolerated before the command fails (mm^3)")
    p_fit.add_argument("-o", "--output-dir", default=None, help="Renders and fit.json go here")
    p_fit.add_argument("--record", metavar="PROJECT", nargs="*", action="extend", default=None,
                       help="Record the fit (time, both parts' parameters, verdict) in the print manifest of each "
                            "PROJECT; with no PROJECT, in both parts' own projects")
    p_fit.add_argument("--a-define", action="append", metavar="VAR=VAL", help="Override a parameter of part A (repeatable)")
    p_fit.add_argument("--b-define", action="append", metavar="VAR=VAL", help="Override a parameter of part B (repeatable)")
    p_fit.add_argument("--printed", metavar="LIBRARY", default=None,
                       help="Also say what is left of each window's gap once both parts are printed, by the sizes measured on "
                            "prints in this library or project (maceff_agentcad records measured)")
    p_fit.add_argument("--printer", metavar="NAME", default=None, help="With --printed: only prints from this printer")
    p_fit.add_argument("--material", metavar="NAME", default=None, help="With --printed: only prints in this material")
    _requires(p_fit, "--printer", "--printed")
    _requires(p_fit, "--material", "--printed")
    _requires(p_fit, "--spin-axis", "--spin")
    _requires(p_fit, "--travel", "--sweep")
    _requires(p_fit, "--sweep-steps", "--sweep")
    _requires(p_fit, "--a-mates", "--mate")
    _requires(p_fit, "--b-mates", "--mate")
    p_fit.set_defaults(func=cmd_fit)


def _register_viewers(sub, groups):
    p_gallery = sub.add_parser("gallery", help="Build or check a static gallery of project viewers")
    sub_gallery = p_gallery.add_subparsers(dest="gallery_cmd", required=True)
    groups["gallery"] = sub_gallery
    p_gb = sub_gallery.add_parser("build", help="Build the gallery page and copy the viewers under it")
    p_gb.add_argument("-o", "--output", default="site", help="Gallery folder (default: site)")
    p_gb.add_argument("--projects", nargs="*", action="extend", default=None, help="Project folder globs (default: every project under designs_dir)")
    p_gb.add_argument("--designs-dir", default=None, help="Designs directory to scan when --projects is not given")
    p_gb.add_argument("--title", default="maceff_agentcad gallery", help="Page title (default: maceff_agentcad gallery)")
    p_gb.add_argument("--no-copy", action="store_true", help="Link the viewers in place instead of copying them")
    p_gb.add_argument("--max-mb", type=float, default=200.0, help="Size budget for copied viewers (default 200)")
    p_gb.set_defaults(func=cmd_gallery_build)
    p_gc = sub_gallery.add_parser("check", help="Verify every link and thumbnail of a built gallery")
    p_gc.add_argument("gallery_dir", help="A gallery folder written by `maceff_agentcad gallery build`")
    p_gc.set_defaults(func=cmd_gallery_check)

    p_viewer = sub.add_parser("viewer", help="Regenerate HTML viewer from project files")
    p_viewer.add_argument("project", help="Project name (folder under designs_dir) or path")
    p_viewer.add_argument("--tag", default=None, help="Regenerate the viewer of a frozen tag (tags/<tag>/index.html)")
    p_viewer.add_argument("--artifact", metavar="DIR", default=None,
                          help="Write a page fragment plus its files and files.json into DIR for an artifact host that supplies the document shell")
    p_viewer.add_argument("--title", default=None, help="Artifact title (default: the project name)")
    p_viewer.set_defaults(func=cmd_viewer)

    p_check = sub.add_parser("check", help="Check HTML viewer for JS errors")
    p_check.add_argument("html_file", help="Path to a page, or a project (name or folder) for its index.html")
    p_check.add_argument("-t", "--timeout", type=_milliseconds, default=10000, help="Timeout in ms (default: 10000)")
    p_check.set_defaults(func=cmd_check)


def _register_session(sub, groups):
    p_session = sub.add_parser("session", help="Manage design sessions (iterative feedback loop)")
    sub_session = p_session.add_subparsers(dest="session_command")
    groups["session"] = sub_session

    p_ss = sub_session.add_parser("start", help="Start a new design session")
    p_ss.add_argument("project", help="Project name (folder under designs_dir) or path")
    p_ss.add_argument("--engine", help="Override project's default engine")
    p_ss.add_argument("--max-iter", type=int, default=10, help="Max iterations (default: 10)")
    p_ss.add_argument("-D", "--define", action="append", metavar="VAR=VAL",
                      help="Model parameter override applied to every iteration (repeatable)")
    p_ss.add_argument("--no-archive", action="store_true",
                      help="With --force: discard the previous record instead of archiving it")
    p_ss.add_argument("-f", "--force", action="store_true",
                      help="Overwrite an existing un-finalized session")
    p_ss.set_defaults(func=cmd_session_start)
    _requires(p_ss, "--no-archive", "--force")

    p_si = sub_session.add_parser("iterate", help="Add iteration: render source file, record")
    p_si.add_argument("project", help="Project name or path")
    p_si.add_argument("source_file", help="Path to CAD source file for this iteration")
    p_si.add_argument("-D", "--define", action="append", metavar="VAR=VAL",
                      help="Override a model parameter for this iteration only (repeatable)")
    p_si.add_argument("--all", action="store_true",
                      help="Also iterate every part subproject the project declares, with the same source")
    p_si.set_defaults(func=cmd_session_iterate)

    p_sr = sub_session.add_parser("reopen", help="Continue a finalized session (numbering carries on)")
    p_sr.add_argument("project", help="Project name or path")
    p_sr.set_defaults(func=cmd_session_reopen)

    p_st = sub_session.add_parser("tag", help="Freeze the latest iteration under tags/<name>/ for a review")
    p_st.add_argument("project", help="Project name or path")
    p_st.add_argument("tag", help="Tag name (a plain folder name, e.g. draft1)")
    p_st.add_argument("--note", default=None, help="What the tag is for")
    p_st.set_defaults(func=cmd_session_tag)

    p_sn = sub_session.add_parser("note", help="Add analysis note to current iteration")
    p_sn.add_argument("project", help="Project name or path")
    p_sn.add_argument("text", help="Note text")
    p_sn.set_defaults(func=cmd_session_note)

    p_sf = sub_session.add_parser("finalize", help="Finalize session: STL exports + HTML viewer")
    p_sf.add_argument("project", help="Project name or path")
    p_sf.add_argument("--all", action="store_true", help="Also finalize every declared part subproject")
    p_sf.add_argument("--export-all", action="store_true",
                      help="Re-export every iteration instead of reusing exports already on disk")
    p_sf.set_defaults(func=cmd_session_finalize)

    p_sst = sub_session.add_parser("status", help="Show session state")
    p_sst.add_argument("project", help="Project name or path")
    p_sst.set_defaults(func=cmd_session_status)


_REGISTRARS = (
    _register_render_export,
    _register_projects,
    _register_probe,
    _register_gcode,
    _register_compare_fit,
    _register_viewers,
    _register_session,
)


def _register_command_modules(sub, groups, packages):
    """Let each module in ``packages`` add commands; report and skip a module that fails."""
    for package in packages:
        for info in sorted(pkgutil.iter_modules(package.__path__), key=lambda m: m.name):
            name = f"{package.__name__}.{info.name}"
            try:
                module = importlib.import_module(name)
                register = getattr(module, "register", None)
                if callable(register):
                    register(sub, groups)
            except Exception as e:  # a broken command module must not take the whole CLI down
                print(f"Warning: command module {name} was skipped: {type(e).__name__}: {e}", file=sys.stderr)


def build_parser(command_packages=None):
    """The whole command tree. ``command_packages`` defaults to ``maceff_agentcad.commands``."""
    parser = argparse.ArgumentParser(
        prog="maceff_agentcad",
        description="Agentic feedback loop for parametric 3D CAD design",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command")
    groups = {}
    for register in _REGISTRARS:
        register(sub, groups)
    if command_packages is None:
        from maceff_agentcad import commands
        command_packages = [commands]
    _register_command_modules(sub, groups, command_packages)
    return parser


def _joined(argv):
    """``--up -z`` as ``--up=-z``: argparse takes a word that starts with a dash for another flag."""
    out = []
    for word in argv:
        if out and out[-1] == "--up" and re.match(r"-([xyz]$|[\d.])", word, re.I):
            out[-1] += "=" + word
        else:
            out.append(word)
    return out


def main(argv=None):
    try:
        try:
            _main(argv)
        finally:
            if sys.stdout is not None:     # the caller may have closed it (`>&-`)
                sys.stdout.flush()     # here, and not at the end of Python, where nobody can answer for it
    except OSError as e:               # what was printed did not all get out
        if not isinstance(e, BrokenPipeError) and e.errno != errno.ENOSPC:
            raise
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())      # or Python tries once more at its end
        if isinstance(e, BrokenPipeError):
            sys.exit(141)              # the reader has seen enough (`| head`): what a shell reports of a closed pipe
        print(f"Error: {e.strerror}", file=sys.stderr)
        sys.exit(1)


def _main(argv):
    parser = build_parser()
    args = parser.parse_args(_joined(sys.argv[1:] if argv is None else argv))
    if not args.command:
        parser.print_help()
        sys.exit(0)
    if args.command == "session" and not getattr(args, "session_command", None):
        parser.parse_args(["session", "--help"])
    _say_ignored(args)
    from maceff_agentcad import outputs
    from maceff_agentcad.gcode.bgcode import BadMagic, BGCodeError, ChecksumMismatch
    from maceff_agentcad.params import BadValue
    from maceff_agentcad.textfile import FileError
    try:
        for name, value in vars(args).items():       # float() reads nan and inf, which no option means
            if isinstance(value, float) and not math.isfinite(value):
                raise BadValue(f"--{name.replace('_', '-')} {value}: a finite number is needed")
        if (getattr(args, "show", None) or 0) < 0:
            raise BadValue(f"--show {args.show}: a count of lines is 0 or more")
        outputs.refuse(args)
        rc = args.func(args)
    except BadValue as e:              # an option with a value it does not take
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(2)
    except BGCodeError as e:           # a sliced file that is not what it says it is: a message, not a traceback
        hint = (" (not a binary G-code file: gcode info and gcode thumbnails read only .bgcode)" if isinstance(e, BadMagic)
                else " (gcode decode and gcode info read past a checksum with --no-verify)"
                if isinstance(e, ChecksumMismatch) else "")
        print(f"Error: {getattr(args, 'file', '')}: {e}{hint}", file=sys.stderr)
        sys.exit(1)
    except FileError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    except OSError as e:               # no room, no permission, or a place the command line names
        said = outputs.failed(e, args)
        if said is None:
            raise
        print(f"Error: {said}", file=sys.stderr)
        sys.exit(1)
    if isinstance(rc, int) and rc:     # a command may return an exit status (gcode check: 1 on an error)
        sys.exit(rc)


def old_name_main(argv=None):
    """The `agentcad` command: the name this tool had before it became maceff-agentcad. It is deprecated and
    goes in the next release. It says so once, on stderr so a caller reading stdout sees the same output, and
    runs the command as given."""
    print("agentcad is now maceff_agentcad; the old name is deprecated and will be removed in the next release.",
          file=sys.stderr)
    main(argv)
