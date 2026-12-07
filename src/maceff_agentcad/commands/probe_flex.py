"""``maceff_agentcad probe flex``: a flat compliant part's strain, its stops and its pins, from a spec, with the cases the
model cannot settle named as such."""
import json
import sys
from pathlib import Path


def cmd_probe_flex(args):
    from maceff_agentcad import flex
    from maceff_agentcad.cli import _parse_defines

    try:
        flex._deps()
    except flex.FlexUnavailable as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    try:
        spec = flex.load_spec(Path(args.spec))
    except flex.SpecError as e:
        print(f"Error: --spec: {e}", file=sys.stderr)
        return 2
    if args.case is not None and args.case not in spec.cases:
        print(f"Error: --case {args.case}: the spec's cases are {', '.join(spec.cases)}", file=sys.stderr)
        return 2
    try:
        res = flex.run(Path(args.source), spec, _parse_defines(args.define) if args.define else None,
                       only_case=args.case, png_dir=Path(args.png) if args.png else None)
    except flex.SpecError as e:
        print(f"Error: --spec: {e}", file=sys.stderr)
        return 2
    except (ValueError, OSError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    print(json.dumps(res, indent=2, default=float) if args.json else "\n".join(flex.render(res)))
    unsettled = sum(1 for c in res["cases"].values() for r in c["results"] if not r["settled"])
    return 1 if unsettled else 0


def register(subparsers, groups):
    from maceff_agentcad.cli import DEFINE_HELP

    sub = groups["probe"]
    p = sub.add_parser("flex", help="Strain, stops and pins of a flat compliant part: linear plane stress on a pixel "
                                    "grid, unilateral gaps, rigid pins on a path; 'not settled' when the model cannot say")
    p.add_argument("source", help="build123d program or STEP file")
    p.add_argument("--spec", required=True, help="TOML: section plane and grid, held regions, loads, gaps, pins, "
                                                 "watches, materials, cases")
    p.add_argument("--case", help="Run only this case of the spec")
    p.add_argument("--png", metavar="DIR", help="Write a deformed-shape figure per result into DIR")
    p.add_argument("--json", action="store_true", help="Print the record as JSON")
    p.add_argument("-D", "--define", action="append", metavar="VAR=VAL", help=DEFINE_HELP)
    p.set_defaults(func=cmd_probe_flex)
