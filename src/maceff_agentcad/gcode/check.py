"""Settings check: what a sliced file was sliced with, against what the project intended.

Intent is read from a TOML file (a project's ``maceff-agentcad.toml``, a print job's ``job.toml``, or any other) as the
slicer's target sees it: the neutral ``[print]`` table as the target maps it (``layer_height``, ``walls``,
``infill_percent``, ``supports``), then the bare ``[slice]`` table when the target is the file's default, then
``[slice.<target>]``, keyed by the slicer's own setting names. A native value that differs from the mapped one wins
and is reported as a conflict. A value is either the intended value, or a table with ``value`` or ``min``/``max``
and an optional ``why``::

    [print]
    layer_height = 0.2                  # checked as layer_height, why "[print] layer_height"
    [slice]
    temperature = { min = 270, max = 285, why = "layer bond in ASA-CF" }
    support_material_buildplate_only = { value = 1, why = "supports must not grow inside the bores" }

The file's configuration comes from the slicer metadata block of a .bgcode, the ``; key = value`` comment
block a plain G-code export carries, or the configuration a PrusaSlicer 3MF project keeps in
``Metadata/Slic3r_PE.config`` (the same ``; key = value`` lines). Each finding is a sentence: the key, both
values, where the intent was declared, why it matters, and the usual fix.
"""

import math
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from maceff_agentcad.config import tomllib
from maceff_agentcad.findings import FIX_DIFFERS, FIX_MISSING, Finding   # Finding: callers import it from here too
from maceff_agentcad.gcode import bgcode, slicer_strings
from maceff_agentcad.textfile import read_toml

#: Settings worth printing when a project declares no intent.
KEY_SETTINGS = (
    "printer_settings_id", "print_settings_id", "filament_settings_id", "layer_height", "temperature",
    "bed_temperature", "fill_density", "perimeters", "support_material", "support_material_auto",
    "support_material_buildplate_only", "support_material_threshold", "support_material_style",
    "support_material_contact_distance", "brim_width",
)

#: Never echoed: credentials and machine paths a slicer may store in its configuration.
PRIVATE_KEYS = ("printhost_apikey", "printhost_password", "printhost_user", "printhost_cafile", "post_process")


#: Where PrusaSlicer keeps a project's configuration inside a 3MF.
THREEMF_CONFIG = "Metadata/Slic3r_PE.config"


def is_3mf(path: Union[str, Path]) -> bool:
    """Whether the file is a 3MF (a zip archive), by its first bytes, not its name."""
    with open(path, "rb") as f:
        return f.read(4) == b"PK\x03\x04"


def config_from_3mf(path: Union[str, Path]) -> Dict[str, str]:
    """The configuration a PrusaSlicer 3MF project carries. A 3MF written by another tool has none: ValueError."""
    path = Path(path)
    try:
        with zipfile.ZipFile(path) as z:
            data = z.read(THREEMF_CONFIG)
    except zipfile.BadZipFile as e:
        raise ValueError(f"{path.name} is not a readable 3MF: {e}") from None
    except KeyError:
        raise ValueError(f"{path.name} is a 3MF without {THREEMF_CONFIG}: it carries no PrusaSlicer "
                         f"configuration (re-stage it with the prusaslicer target, or save the project from PrusaSlicer "
                         f"with its settings; a headless --export-3mf without a loaded configuration drops them)") from None
    return config_from_text(data.decode("utf-8", errors="replace"))


def embedded_config(path: Union[str, Path]) -> Dict[str, str]:
    """The slicer configuration a file carries: a .bgcode's metadata, a 3MF project's configuration, or a
    plain G-code file's comment block."""
    path = Path(path)
    if bgcode.is_bgcode(path):
        return dict(bgcode.read(path).metadata.get("slicer_metadata", {}))
    if is_3mf(path):
        return config_from_3mf(path)
    return config_from_text(bgcode.plain_text(path))


def _comments(text: str):
    """(key, value, state) of every ``; key = value`` comment in plain G-code text. ``state`` is None before any
    configuration block, True inside one and False after it; the block's own begin and end lines are not yielded."""
    in_block = None
    for line in text.splitlines():
        if not line.startswith(";") or " = " not in line:
            continue
        k, v = line[1:].split(" = ", 1)
        k, v = k.strip(), v.strip()
        if k.endswith("_config") and v in ("begin", "end"):
            in_block = v == "begin"
            continue
        yield k, v, in_block


def config_from_text(text: str, whole: bool = False) -> Dict[str, str]:
    """Every ``; key = value`` comment of plain G-code text, up to the end of the configuration block.

    Lines before the block count too: a slicer writes its statistics (filament used, estimated printing time)
    there, and a file without a block is all comments. Telling statistics from settings is the caller's job
    (a setting's name has no spaces). Nothing after the block's end is read unless ``whole`` is set, which
    reads the statistics a file writes after its block."""
    return {k: v for k, v, state in _comments(text) if whole or state is None or state}


def config_block(text: str) -> Optional[Dict[str, str]]:
    """The settings inside the configuration block of plain G-code text, and nothing else; None when the text
    carries no block."""
    block: Dict[str, str] = {}
    seen = False
    for k, v, state in _comments(text):
        if state is not None:
            seen = True
        if state:
            block[k] = v
    return block if seen else None


#: The target whose sliced files this check reads.
READER_TARGET = "prusaslicer"


def intent_for(path: Union[str, Path], target_name: str = READER_TARGET
               ) -> Tuple[Dict[str, Any], List[str], List[str], Dict[str, Dict[str, Any]]]:
    """The settings a file sliced by ``target_name`` is checked against, from a TOML file: its ``[print]`` intent as
    the target maps it, then the bare ``[slice]`` table when the target is the file's default (``[print] target``,
    else prusaslicer), then ``[slice.<target>]``. Returns the settings, a note for each ``[print]`` key the target
    has no setting for, each conflict where a native value overrides a mapped one, and where each setting came
    from: ``{setting: {"from": label, "overridden": [labels]}}``, the label being ``[print] layer_height``,
    ``[print] walls -> perimeters`` (the neutral key and the setting it mapped to), ``[slice]`` or
    ``[slice.<target>]``; ``overridden`` lists the earlier tables whose value for the setting lost. TargetError
    for a ``[print]`` value the target cannot use."""
    from maceff_agentcad import targets
    from maceff_agentcad.config import say_near_keys, split_slice
    if tomllib is None:
        raise RuntimeError("reading intent needs tomllib (Python 3.11+) or the tomli package")
    data = read_toml(path)
    say_near_keys(path, data)
    neutral = dict(data.get("print") or {})
    bare, per_target = split_slice(data.get("slice") or {})
    use_bare = target_name == str(neutral.get("target") or READER_TARGET)
    own = dict(per_target.get(target_name, {}))
    native = dict(bare) if use_bare else {}
    native.update(own)
    mapped: Dict[str, Any] = {}
    notes: List[str] = []
    origin: Dict[str, str] = {}
    stated = {k: v for k, v in neutral.items() if k != "target"}
    if stated:
        target = targets.get_target(target_name)
        mapped, notes = target.map_intent(stated)
        for key, value in stated.items():                 # which [print] key each mapped setting came from
            try:
                for setting in target.map_intent({key: value})[0]:
                    origin.setdefault(setting, key)
            except targets.TargetError:
                pass
    settings, conflicts = targets.layer_native(mapped, native)
    sources: Dict[str, Dict[str, Any]] = {}
    def _value(v):                                        # the compared value; None for a range-only check
        v = v.get("value") if isinstance(v, dict) else v
        return None if v is None else targets.canonical(v).strip()

    for key in settings:
        tables = []                                       # earliest table first; the last one wins
        if key in mapped:
            neutral_key = origin.get(key, key)
            tables.append((f"[print] {neutral_key}" if neutral_key == key else f"[print] {neutral_key} -> {key}",
                           mapped[key]))
        if use_bare and key in bare:
            tables.append(("[slice]", bare[key]))
        if key in own:
            tables.append((f"[slice.{target_name}]", own[key]))
        won = _value(tables[-1][1])
        # a table lost only when its value differs from the winner's, by the comparison the conflict lines use
        lost = [label for label, v in tables[:-1] if _value(v) is not None and _value(v) != won]
        sources[key] = {"from": tables[-1][0], "overridden": lost}
    return settings, notes, conflicts, sources


def load_intent(path: Union[str, Path]) -> Dict[str, Any]:
    """The settings a sliced file is checked against, from a TOML file (``intent_for``); empty when the file states
    no print or slice intent."""
    return intent_for(path)[0]


def _nums(v: Any) -> Optional[List[Tuple[float, bool]]]:
    """Every number of a setting (one for each extruder, as a list or joined with commas), each with whether it
    carries a percent sign; None when any item is no number."""
    out = []
    for item in v if isinstance(v, (list, tuple)) else str(v).split(","):
        text = str(item).strip()
        try:
            out.append((float(text.rstrip("%")), text.endswith("%")))
        except ValueError:
            return None
    return out


#: Settings that are a share and nothing else, so the percent sign may be left out: those whose unit PrusaSlicer 2.9.6
#: gives as ``%`` alone (``prusa-slicer --help-fff``). Every other one with a percent sign can be mm or mm/s as well.
_ALWAYS_PERCENT = frozenset((
    "fill_density", "filament_purge_multiplier", "filament_retract_before_wipe", "filament_shrinkage_compensation_xy",
    "filament_shrinkage_compensation_z", "ironing_flowrate", "raft_first_layer_density", "retract_before_wipe",
    "scarf_seam_start_height", "wipe_tower_extra_flow", "wipe_tower_extra_spacing"))


def _same_numbers(key: str, found: List[Tuple[float, bool]], want: List[Tuple[float, bool]]) -> bool:
    """Item by item; a single value asked for holds for every extruder. 50% isn't 50."""
    if len(want) == 1:
        want = want * len(found)
    return len(found) == len(want) and all(
        abs(a - b) <= 1e-6 * max(1.0, abs(b)) and (p == q or key in _ALWAYS_PERCENT)
        for (a, p), (b, q) in zip(found, want))


_unescape = slicer_strings.unescape


def _quoted(s: str) -> bool:
    return len(s) >= 2 and s[0] == '"' and s[-1] == '"'


def _text(value: Any, written: bool = False) -> str:
    """A value as text the way the slicer means it. The slicer escapes every string setting it writes: a list of
    strings value-quoted (``filament_notes = "say \\"hi\\""``), a single string bare (``start_gcode = M17\\nG28``),
    so a value read from a file (``written``) has its escapes read either way. A value asked for is plain text: it
    loses one pair of quotes, and their escapes, only when it carries them."""
    s = str(value).strip()
    if _quoted(s):
        return _unescape(s[1:-1])
    return _unescape(s) if written else s


def _same(key: str, found: str, want: Any) -> bool:
    """Whether a value read from a file is the value asked for. A single string setting (``SINGLE_STRINGS``) keeps
    its quotes on both sides: PrusaSlicer 2.9.6 held ``end_gcode = "; MARK3 quoted whole"`` with its quotes, and a
    real slice emitted both quote characters, so the text asked for has to carry them too."""
    if isinstance(want, (list, tuple)) and want and all(isinstance(w, str) for w in want):
        return slicer_strings.split_list(str(found)) == list(want)     # a list of strings, item by item
    if isinstance(want, bool):
        want = int(want)
    a, b = _nums(found), _nums(want)
    if a and b:
        return _same_numbers(key, a, b)
    if key in slicer_strings.SINGLE_STRINGS:
        return _unescape(str(found).strip()) == str(want).strip()
    return _text(found, written=True) == _text(want)


def check(config: Dict[str, str], intent: Dict[str, Any], source: str,
          sources: Optional[Dict[str, Dict[str, Any]]] = None) -> List[Finding]:
    """One finding per intended key: error when a stated value differs, warning when a range is left or the key
    is missing, ok otherwise. ``source`` names the intent file; ``sources`` (from ``intent_for``) says which table
    of it supplied each key, and the finding's source is then ``"<source> <table>"``."""
    findings = []
    for key, spec in intent.items():
        if key in PRIVATE_KEYS:
            continue
        why = ""
        lo = hi = None
        want: Any = spec
        if isinstance(spec, dict):
            why = str(spec.get("why", ""))
            want = spec.get("value")
            lo, hi = spec.get("min"), spec.get("max")
        found = config.get(key)
        if want is not None:
            intended = str(int(want) if isinstance(want, bool) else want)
        else:
            intended = "between " + " and ".join(str(x) for x in (lo, hi) if x is not None) if lo is not None and hi is not None \
                else (f"at least {lo}" if lo is not None else f"at most {hi}")
        if found is None:
            severity, fix = "warning", FIX_MISSING
        elif want is not None:
            severity = "ok" if _same(key, found, want) else "error"
            fix = "" if severity == "ok" else FIX_DIFFERS
        else:
            inside = all((lo is None or v >= float(lo)) and (hi is None or v <= float(hi)) for v, _ in _nums(found) or [(math.nan, False)])
            severity, fix = ("ok", "") if inside else ("warning", FIX_DIFFERS)
        where = f"{source} {sources[key]['from']}" if sources and key in sources else source
        findings.append(Finding(key, severity, found, intended, why, where,
                                rule="slice_setting", layer=where, fix=fix,
                                overridden=list(sources[key]["overridden"]) if sources and key in sources else []))
    return findings
