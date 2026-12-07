"""``maceff_agentcad probe datums`` and ``maceff_agentcad probe mates``: a part's posing facts, and the census of what in its
assembly occupies each of its voids.

They sit under the ``probe`` group with the other probes and share their conventions: a source (a build123d
program or a STEP file), ``-D VAR=VAL`` overrides for the part, ``--json`` for the record.
"""
import json
import sys
from pathlib import Path


def _defines(args):
    from maceff_agentcad.cli import _parse_defines

    return _parse_defines(args.define) if args.define else None


def cmd_probe_datums(args):
    """The posing facts of one part: bores and bosses by axis, windows, the box."""
    from maceff_agentcad import census, probe

    try:
        shape = probe.load_shape(Path(args.source), _defines(args))
    except (ValueError, OSError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    d = census.datums(shape)
    print(json.dumps(d, indent=2) if args.json else "\n".join(census.render_datums(d)))
    return 0


def cmd_probe_mates(args):
    """Each void of a part with the member of its assembly that occupies it, or none."""
    from maceff_agentcad import census

    if not args.with_:
        print("Error: --with: name at least one member of the assembly (PATH, PATH?KEY=VAL, PATH@DX,DY,DZ[/RX,RY,RZ], A|B)",
              file=sys.stderr)
        return 2
    try:
        slots = [census.parse_slot(s) for s in args.with_]
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    if args.near < 0:
        print(f"Error: --near {args.near:g}: a distance is 0 or more", file=sys.stderr)
        return 2
    try:
        res = census.census(Path(args.part), slots, near=args.near, part_defines=_defines(args))
    except (ValueError, OSError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    print(json.dumps(res, indent=2) if args.json else "\n".join(census.render_census(res)))
    return 0


def register(subparsers, groups):
    from maceff_agentcad.cli import DEFINE_HELP

    sub = groups["probe"]
    pd = sub.add_parser("datums", help="A part's posing facts: bores and bosses by axis and radius, windows, the box")
    pd.add_argument("source", help="build123d program or STEP file")
    pd.add_argument("--json", action="store_true", help="Print the record as JSON")
    pd.add_argument("-D", "--define", action="append", metavar="VAR=VAL", help=DEFINE_HELP)
    pd.set_defaults(func=cmd_probe_datums)

    pm = sub.add_parser("mates", help="The census: each bore and window of a part with the member that occupies it, "
                                      "or 'no counterpart found'; interference, layers, unposed members")
    pm.add_argument("part", help="The part whose voids are counted: build123d program or STEP file")
    pm.add_argument("--with", dest="with_", action="append", metavar="PATH[?KEY=VAL&...][@DX,DY,DZ[/RX,RY,RZ]][|ALT]",
                    help="A member of the assembly, as modelled, moved by @DX,DY,DZ, or turned first by /RX,RY,RZ "
                         "(degrees about X, then Y, then Z); A|B names alternatives for one slot, each judged against "
                         "the same features (repeatable)")
    pm.add_argument("--near", type=float, default=1.0,
                    help="A member within this distance of a feature's walls with nothing inside it is listed beside "
                         "the feature; only material inside counts as its counterpart (mm, default 1)")
    pm.add_argument("--json", action="store_true", help="Print the census as JSON")
    pm.add_argument("-D", "--define", action="append", metavar="VAR=VAL", help=DEFINE_HELP)
    pm.set_defaults(func=cmd_probe_mates)
