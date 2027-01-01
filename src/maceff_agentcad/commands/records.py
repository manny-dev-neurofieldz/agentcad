"""``maceff_agentcad records check``: read a library's or a project's records and check their structured fields.
``maceff_agentcad records measured``: by how much the prints they record missed their designs."""

import json
import sys
from datetime import date


def _fail(message, status):
    print(f"Error: {message}", file=sys.stderr)
    return status


def cmd_records_check(args):
    from maceff_agentcad import records as recmod

    try:
        as_of = date.fromisoformat(args.as_of) if args.as_of else date.today()
    except ValueError:
        return _fail(f"--as-of {args.as_of!r} is not a date (YYYY-MM-DD)", 2)
    if args.stale_days < 0:
        return _fail(f"--stale-days {args.stale_days} is not a whole number of days, 0 or more", 2)
    try:
        found = recmod.load(recmod.place(args.path))
    except (FileNotFoundError, ValueError) as e:
        return _fail(str(e), 2)
    if not (found.parts or found.jobs or found.fits or found.problems):
        return _fail(f"no part, job or fit records under {args.path}", 2)
    found.problems.extend(recmod.stale_jobs(found, args.stale_days, as_of))
    found.problems.extend(recmod.future_days(found, max(as_of, date.today())))
    if args.json:
        print(found.to_json())
    else:
        print("\n".join(recmod.summary(found)))
    return 1 if found.errors() else 0


def cmd_records_measured(args):
    from maceff_agentcad import records as recmod

    try:
        found = recmod.load(recmod.place(args.path))
    except (FileNotFoundError, ValueError) as e:
        return _fail(str(e), 2)
    every = recmod.misses(found)
    groups = recmod.misses(found, args.printer or "", args.material or "")
    if found.errors():
        print(f"Warning: the records have {len(found.errors())} error(s), and a size that can't be read is left out: "
              "maceff_agentcad records check names them", file=sys.stderr)
    if not every:
        return _fail(f"no job under {args.path} has a size measured on its print ([[item.measured]]); {recmod.MEASURE_FIRST}", 2)
    if not groups:
        known = sorted({f"{g['printer'] or 'no printer named'}, {g['material'] or 'no material named'}" for g in every})
        asked = " ".join(f"--{k} {v!r}" for k, v in (("printer", args.printer), ("material", args.material)) if v)
        return _fail(f"no size measured on a print with {asked}; there are: {'; '.join(known)}", 2)
    if args.json:
        print(json.dumps({"schema": "maceff_agentcad.measured/1", "root": found.root, "groups": groups,
                          "compensations": recmod.compensations(groups)}, indent=2))
    else:
        print("\n".join(recmod.told_misses(groups)))
    return 0


def register(subparsers, groups):
    group = subparsers.add_parser(
        "records", help="Part, job and fit records: read them and check their structured fields")
    group.set_defaults(func=lambda args: _fail("name a subcommand: check, measured", 2))
    sub = group.add_subparsers(dest="records_command")
    groups["records"] = sub

    p = sub.add_parser("check", help="Check every record under a library or project folder, or one record file")
    p.add_argument("path", help="A library or project folder, a project's name, or one part.toml, job.toml or *.print.json manifest")
    p.add_argument("--json", action="store_true",
                   help="Print what was read and every problem as JSON (schema maceff_agentcad.records/1)")
    p.add_argument("--stale-days", type=int, default=14, metavar="N",
                   help="Warn about a job staged more than N days before the day asked about that has neither "
                        "a print date nor a cancelled verdict (default: 14)")
    p.add_argument("--as-of", metavar="DATE",
                   help="The day the staged jobs' age is counted to, YYYY-MM-DD (default: today)")
    p.set_defaults(func=cmd_records_check)

    p = sub.add_parser("measured", help="By how much prints missed their design, per printer and material: holes, outsides, heights")
    p.add_argument("path", help="A library or project folder, a project's name, or one job.toml")
    p.add_argument("--printer", metavar="NAME", help="Only prints from this printer, as [job] printer words it")
    p.add_argument("--material", metavar="NAME", help="Only prints in this material, as [job] material words it")
    p.add_argument("--json", action="store_true", help="Print the groups and their sizes as JSON (schema maceff_agentcad.measured/1)")
    p.set_defaults(func=cmd_records_measured)
