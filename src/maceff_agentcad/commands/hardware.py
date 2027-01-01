"""``maceff_agentcad hardware``: the holes and pockets for a metric screw, its head, nut and washer, and a heat-set insert; with
``--part``, what that screw does in the holes of a part, or without a size which screws they would suit."""
import json
import sys
from pathlib import Path


def cmd_hardware(args):
    from maceff_agentcad import hardware

    try:
        if args.size is None:
            if not args.part:
                raise ValueError(f"name a size ({', '.join(hardware.TABLE)}), or give a part with --part to see which of them its holes would suit")
            if args.over is not None:
                raise ValueError("--over says what lies under the head of a screw of some length: name that screw, as M3x12")
            size = long = None
        else:
            size, long = hardware.find(args.size), hardware.length(args.size)
        printed = None
        if args.printed:
            from maceff_agentcad import records
            printed = records.printed_change(args.printed, args.printer or "", args.material or "")
            if "hole" in printed["missing"]:
                raise ValueError(records.no_hole_measured(args.printed, printed))
        if args.part:
            from maceff_agentcad import holes, probe
            from maceff_agentcad.cli import _parse_defines
            if Path(args.part).suffix.lower() not in (".step", ".stp", ".py"):
                raise ValueError(f"--part {args.part}: holes are read from a STEP file or a build123d program; a mesh has none that can "
                                 "be measured exactly")
            shape = probe.load_shape(Path(args.part), defines=_parse_defines(args.define) if args.define else None)
            read = holes.read_holes(shape)
            if read is None:
                raise ValueError(f"{args.part} has too many faces for its holes to be told one by one")
            found = {**(hardware.in_part(args.size, read, printed, over=args.over or 0.0) if size else hardware.every_size(read, printed)),
                     "part": str(args.part)}
    except (ValueError, OSError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    if not args.part:
        found = hardware.sizes(size, printed)
        if long and not args.json:
            print(f"{args.size}: the length changes none of these sizes; with --part it is followed through the holes of a part")
    told = hardware.told_in_part if args.part else hardware.told
    print(json.dumps(found, indent=2) if args.json else "\n".join(told(found)))
    return 0


def register(subparsers, groups):
    from maceff_agentcad.hardware import TABLE

    p = subparsers.add_parser("hardware", help="The holes and pockets for a metric screw, its head, nut and washer, and a heat-set insert")
    p.add_argument("size", nargs="?", help=f"The thread: {', '.join(TABLE)}; with --part also a screw of a length, as M3x12, or left out to see "
                                         "which of these sizes each hole would suit")
    p.add_argument("--part", metavar="PART", help="Instead say what this screw does in each hole of a part (a STEP file or a build123d program): "
                                                  "passes, binds, can cut its thread; which heads, nuts and inserts its pockets take; and how far a screw "
                                                  "of that length gets")
    p.add_argument("--over", type=float, metavar="MM", help="With --part and a length: this much of another part lies under the screw's head, which then sits on that")
    p.add_argument("-D", "--define", action="append", metavar="VAR=VAL", help="With --part: override a parameter of the program (repeatable)")
    p.add_argument("--printed", metavar="LIBRARY", help="Also say what to draw, or with --part judge the holes as they come out, from the holes measured on earlier prints in this "
                                                        "library or project (maceff_agentcad records measured)")
    p.add_argument("--printer", metavar="NAME", help="With --printed: only prints from this printer")
    p.add_argument("--material", metavar="NAME", help="With --printed: only prints in this material")
    p.add_argument("--json", action="store_true", help="Print it as JSON (schema maceff_agentcad.hardware/1, with --part maceff_agentcad.hardware.part/1, without a size maceff_agentcad.hardware.every/1)")
    from maceff_agentcad.cli import _requires        # here, not at import: the CLI imports this module
    _requires(p, "--define", "--part")
    _requires(p, "--over", "--part")
    _requires(p, "--printer", "--printed")
    _requires(p, "--material", "--printed")
    p.set_defaults(func=cmd_hardware)
