"""``maceff_agentcad gcode compare``: two sliced files side by side."""

import json
import sys

from maceff_agentcad.gcode import compare, layertime, sliced, supports


def cmd_gcode_compare(args):
    """Compare two sliced files: time, filament, layers, supports, objects and the settings that differ.

    Exit status 0 whenever both files were read (a comparison gives no verdict), 1 when one could not be."""
    loaded = []
    for label, name in (("A", args.a), ("B", args.b)):
        try:
            s = sliced.load(name)
            supports.contact_distance_from(s.config)     # a contact distance that is not one: cannot be read
            loaded.append(s)
        except (OSError, ValueError) as e:        # BGCodeError is a ValueError
            reason = e.strerror if isinstance(e, OSError) and e.strerror else e
            print(f"Error: cannot read {label} ({name}): {reason}", file=sys.stderr)
    if len(loaded) < 2:
        return 1
    for label, s in zip("AB", loaded):
        if not s.model.paths:
            print(f"Warning: {label} ({s.path}) has no extrusion in it; is it a sliced file?", file=sys.stderr)
    if args.band_mm is not None and args.band_mm <= 0 or args.layer_time_factor <= 0:
        print("Error: --band-mm and --layer-time-factor must be positive", file=sys.stderr)
        return 2
    rec = compare.compare(loaded[0], loaded[1], min_area=args.min_area, band_mm=args.band_mm,
                          time_source=args.time_source, factor=args.layer_time_factor)
    if args.json:
        print(json.dumps(rec, indent=2))
    else:
        print("\n".join(compare.render_text(rec, all_settings=args.all_settings)))
    return 0


def register(subparsers, groups):
    from maceff_agentcad.cli import SLICED_FILE_HELP

    pg = groups["gcode"].add_parser(
        "compare", help="Two sliced files side by side: time, filament, layers, supports, objects, settings that differ")
    pg.add_argument("a", help=SLICED_FILE_HELP + " (the baseline)")
    pg.add_argument("b", help=SLICED_FILE_HELP + " (the one compared with A; every difference is B minus A)")
    pg.add_argument("--json", action="store_true",
                    help="Print the comparison record (schema maceff_agentcad.gcode.compare/1), every differing setting included")
    pg.add_argument("--all-settings", action="store_true",
                    help=f"List every differing setting, not the first {compare.SETTINGS_SHOWN}")
    pg.add_argument("--min-area", type=float, default=compare.DEFAULT_MIN_AREA,
                    help="Count only contact bands of at least this area in mm2 (default 1, as gcode supports; "
                         "smaller ones are reported apart)")
    pg.add_argument("--time-source", choices=("auto", "m73", "estimate"), default="auto",
                    help="Where layer times come from (as gcode summary); two files that would use different "
                         "sources are both read from the estimate")
    pg.add_argument("--band-mm", type=float, default=None,
                    help="Height of a layer-time band in mm (default: the taller file's height over 10, rounded up to 0.1)")
    pg.add_argument("--layer-time-factor", type=float, default=layertime.DEFAULT_FACTOR,
                    help="Flag a band whose mean layer time in B is shorter than in A by more than this factor "
                         f"(default {layertime.DEFAULT_FACTOR})")
    pg.set_defaults(func=cmd_gcode_compare)
