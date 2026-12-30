"""``maceff_agentcad variants``: one parameter of a program swept over the values given, each build measured, and a sweep
that moves nothing refused."""
import json
import sys
from pathlib import Path


def cmd_variants(args):
    from maceff_agentcad import variants
    from maceff_agentcad.cli import _parse_defines

    try:
        res = variants.sweep(Path(args.source), args.sweep, _parse_defines(args.define) if args.define else None,
                             tuple(args.measure) if args.measure else variants.MEASURES)
    except (ValueError, OSError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    print("\n".join(variants.render(res)))
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(json.dumps(res, indent=2), encoding="utf-8")
        print(f"variants.json: {args.output}")
    return 0 if res["moves"] else 1


def register(subparsers, groups):
    from maceff_agentcad.cli import DEFINE_HELP
    from maceff_agentcad.variants import MEASURES

    p = subparsers.add_parser("variants", help="Sweep one parameter of a build123d program over the values given; "
                                               "measure each build, say how each measure moves, refuse a sweep that "
                                               "moves nothing")
    p.add_argument("source", help="build123d program with a build(**params) function")
    p.add_argument("--sweep", required=True, metavar="NAME=V1,V2,...",
                   help="The parameter and the values to build it at (two or more)")
    p.add_argument("--measure", action="append", choices=MEASURES,
                   help="Measure only this (repeatable; default: all of volume, area, size, solids, centroid, inertia)")
    p.add_argument("-o", "--output", metavar="FILE", help="Write the record as JSON (schema maceff_agentcad.variants/1)")
    p.add_argument("-D", "--define", action="append", metavar="VAR=VAL", help=DEFINE_HELP)
    p.set_defaults(func=cmd_variants)
