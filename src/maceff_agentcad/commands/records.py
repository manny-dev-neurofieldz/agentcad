"""``maceff_agentcad records check``: read a library's or a project's records and check their structured fields."""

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


def register(subparsers, groups):
    group = subparsers.add_parser(
        "records", help="Part, job and fit records: read them and check their structured fields")
    group.set_defaults(func=lambda args: _fail("name a subcommand: check", 2))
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
