"""``maceff_agentcad hardware``: the holes and pockets for a metric screw, its head, nut and washer, and a heat-set insert."""
import json
import sys


def cmd_hardware(args):
    from maceff_agentcad import hardware

    try:
        size = hardware.find(args.size)
        printed = None
        if args.printed:
            from maceff_agentcad import records
            printed = records.printed_change(args.printed, args.printer or "", args.material or "")
            if "hole" in printed["missing"]:
                raise ValueError(f"no hole was measured under {args.printed} on such a print; {records.MEASURE_FIRST}")
    except (ValueError, OSError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    found = hardware.sizes(size, printed)
    print(json.dumps(found, indent=2) if args.json else "\n".join(hardware.told(found)))
    return 0


def register(subparsers, groups):
    from maceff_agentcad.hardware import TABLE

    p = subparsers.add_parser("hardware", help="The holes and pockets for a metric screw, its head, nut and washer, and a heat-set insert")
    p.add_argument("size", help=f"The thread: {', '.join(TABLE)}")
    p.add_argument("--printed", metavar="LIBRARY", help="Also say what to draw, from the holes measured on earlier prints in this "
                                                        "library or project (maceff_agentcad records measured)")
    p.add_argument("--printer", metavar="NAME", help="With --printed: only prints from this printer")
    p.add_argument("--material", metavar="NAME", help="With --printed: only prints in this material")
    p.add_argument("--json", action="store_true", help="Print the sizes as JSON (schema maceff_agentcad.hardware/1)")
    from maceff_agentcad.cli import _requires        # here, not at import: the CLI imports this module
    _requires(p, "--printer", "--printed")
    _requires(p, "--material", "--printed")
    p.set_defaults(func=cmd_hardware)
