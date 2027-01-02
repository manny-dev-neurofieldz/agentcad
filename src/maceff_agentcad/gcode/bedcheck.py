"""What a sliced file lays outside the bed: a brim, a skirt, a support or a part past the edge.

The slicer refuses a part that leaves the bed and says nothing of a skirt or a brim that does. ``run`` reads every
extrusion back and compares it with the ``bed_shape`` the file was sliced with. What the start and end G-code push out
is left out: a printer's purge line belongs beside the bed."""

from dataclasses import dataclass, field
from typing import Dict, List

from maceff_agentcad.findings import Finding

RULE = "on_the_bed"
SOURCE = "the file's bed_shape"
#: How far past the edge the middle of a line may be, in mm: the rounding of a circle's outline, and of the moves.
TOLERANCE = 0.05
FIX = {"Skirt/Brim": "a narrower brim_width, or skirts = 0; staged by maceff_agentcad, a brim gets its room"}


@dataclass
class BedCheck:
    findings: List[Finding] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)


def check(model, config: Dict[str, str]) -> BedCheck:
    """The findings on a parsed file (``gcode.model``): one for each kind of line that leaves the bed, or one that
    says all stays on it."""
    from maceff_agentcad.targets import TargetError
    from maceff_agentcad.targets.prusaslicer import _hull, _inside, bed_of
    if not model.paths:
        return BedCheck([Finding("something to print", "warning", "no line of filament was read", "a file that prints", "", "the file itself",
                                 rule="prints", layer="the file itself",
                                 message="the file has moves, but no filament was read from any: it lays none, or is written in a way not "
                                         "known here." if model.unread else "the file prints nothing: no move in it lays filament.",
                                 fix="slice it again; what is said of its settings is not about a print")])
    if not model.features_known:
        return BedCheck(notes=["on the bed: not checked: the file does not say which lines are the start G-code's"])
    try:
        outline = bed_of(config).outline
    except TargetError as e:
        return BedCheck(notes=[f"on the bed: not checked: {e}"])
    xs, ys = [x for x, _ in outline], [y for _, y in outline]
    bed = min(xs), max(xs), min(ys), max(ys)
    lines: Dict[str, list] = {}
    for path in model.paths:
        if path.layer >= 0 and path.feature != "Custom":
            lines.setdefault(path.feature, []).extend(path.points)
    if not lines:
        return BedCheck(notes=["on the bed: not checked: the file lays nothing down"])
    out = BedCheck()
    for feature, points in lines.items():
        outside = [p for p in _hull(points) if not _inside(outline, *p, TOLERANCE)]      # a bed has no hollow in it
        if not outside:
            continue
        px, py = [x for x, _ in outside], [y for _, y in outside]
        past = [(bed[0] - min(px), "left"), (max(px) - bed[1], "right"), (bed[2] - min(py), "front"), (max(py) - bed[3], "back")]
        where = [f"{far:.1f} mm past the {side}" for far, side in past if far > TOLERANCE] or ["past its round edge"]
        said = ", ".join(where)
        out.findings.append(Finding(
            "on the bed", "error", said, "on the bed", "", SOURCE, rule=RULE, layer=SOURCE,
            message=f"{feature} is laid outside the bed: {said} (x {bed[0]:g} to {bed[1]:g}, y {bed[2]:g} to {bed[3]:g}).",
            fix=FIX.get(feature, "move the parts inwards, or put fewer on the plate")))
    if not out.findings:
        out.findings.append(Finding("on the bed", "ok", "on the bed", "on the bed", "", SOURCE, rule=RULE, layer=SOURCE,
                                    message="on the bed: every line the slicer laid down is."))
    return out


def run(file, config: Dict[str, str]) -> BedCheck:
    """The whole read for ``gcode check``. A 3MF project holds no lines, and nothing is said of it."""
    from maceff_agentcad.gcode import bgcode, check as settings_check, model
    if settings_check.is_3mf(file):
        return BedCheck()
    return check(model.parse(bgcode.gcode_text(file)), config)
