"""The prusaslicer output target: a PrusaSlicer 3MF project from a job, and what PrusaSlicer wrote back.

Capabilities: ``write_job`` (a project 3MF and the placement sidecar), ``read_output`` (the settings a
``.bgcode``, a ``.gcode`` or a project 3MF carries), ``map_intent`` (the neutral ``[print]`` keys that
have a PrusaSlicer setting), ``printer_config`` (the bed and height of a configuration) and ``slice``
(the project sliced headless by PrusaSlicer's command line: ``prusa-slicer`` on PATH, or the program
``MACEFF_AGENTCAD_PRUSASLICER`` names; the output is named ``.bgcode`` or ``.gcode`` by its first bytes).

The settings a project carries are layered, and each layer can only change what the one below has:

1. the base configuration the user supplies (``job.options["base_config"]``, else ``base_config`` under
   ``[prusaslicer]`` in ``targets.toml`` in the maceff-agentcad user config folder);
2. the neutral intent, mapped (``map_intent``);
3. the native settings (``job.native``, from ``[slice]`` and ``[slice.prusaslicer]``), which win.

A key that layers 2 and 3 name and the base configuration does not carry is refused by name: a mistyped key
would otherwise be written as a setting nothing reads, and the project would silently not say what the designer
wrote. ``post_process`` is always written empty and the print-host family (credentials, addresses) is never
written. A job whose placement leaves the bed or the build height is refused before a file is written.
"""

import contextlib
import difflib
import errno
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from maceff_agentcad import printers
from maceff_agentcad.gcode import slicer_strings
from maceff_agentcad.targets import Job, OutputTarget, Reach, TargetError, Written, canonical, generic, layer_native
from maceff_agentcad.targets import prusaslicer_3mf as project
from maceff_agentcad.targets import prusaslicer_config as pconfig
from maceff_agentcad.targets import stamp
from maceff_agentcad.textfile import read_toml

USER_FILE = "targets.toml"
SLICER_ENV = "MACEFF_AGENTCAD_PRUSASLICER"
SLICE_TIMEOUT_S = 600
USER_KEYS = ("base_config",)

#: The neutral intent keys this target maps, and the PrusaSlicer settings each one sets.
MAPPED = {
    "layer_height": ("layer_height",),
    "walls": ("perimeters",),
    "infill_percent": ("fill_density",),
    "supports": ("support_material", "support_material_auto"),
}

#: Neutral keys that are not settings of the slicer, and why each is reported as not mapped.
NOT_MAPPED = {
    "material": "the filament profile in the base configuration carries the material",
    "abrasive": "the filament profile in the base configuration carries it; gcode check compares the two in the sliced file",
    "print_orientation": "orientation is the placement's job: the print pose and the build item transforms",
    "printer_profile": "names a printer profile; the base configuration is the printer",
    "filament_profile": "names a filament profile; the base configuration is the filament",
    "target": "names the output target; it is not a setting",
    "notes": "prose, not a setting",
}

#: The settings PrusaSlicer lets one object override (its Add settings menu for an object). A key outside
#: this list in a part's settings is refused: PrusaSlicer reads an object's keys against its own list.
PER_OBJECT_KEYS = frozenset({
    "layer_height", "perimeters", "top_solid_layers", "bottom_solid_layers", "fill_density", "fill_pattern",
    "support_material", "support_material_auto", "support_material_buildplate_only", "support_material_threshold",
    "support_material_style", "support_material_contact_distance",
})

#: How far outside the bed, or below it, a posed part may reach and still be on it (floating-point noise), in mm.
BED_TOLERANCE = 1e-3
#: At most this many offending instances are named in a refusal.
NAMED_IN_REFUSAL = 4


# --- the neutral intent, mapped ---------------------------------------------------------------------------

def _number(key: str, value: Any, low: float, high: Optional[float] = None, above: bool = False) -> float:
    ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    if ok and ((value > low) if above else (value >= low)) and (high is None or value <= high):
        return float(value)
    bounds = (f"over {low:g}" if above else f"at least {low:g}") + (f" and at most {high:g}" if high is not None else "")
    raise TargetError(f"[print] {key} must be a number {bounds}, not {value!r}")


def map_intent(intent: Dict[str, Any]) -> Tuple[Dict[str, str], List[str]]:
    """PrusaSlicer settings (in the form a configuration file spells them) for the neutral intent, and one note
    ``key: reason`` for every stated key that has no setting. TargetError for a value that is not usable."""
    settings: Dict[str, str] = {}
    if "layer_height" in intent:
        settings["layer_height"] = canonical(_number("layer_height", intent["layer_height"], 0, above=True))
    if "walls" in intent:
        walls = _number("walls", intent["walls"], 0)
        if walls != int(walls):
            raise TargetError(f"[print] walls must be a whole number, not {intent['walls']!r}")
        settings["perimeters"] = str(int(walls))
    if "infill_percent" in intent:
        settings["fill_density"] = canonical(_number("infill_percent", intent["infill_percent"], 0, 100)) + "%"
    if "supports" in intent:
        if not isinstance(intent["supports"], bool):
            raise TargetError(f"[print] supports must be true or false, not {intent['supports']!r}")
        settings["support_material"] = "1" if intent["supports"] else "0"
        if intent["supports"]:
            settings["support_material_auto"] = "1"      # generated where needed, not only for enforcers
    notes = [f"{key}: {NOT_MAPPED.get(key, 'this target has no setting for it')}"
             for key in sorted(intent) if key not in MAPPED]
    return settings, notes


# --- the settings a job writes ---------------------------------------------------------------------------

@dataclass
class Resolved:
    settings: Dict[str, str]                    # every setting of the project, as written
    objects: List[Dict[str, str]]               # per part, in job order: its own settings, as written
    conflicts: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)


def _text(key: str, spec: Any, base: Dict[str, str], notes: List[str]) -> Optional[str]:
    """The text to write for a setting, or None when it states no value. TargetError for a key the project must
    never carry or the base configuration does not have."""
    if pconfig.is_private(key):
        raise TargetError(f"{key} is never written: " + (
            "it names a program that runs on the machine that slices (post_process is always written empty)"
            if key == "post_process" else "it holds a credential or an address"))
    if key not in base:
        close = difflib.get_close_matches(key, list(base), n=3)
        raise TargetError(f"{key} is not a setting of the base configuration"
                          + (f" (did you mean {', '.join(close)}?)" if close else "")
                          + "; a native or mapped setting must name a key the base configuration carries")
    value = spec.get("value") if isinstance(spec, dict) else spec
    if value is None:
        notes.append(f"{key}: a range or a reason without a value is a check for gcode check, not a setting; not written")
        return None
    return _spelled_like(key, value, base[key])


#: Words a switch may be given as text; PrusaSlicer reads every one of them as 0.
_WORDS_FOR_SWITCHES = frozenset({"true", "false", "yes", "no", "on", "off"})


def _not_finite(text: str) -> bool:
    """Whether a value, or one of its values per extruder, is an infinity or not a number."""
    for item in text.split(","):
        with contextlib.suppress(ValueError):          # text, not a number
            if not math.isfinite(float(item.strip().rstrip("%"))):
                return True
    return False


def _is_numeric(base_value: str) -> bool:
    try:
        return all(math.isfinite(float(item.strip().rstrip("%"))) for item in base_value.split(","))
    except ValueError:
        return False


def _share(text: str) -> str:
    """An infill density with its percent sign: PrusaSlicer takes a bare 25 for 2500 % and a bare 0.25 for 25 %.
    TargetError for a bare number over 0 and up to 1, which could mean either."""
    try:
        value = float(text)
    except ValueError:
        return text                                    # it has its sign, or is not a number
    if 0 < value <= 1:
        raise TargetError(f"fill_density {text} could mean {value:g}% or {100 * value:g}%; write it with its percent "
                          f"sign, in quotes")
    return text.strip() + "%"


#: What PrusaSlicer reads as meant although its help doesn't list it, each tried with 2.9.6: a kept word, and 1 and 0
#: for switches that grew into a list. ``ensure_vertical_shell_thickness = 0`` isn't here: it becomes ``partial``.
_ALSO_TAKEN = {
    "support_material_style": {"tree"},
    "draft_shield": {"0", "1"},
    "gcode_label_objects": {"0", "1"},
    "ensure_vertical_shell_thickness": {"1"},
}


def _check_choice(key: str, text: str) -> None:
    """TargetError for a word that is not among a setting's choices: PrusaSlicer reads most of these as another choice,
    without a word (``Gyroid`` as stars). The list shipped with the package decides; the installed slicer is asked
    only about a word that is not in it, so a newer slicer's new choice is taken."""
    from maceff_agentcad.targets import prusaslicer_presets as presets
    shipped = presets.shipped_setting_choices()
    choices = shipped["choices"].get(key)
    if choices is None:
        return
    given = {item.strip() for item in text.split(",")} - _ALSO_TAKEN.get(key, set())
    if given <= set(choices):
        return
    whose, program = f"PrusaSlicer {presets.version_number(shipped['version'])}", slicer_program()
    live = presets.setting_choices(program).get(key) if program else None
    if live:
        choices, whose = live, "the installed PrusaSlicer"
    wrong = sorted(given - set(choices))
    if wrong:
        off = wrong[0] == "0" and "disabled" in choices          # false in the project
        close = ["disabled"] if off else difflib.get_close_matches(wrong[0].lower(), choices, n=1)
        raise TargetError(f"{key} has no choice {wrong[0]!r}" + (f" (did you mean {close[0]}?)" if close else "")
                          + f"; {whose} takes {', '.join(choices)}, and may read anything else as one of them "
                            f"without a word")


def _spelled_like(key: str, value: Any, base_value: str) -> str:
    """``value`` as PrusaSlicer spells this setting. A list of strings (filament_notes, filament_settings_id, ...;
    maceff_agentcad.gcode.slicer_strings) is written as its items, one per element of a TOML list or the one value, each
    quoted and escaped only when it needs to be: written bare, an empty value reads as no items and the slice fails
    where the start G-code indexes it. A value given already quoted is written as given. Any other setting with a
    line break in it is plain text (a multi-line start_gcode) and is written as the slicer writes a single string,
    its breaks and backslashes escaped; without one it is written as given, so a value copied from a configuration,
    where a break is already the two characters \\n, is not escaped twice. TargetError for a value the slicer would
    refuse: one that ends in a lone backslash."""
    if not slicer_strings.is_string_list(key, base_value):
        text = canonical(value)
        if "\n" in text or "\r" in text:
            return slicer_strings.escape_single(text)
        if slicer_strings.ends_in_lone_backslash(text):
            raise TargetError(f"{key} ends in a lone backslash, which PrusaSlicer refuses to load; write \\\\ for "
                              f"a backslash, or give the text with real line breaks to have it escaped")
        items = {item.strip().lower() for item in text.split(",")}       # one per extruder, or the one value
        if items & _WORDS_FOR_SWITCHES and set(base_value.split(",")) <= {"0", "1"}:
            raise TargetError(f"{key} is {text!r}, which PrusaSlicer reads as off; write "
                              + ("1 or 0 for each extruder" if "," in text else "true or false without quotes, or 1 or 0"))
        if _is_numeric(base_value) and _not_finite(text):
            raise TargetError(f"{key} is {text!r}, which is not a number a printer can use")
        if text != base_value:
            _check_choice(key, text)
        return _share(text) if key == "fill_density" else text
    if isinstance(value, (list, tuple)):
        return slicer_strings.join_list([canonical(v) for v in value])
    text = canonical(value)
    if len(text) >= 2 and text.startswith('"') and text.endswith('"'):
        return text                                    # already in the slicer's own spelling
    return slicer_strings.join_list([text])


def resolve(job: Job, base: Dict[str, str]) -> Resolved:
    """The settings of the project a job writes over ``base``: the mapped intent, then the native settings, the
    print-host family removed and ``post_process`` empty; each part's own settings. TargetError names what is wrong."""
    notes: List[str] = []
    mapped, _ = map_intent(job.intent)
    layered, conflicts = layer_native(mapped, job.native)
    settings = dict(base)
    for key, spec in layered.items():
        text = _text(key, spec, base, notes)
        if text is None and key in mapped:              # a range beside the intent: the intent's value stands
            text = _text(key, mapped[key], base, notes)
            notes[-1] = f"{key}: the native table states a range or a reason only; [print]'s value, {text}, is written"
        if text is not None:
            settings[key] = text
    withheld = pconfig.left_out(base)
    for key in withheld:
        settings.pop(key, None)
    for key in pconfig.NOT_IN_PROJECT:
        settings.pop(key, None)
    settings["post_process"] = ""
    if base.get("post_process", "").strip():
        notes.append("post_process: set in the base configuration; written empty")
    hosts = [k for k in withheld if k != "post_process"]
    if hosts:
        notes.append("left out of the project (credentials and addresses are never written): " + ", ".join(hosts))
    material, kind = job.intent.get("material"), base.get("filament_type", "").split(";")[0].split(",")[0].strip('" ')
    if material not in (None, "") and kind and str(material).strip().lower() != kind.lower():
        notes.append(f"material: [print] says {material}, the base configuration's filament_type is {kind}; "
                     f"the project carries the base configuration's filament")
    objects: List[Dict[str, str]] = []
    for part in job.parts:
        chosen: Dict[str, str] = {}
        for key in sorted(part.settings):
            if key not in PER_OBJECT_KEYS:
                raise TargetError(f"{part.name}: {key} cannot be set for one object in PrusaSlicer "
                                  f"(it can for: {', '.join(sorted(PER_OBJECT_KEYS))}); set it for the whole job")
            text = _text(key, part.settings[key], base, notes)
            if text is not None:
                chosen[key] = text
        objects.append(chosen)
    return Resolved(settings, objects, conflicts, notes)


# --- the bed -------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Bed:
    outline: Tuple[Tuple[float, float], ...]    # the bed's polygon, in the frame a 3MF build item places in
    height: float                               # the build height, mm
    label: str


def bed_of(config: Dict[str, str]) -> Bed:
    """The bed polygon (``bed_shape``), build height (``max_print_height``) and name a configuration describes.
    TargetError for a value that is not understood."""
    try:
        points = tuple((float(x), float(y)) for x, y in
                       (p.strip().split("x") for p in str(config["bed_shape"]).split(",")))
        if len(points) < 3:
            raise ValueError("fewer than three points")
        height = float(config["max_print_height"])
        printer = printers.from_slicer_config(config)
    except KeyError as e:
        raise TargetError(f"the configuration has no {e.args[0]}, which the bed check reads") from None
    except ValueError as e:
        raise TargetError(f"bed_shape ({config.get('bed_shape')}) or max_print_height "
                          f"({config.get('max_print_height')}) is not understood: {e}") from None
    return Bed(points, height, printer.label)


def _area(poly: Sequence[Tuple[float, float]]) -> float:
    return abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(poly, list(poly[1:]) + [poly[0]]))) / 2.0


def _hull(points) -> List[Tuple[float, float]]:
    """The convex hull of 2D points (Andrew's monotone chain), counter-clockwise."""
    pts = sorted(set(map(tuple, points)))
    if len(pts) <= 2:
        return pts

    def half(seq):
        chain: List[Tuple[float, float]] = []
        for p in seq:
            while len(chain) >= 2 and ((chain[-1][0] - chain[-2][0]) * (p[1] - chain[-2][1])
                                       - (chain[-1][1] - chain[-2][1]) * (p[0] - chain[-2][0])) <= 0:
                chain.pop()
            chain.append(p)
        return chain[:-1]
    return half(pts) + half(reversed(pts))


def _inside(poly: Sequence[Tuple[float, float]], x: float, y: float, eps: float) -> bool:
    """Whether a point is in the polygon or within ``eps`` of its edge."""
    inside = False
    n = len(poly)
    for i in range(n):
        (x0, y0), (x1, y1) = poly[i], poly[(i + 1) % n]
        dx, dy = x1 - x0, y1 - y0
        length2 = dx * dx + dy * dy
        t = 0.0 if length2 == 0 else max(0.0, min(1.0, ((x - x0) * dx + (y - y0) * dy) / length2))
        if (x - (x0 + t * dx)) ** 2 + (y - (y0 + t * dy)) ** 2 <= eps * eps:
            return True
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * dx / dy:
            inside = not inside
    return inside


#: PrusaSlicer's value of a first-layer setting that a configuration leaves out.
FIRST_LAYER_DEFAULTS = {"brim_width": "0", "brim_separation": "0", "brim_type": "outer_only", "raft_layers": "0",
                        "raft_expansion": "1.5", "raft_first_layer_expansion": "3", "support_material_spacing": "2.5",
                        "support_material_extrusion_width": "0.35",
                        "skirts": "1", "skirt_distance": "6", "skirt_height": "1", "draft_shield": "disabled",
                        "first_layer_extrusion_width": "200%", "first_layer_height": "0.35", "layer_height": "0.3",
                        "nozzle_diameter": "0.4"}


def reach_of(settings: Dict[str, str]) -> Reach:
    """How far past the parts the first layer of a slice with these settings goes. The brim is exact. A raft's reach
    isn't documented: this is what PrusaSlicer 2.9.6 laid at most round 2400 boxes that stand square to the bed. Round
    a part with a corner towards the bed's edge a raft grows a point, and can go more than twice as far. A skirt can
    be longer than it says where ``min_skirt_length`` asks for more loops. A value that is not a number counts as
    PrusaSlicer's own."""
    def value(key: str, of: float = 0.0) -> float:
        for text in (str(settings.get(key, "")), FIRST_LAYER_DEFAULTS[key]):
            text = text.split(",")[0].strip()
            try:
                return max(0.0, float(text[:-1]) / 100 * of if text.endswith("%") else float(text))
            except ValueError:
                continue
        return 0.0

    first = value("first_layer_height", value("layer_height"))
    line = value("first_layer_extrusion_width", first) or 1.5 * value("nozzle_diameter")
    brim, why, beyond = 0.0, "", ""
    if value("raft_layers") > 0:                    # then PrusaSlicer lays no brim
        brim = value("raft_expansion") + line / 2 + 0.15
        if value("raft_layers") > 1:                # a single one is the interface, which gets no wider first layer
            brim += value("raft_first_layer_expansion") + 0.45
        if settings.get("support_material_style", "grid") == "grid":        # it fills whole cells: one diagonal more
            width = value("support_material_extrusion_width", value("layer_height")) or value("nozzle_diameter")
            brim += math.sqrt(2) * (value("support_material_spacing") + width)
        brim = round(brim, 2)
        why = f"a raft (raft_layers {settings['raft_layers']})"
        beyond = "a raft grows a point beside a sharp corner of a part, past the room it has here"
    elif value("brim_width") > 0 and settings.get("brim_type", "outer_only") in ("outer_only", "outer_and_inner"):
        brim = value("brim_width") + value("brim_separation")
        why = f"a brim (brim_width {settings['brim_width']}" + (
            f", brim_separation {settings['brim_separation']})" if value("brim_separation") else ")")
    if value("skirts") < 1 or value("skirt_height") < 1:
        return Reach(brim, 0.0, why, beyond)
    skirt = value("skirt_distance") + value("skirts") * line
    shield = settings.get("draft_shield", "disabled") not in ("disabled", "0")      # then measured from the part
    return Reach(brim, max(0.0, skirt - brim) if shield else skirt, why, beyond)


def check_bed(instances: Sequence[Dict[str, Any]], meshes: Dict[str, Tuple[Any, Any]], bed: Bed,
              reach: Reach = Reach()) -> None:
    """Refuse a placement whose posed part is below the bed, higher than the printer prints or, with what the slicer
    lays round it, outside the bed's outline: TargetError naming the instances and how far they reach."""
    import numpy as np
    xs, ys = [p[0] for p in bed.outline], [p[1] for p in bed.outline]
    lo, hi = (min(xs), min(ys)), (max(xs), max(ys))
    rectangle = abs(_area(bed.outline) - (hi[0] - lo[0]) * (hi[1] - lo[1])) <= 1e-9 * max(1.0, _area(bed.outline))
    copies = Counter(inst["part"] for inst in instances)
    eps = BED_TOLERANCE
    problems: List[str] = []
    for inst in instances:
        T = np.asarray(inst["transform"], dtype=float)
        P = meshes[inst["part"]][0] @ T[:3, :3].T + T[:3, 3]
        a, b = P.min(axis=0), P.max(axis=0)
        who = inst["part"] if copies[inst["part"]] == 1 else f"{inst['part']} (copy {inst['copy']})"
        if a[2] < -eps:
            problems.append(f"{who} reaches {-a[2]:.2f} mm below the bed")
        if b[2] > bed.height + eps:
            problems.append(f"{who} is {b[2]:.1f} mm high in its pose, over the {bed.height:g} mm the printer prints")
        if rectangle:
            off = (a[0] - reach.part < lo[0] - eps or b[0] + reach.part > hi[0] + eps
                   or a[1] - reach.part < lo[1] - eps or b[1] + reach.part > hi[1] + eps)
        else:                                    # a footprint is inside a bed outline when its hull corners are
            ring = [(reach.part * math.cos(k * math.pi / 8), reach.part * math.sin(k * math.pi / 8))
                    for k in range(16)] if reach.part else [(0.0, 0.0)]
            off = not all(_inside(bed.outline, x + dx, y + dy, eps) for x, y in _hull(P[:, :2]) for dx, dy in ring)
        if off:
            beside = f" with {reach.part:g} mm more on each side for {reach.why}" if reach.part else ""
            problems.append(f"{who} covers x {a[0]:.1f} to {b[0]:.1f} and y {a[1]:.1f} to {b[1]:.1f} mm{beside}, off the bed "
                            f"(x {lo[0]:g} to {hi[0]:g}, y {lo[1]:g} to {hi[1]:g})")
    if problems:
        more = f"; and {len(problems) - NAMED_IN_REFUSAL} more" if len(problems) > NAMED_IN_REFUSAL else ""
        raise TargetError(f"the placement does not fit the bed of {bed.label}: "
                          + "; ".join(problems[:NAMED_IN_REFUSAL]) + more
                          + f" (fewer copies, another pose, {'less round the parts, ' if reach.part else ''}or a base "
                            f"configuration for a larger printer)")


# --- the base configuration the user supplies -------------------------------------------------------------

def user_base_config() -> Optional[Path]:
    """The base configuration named under ``[prusaslicer]`` in ``targets.toml`` in the maceff-agentcad user config
    folder, or None when the file or the key is absent. A relative path is relative to that folder."""
    path = printers.user_config_dir() / USER_FILE
    if path.is_dir():
        raise TargetError(f"{path} is a folder; the file of that name says what each target starts from")
    if not path.is_file():
        return None
    from maceff_agentcad.config import say_once, tomllib
    if tomllib is None:
        raise TargetError(f"{path} exists but this Python has no TOML reader (use Python 3.11 or install tomli); "
                          f"pass --base-config instead")
    try:
        data = read_toml(path)
    except OSError as e:
        raise TargetError(f"cannot read {path}: {e.strerror or e}") from None
    except ValueError as e:
        raise TargetError(str(e)) from None
    from maceff_agentcad.targets import list_targets
    loose = [name for name in data if not isinstance(data[name], dict) and name not in list_targets()]
    if loose:
        raise TargetError(f"{path}: {', '.join(loose)} is not read: a setting stands in the table of its target, "
                          f"as [prusaslicer]")
    for name in data:                            # it may be for a target of a newer version, or of the user's own
        if name not in list_targets():
            say_once(path, f"[{name}] is not read: the targets here are {', '.join(list_targets())}")
    table = data.get("prusaslicer", {})
    if not isinstance(table, dict):
        raise TargetError(f"{path}: [prusaslicer] must be a table")
    unknown = sorted(set(table) - set(USER_KEYS))
    if unknown:
        raise TargetError(f"{path}: unknown setting(s) in [prusaslicer]: {', '.join(unknown)} "
                          f"(known: {', '.join(USER_KEYS)})")
    value = table.get("base_config")
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        raise TargetError(f"{path}: base_config must be a path, in quotes")
    chosen = Path(value).expanduser()
    chosen = chosen if chosen.is_absolute() else path.parent / chosen
    if not chosen.is_file():
        raise TargetError(f"{path}: base_config names {chosen}, which is {'a folder' if chosen.is_dir() else 'not there'}")
    return chosen


def base_config_path(options: Dict[str, Any]) -> Path:
    """The base configuration of a job, from its options: the one the command line gave, else the user's
    default."""
    given = options.get("base_config")
    if given:
        return Path(given)
    default = user_base_config()
    if default is None:
        raise TargetError(
            "no base configuration: pass --base-config PATH (a PrusaSlicer .ini export, a project 3MF, or a "
            f".gcode or .bgcode it sliced), or set base_config under [prusaslicer] in {USER_FILE} in "
            f"{printers.user_config_dir()}. `maceff_agentcad base-config` makes one from the names of your presets")
    return default


# --- the target -------------------------------------------------------------------------------------------

def slicer_program() -> Optional[str]:
    """PrusaSlicer's command line: the program ``MACEFF_AGENTCAD_PRUSASLICER`` names, else ``prusa-slicer`` on PATH.
    None when neither is there (a name the variable gives that does not exist is not looked past)."""
    named = os.environ.get(SLICER_ENV)
    if named:
        return named if os.path.isfile(named) and os.access(named, os.X_OK) else None
    return shutil.which("prusa-slicer") or shutil.which("PrusaSlicer")


class PrusaSlicerTarget(OutputTarget):
    name = "prusaslicer"
    capabilities = frozenset({"write_job", "slice", "read_output", "map_intent", "printer_config"})
    job_options = ("base_config",)

    def available(self) -> bool:
        """Whether PrusaSlicer's command line is here to slice with; the other capabilities need nothing."""
        return slicer_program() is not None

    def unavailable_reason(self) -> str:
        return "" if self.available() else (f"no PrusaSlicer to slice with: put prusa-slicer on PATH, or name the "
                                            f"program in {SLICER_ENV}")

    def slice(self, project_file: Path, out_dir: Path) -> Path:
        """The project sliced headless, as ``<project stem>.bgcode`` or ``.gcode`` in ``out_dir``: which one the
        file's first bytes say (the configuration's ``binary_gcode`` decides what PrusaSlicer writes)."""
        from maceff_agentcad.gcode.bgcode import MAGIC
        program = slicer_program()
        if program is None:
            raise TargetError(self.unavailable_reason())
        project_file, out_dir = Path(project_file), Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        made = out_dir / f"{project_file.stem}.sliced"
        made.unlink(missing_ok=True)
        try:
            run = subprocess.run([program, "--export-gcode", "--output", str(made), str(project_file)],
                                 capture_output=True, encoding="utf-8", errors="replace", timeout=SLICE_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            made.unlink(missing_ok=True)
            raise TargetError(f"PrusaSlicer did not finish slicing {project_file.name} in {SLICE_TIMEOUT_S} s") from None
        if run.returncode != 0:
            made.unlink(missing_ok=True)
            said = [line for line in (run.stderr or run.stdout or "").splitlines() if line.strip()]
            raise TargetError(f"PrusaSlicer could not slice {project_file.name} (exit {run.returncode})"
                              + (f": {said[-1].strip()}" if said else ""))
        if not made.is_file() or made.stat().st_size == 0:
            made.unlink(missing_ok=True)
            raise TargetError(f"PrusaSlicer exited 0 but wrote nothing for {project_file.name}")
        with open(made, "rb") as f:
            head = f.read(len(MAGIC))
        final = made.with_suffix(".bgcode" if head == MAGIC else ".gcode")
        for stale in (made.with_suffix(".bgcode"), made.with_suffix(".gcode")):
            stale.unlink(missing_ok=True)          # an earlier slice of the other kind would read as this one
        made.replace(final)
        return final

    def _resolved(self, job: Job) -> Tuple[Path, Dict[str, str], Resolved]:
        base_path = base_config_path(job.options)
        base = pconfig.load(base_path)
        pconfig.check_complete(base, base_path.name)
        return base_path, base, resolve(job, base)

    def reach(self, job: Job) -> Reach:
        return reach_of(self._resolved(job)[2].settings)

    def write_job(self, job: Job, out_dir: Path) -> List[Path]:
        if not job.parts:
            raise TargetError("the job has no parts")
        names = Counter(part.name for part in job.parts)
        twice = sorted(n for n, k in names.items() if k > 1)
        if twice:
            raise TargetError(f"two parts are named {', '.join(twice)}: a project names its objects apart")
        base_path, base, resolved = self._resolved(job)
        meshes = {}
        for part in job.parts:
            try:
                meshes[part.name] = generic.mesh_of(part.stl)
            except (OSError, ValueError, struct.error) as e:    # a truncated binary STL raises struct.error
                raise TargetError(f"cannot read the mesh of {part.name} ({Path(part.stl).name}): {e}") from None
            if not len(meshes[part.name][1]):
                raise TargetError(f"the mesh of {part.name} ({Path(part.stl).name}) has no triangles")
        insts = generic.instances(job, meshes)
        check_bed(insts, meshes, bed_of(resolved.settings), reach_of(resolved.settings))
        out_dir = Path(out_dir)
        written = out_dir / f"{job.name}.3mf"
        sidecar = out_dir / f"{job.name}.placement.json"
        stamped = stamp.stamp_path(written)
        finals = [stamp.real_target(p) for p in (written, sidecar, stamped)]     # a link is written through
        tmps = [stamp.unique_name(f) for f in finals]                              # names nothing there has
        from maceff_agentcad import __version__

        def build(paths):
            project.write_project(paths[0], job, insts, meshes, resolved.settings, resolved.objects)
            paths[1].write_text(json.dumps(generic.placement(job, self.name, insts), indent=1) + "\n", encoding="utf-8")
            stamp.write_stamp(paths[0], __version__, sidecar, dest=paths[2], name=written.name)

        result = {"kept": None, "why": None, "notes": []}
        md5 = None
        try:
            try:
                build(tmps)
                md5 = stamp.md5_of(tmps[0])
                in_place = False
            except OSError as e:
                stamp.discard(tmps)
                # a folder that takes no new names but whose files are writable: rewrite them in place, as before
                if e.errno not in (errno.EACCES, errno.EPERM, errno.EROFS) or not all(
                        f.is_file() and os.access(f, os.W_OK) for f in finals):
                    raise
                scratch = Path(tempfile.mkdtemp(prefix="maceff-agentcad-stage-"))
                try:
                    kept = [scratch / f.name for f in finals]
                    build(kept)
                    md5 = stamp.md5_of(kept[0])
                    in_place = True
                    # everything is built; now the one locked stretch: decide, keep, move, undo on failure
                    result = stamp.commit(list(zip(kept, finals)), out_dir, written, in_place=True,
                                          say=lambda line: print(f"  note: {line}", file=sys.stderr))
                finally:
                    shutil.rmtree(scratch, ignore_errors=True)
            if not in_place:
                result = stamp.commit(list(zip(tmps, finals)), out_dir, written,
                                      say=lambda line: print(f"  note: {line}", file=sys.stderr))
        except stamp.Busy as e:
            stamp.discard(tmps)
            raise TargetError(f"{e.strerror or e}; nothing was written to {out_dir}; try again when it has "
                              f"finished") from None
        except stamp.KeepFailed as e:
            stamp.discard(tmps)
            raise TargetError(f"{e.strerror or e}; nothing was staged, and {written.name} is untouched") from None
        except OSError as e:
            stamp.discard(tmps)
            raise TargetError(f"cannot write the project to {out_dir}: {e.strerror or e}") from None
        except BaseException:
            stamp.discard(tmps)
            raise
        out = Written([written, sidecar],
                      [f"base configuration: {base_path.name} ({len(base)} settings)",
                       f"stamped: {stamp.stamp_path(written).name} (writer, time and md5 of the project)"]
                      + resolved.notes + result["notes"])
        out.md5 = md5                                # what this run wrote: a later step checks it is still there
        out.kept, out.kept_why = result["kept"], result["why"]     # the edited project kept aside, or None
        return out

    def read_settings(self, path: Path) -> Dict[str, str]:
        from maceff_agentcad.gcode.check import embedded_config
        return embedded_config(Path(path))

    def map_intent(self, intent: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
        return map_intent(intent)

    def printer(self, config_path: Path):
        config = pconfig.load(config_path)
        try:
            return printers.from_slicer_config(config, name=Path(config_path).stem, source=Path(config_path).name)
        except KeyError as e:
            raise TargetError(f"{Path(config_path).name} has no {e.args[0]}, which a printer is described by") from None
        except ValueError as e:
            raise TargetError(f"{Path(config_path).name}: bed_shape or max_print_height is not understood: {e}") from None

    def job_printer(self, options: Dict[str, Any]):
        """The printer of the job's base configuration: the bed its check reads."""
        return self.printer(base_config_path(options))
