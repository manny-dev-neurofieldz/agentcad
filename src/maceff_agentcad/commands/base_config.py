"""``maceff_agentcad base-config`` and ``base-audit``: a PrusaSlicer base configuration built from named presets,
and the check of one for keys the presets do not give."""

import json
import sys
from pathlib import Path


def _refuse(message):
    print(f"Error: {message}", file=sys.stderr)
    return 2


def _context(args):
    """(program, bundle, defaults, names, slicer version) for the flags both commands take; TargetError says what
    to change."""
    from maceff_agentcad.targets import TargetError, prusaslicer_config as pconfig
    from maceff_agentcad.targets import prusaslicer_presets as presets
    from maceff_agentcad.targets.prusaslicer import slicer_program
    from maceff_agentcad.targets.prusaslicer_conditions import check_names

    if args.target != "prusaslicer":
        raise TargetError(f"--target {args.target}: only prusaslicer builds a configuration from named presets "
                          f"(`maceff_agentcad targets` lists what each target does)")
    program = slicer_program()
    bundle = presets.Bundle.load(presets.find_bundle(args.bundle, args.vendor))
    if args.defaults:
        defaults = pconfig.load(args.defaults)
    elif program:
        defaults = presets.slicer_defaults(program)
    else:
        raise TargetError("no PrusaSlicer to ask for its default configuration: put prusa-slicer on PATH (or set "
                          "MACEFF_AGENTCAD_PRUSASLICER), or pass --defaults FILE, a configuration it exported")
    names = {"printer": args.printer, "print": args.print, "filament": args.filament}
    check_names(bundle, defaults, names)
    version = presets.slicer_version(program) if program else ""
    percent, percent_from = presets.percent_keys_for(program)
    return bundle, defaults, names, version, (percent, percent_from)


def _say_mismatches(found):
    """On stderr, what of the three presets does not belong together. The base is built and audited all the same:
    a print preset borrowed from another printer can be meant."""
    from maceff_agentcad.targets.prusaslicer_conditions import sentence

    for record in found:
        print(("note: " if "unread" in record else "Warning: ") + sentence(record), file=sys.stderr)


def cmd_base_config(args):
    from maceff_agentcad.targets import TargetError
    from maceff_agentcad.targets.prusaslicer_conditions import mismatches
    from maceff_agentcad.targets import prusaslicer_presets as presets

    try:
        bundle, defaults, names, version, (percent, percent_from) = _context(args)
        base = presets.build(bundle, defaults, names, percent)
        apart = mismatches(bundle, defaults, names)
        out = Path(args.output)
        stem = out.name[:-len(".ini")] if out.name.endswith(".ini") else out.name
        sidecar = out.with_name(stem + ".provenance.json")
        header = f"base configuration built by maceff_agentcad base-config from {bundle.path.name} {bundle.version}"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(presets.format_ini(base, header), encoding="utf-8")
        record = dict(presets.provenance(base, bundle, version, percent_from), mismatches=apart)
        sidecar.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n",
                           encoding="utf-8")
    except TargetError as e:
        return _refuse(e)
    except OSError as e:
        return _refuse(f"cannot write {args.output}: {e.strerror or e}")
    from_presets = sum(1 for v in base.source.values() if v.get("from") != "default")
    print(f"wrote {out} ({len(base.settings)} keys: {from_presets} from presets, "
          f"{len(base.settings) - from_presets} from the slicer default) and {sidecar.name}")
    for kind in presets.PRESET_TYPES:
        print(f"  {kind}: {names[kind]} (chain: {' <- '.join(reversed(base.presets[kind]['chain']))})")
    if base.dropped:
        print(f"  {len(base.dropped)} preset keys are not settings of this slicer and were not written")
    _say_mismatches(apart)
    return 0


def cmd_base_audit(args):
    from maceff_agentcad.targets import TargetError
    from maceff_agentcad.targets import prusaslicer_config as pconfig
    from maceff_agentcad.targets import prusaslicer_presets as presets
    from maceff_agentcad.targets.prusaslicer_conditions import mismatches

    try:
        bundle, defaults, names, _, (percent, _from) = _context(args)
        settings = pconfig.load(args.file)
        leaks, counts = presets.audit(settings, bundle, defaults, names, percent)
        apart = mismatches(bundle, defaults, names)
    except TargetError as e:
        return _refuse(e)
    absent = counts["absent"]
    if args.json:
        print(json.dumps({"file": Path(args.file).name, "leaks": [x.to_dict() for x in leaks],
                          "absent": [x.to_dict() for x in absent], "checked": counts["checked"],
                          "unowned": counts["unowned"], "mismatches": apart}, indent=2))
    else:
        for x in leaks:
            print(f"  leak: {x.key} = {x.found!r} in the file; expected {x.expected!r} "
                  f"(from {x.expected_from})")
        for x in absent:
            print(f"  absent: {x.key} (expected {x.expected!r}, from {x.expected_from}); the slicer would use its default")
        print(f"{Path(args.file).name}: {counts['checked']} preset keys checked, {len(leaks)} leak(s), "
              f"{len(absent)} absent; {counts['unowned']} keys no preset owns not judged")
    _say_mismatches(apart)
    return 1 if leaks or absent else 0


def _common(p):
    p.add_argument("--printer", required=True, help="Printer preset name in the vendor bundle")
    p.add_argument("--print", required=True, help="Print preset name in the vendor bundle")
    p.add_argument("--filament", required=True, help="Filament preset name in the vendor bundle")
    p.add_argument("--target", default="prusaslicer", help="Output target whose presets these are (default: prusaslicer)")
    p.add_argument("--bundle", help="The vendor bundle .ini, or a folder holding it (default: the slicer's own)")
    p.add_argument("--vendor", default="PrusaResearch", help="Vendor bundle name inside the folder (default: %(default)s)")
    p.add_argument("--defaults", help="A full default configuration to start from, instead of asking the slicer")


def register(subparsers, groups):
    p = subparsers.add_parser("base-config", help="Build a slicer base configuration from named presets, with provenance")
    _common(p)
    p.add_argument("-o", "--output", required=True, help="The .ini to write; FILE.provenance.json is written beside it")
    p.set_defaults(func=cmd_base_config)
    a = subparsers.add_parser("base-audit", help="List keys of a base configuration that the named presets do not give")
    a.add_argument("file", help="The base configuration to check (.ini, project 3MF, .gcode or .bgcode)")
    _common(a)
    a.add_argument("--json", action="store_true", help="Print the leaks as JSON")
    a.set_defaults(func=cmd_base_audit)
