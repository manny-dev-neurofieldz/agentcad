"""Retraction read back: the retractions a sliced file's moves make, beside the values the slicer was set to.

``read`` walks the G-code once. A retraction starts at a move that pulls filament back (negative E) or at a
firmware ``G10``; the negative-E moves that follow it, with or without XY motion (a wipe retracts while it
moves), belong to it until the next positive E. That positive E is its de-retraction when it does not move in
XY (the slicer's prime), or the next extrusion when the file never primes. ``G11`` ends a firmware retraction.
What each retraction records: its length (all its negative E summed), the part retracted before the first wipe
move, its speed (the F of its first stationary retracting move; F is mm/min in G-code), whether it began at a
layer change, its lift (the highest Z between retraction and de-retraction above the Z it de-retracts at), and
the de-retraction's length and speed.

Only the slicer's own moves count: with ``;LAYER_CHANGE`` comments in the file, moves before the first one (the
start G-code) and moves under ``;TYPE:Custom`` (the end G-code) are custom G-code, counted apart and never
compared. A file without layer comments counts every move but compares none of them.

``check`` compares what was read with the file's own configuration (``retract_length``, ``retract_speed``,
``deretract_speed``, ``retract_restart_extra``, ``retract_lift`` or the ramping lift's ``travel_max_lift``, and
``wipe`` with ``retract_before_wipe``), a filament profile's ``filament_<key>`` override winning when it is set.
Agreement within the rounding the slicer writes is ``ok``; a disagreement is a ``warning`` naming both values.
What the reader cannot split is ``not checked``: a file without layer comments, a tool change (``T1`` and up) in the
compared moves, a setting given per extruder with different numbers, the lift when a compared move is made under
``G91``, a setting that is absent or does not read as a finite number, and the extruder limit of moves no ``M203`` E
line governs (or ``M203 E0``). The limit compared is the file's own ``M203`` line in effect at each move, never the
configuration's.
Nothing it reads is an error: the file still prints, and the check is advisory.
"""

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple


from maceff_agentcad.findings import Finding
from maceff_agentcad.gcode.model import _WORD, plain

RULE = "retraction"
SOURCE = "the file's configuration"

#: How far a value read from the moves may sit from the configured one and still agree. PrusaSlicer writes E
#: with 5 decimals, Z with 3 and F as mm/min; a wiping retraction sums up to a handful of rounded E words.
TOL_LENGTH = 2e-4          # mm of filament
TOL_SPEED = 0.5 / 60       # mm/s: half a mm/min of F
TOL_LIFT = 1e-3            # mm of Z: two Z words of 3 decimals, each off by up to 0.0005
TOL_SHARE = 0.5            # percent of a retraction made before the wipe

FIX = ("re-slice from the project, and check that no post-processing script or hand edit rewrote the "
       "retraction moves.")
CAUSE = ("The moves differ from the settings the file says it was sliced with: the file may have been edited or "
         "post-processed after slicing, or its configuration block may come from another slice.")


@dataclass
class Retraction:
    line: int                                  # 1-based line of the move that began it
    z: float
    layer_change: bool                         # began after a ;LAYER_CHANGE with nothing printed since
    firmware: bool = False                     # a G10
    length: float = 0.0                        # mm of filament pulled back, wipe included
    before_wipe: float = 0.0                   # mm pulled back standing still before the first wipe move
    wipe: float = 0.0                          # mm pulled back while moving
    after_wipe: float = 0.0                    # mm pulled back standing still once the wipe began (after ;WIPE_END)
    speed: Optional[float] = None              # mm/s of its first stationary retracting move
    max_z: float = 0.0
    lift: Optional[float] = None               # mm above the de-retraction's Z; None while never closed
    deretract: Optional[float] = None          # mm pushed back by the prime; None: never primed
    deretract_speed: Optional[float] = None    # mm/s


def _key(v: float, nd: int) -> str:
    return f"{round(v, nd) + 0.0:g}"


@dataclass
class Readback:
    retractions: List[Retraction] = field(default_factory=list)       # the slicer's E retractions
    firmware: List[Retraction] = field(default_factory=list)          # G10 retractions
    custom: int = 0                                                   # retractions in custom G-code, not counted
    tools: List[str] = field(default_factory=list)                    # T<n> lines other than T0 in the compared moves
    relative_moves: List[int] = field(default_factory=list)           # lines of compared moves made under G91
    m203: List[Tuple[int, str, float]] = field(default_factory=list)  # (line, text, E) of each M203 with an E word
    scoped: bool = False                                              # whether layer comments marked the body

    def record(self) -> Dict:
        """The readback as a JSON-ready dict: counts, and each measured quantity as {value: how many}."""
        r = self.retractions
        primed = [x for x in r if x.deretract is not None]
        closed = [x for x in r if x.lift is not None]
        return {
            "count": len(r),
            "primed": len(primed),
            "at_layer_change": sum(x.layer_change for x in r),
            "wipes": sum(x.wipe > TOL_LENGTH for x in r),
            "custom": self.custom,
            "firmware": len(self.firmware),
            "lengths": dict(Counter(_key(x.length, 4) for x in r)),
            "before_wipe": dict(Counter(_key(x.before_wipe, 4) for x in r if x.wipe > TOL_LENGTH)),
            "after_wipe": dict(Counter(_key(x.after_wipe, 4) for x in r if x.wipe > TOL_LENGTH)),
            "speeds_mm_s": dict(Counter(_key(x.speed, 3) for x in r if x.speed is not None)),
            "deretract_lengths": dict(Counter(_key(x.deretract, 4) for x in primed)),
            "deretract_speeds_mm_s": dict(Counter(_key(x.deretract_speed, 3) for x in primed if x.deretract_speed is not None)),
            "restart_extras": dict(Counter(_key(x.deretract - x.length, 4) for x in primed)),
            "lifts": dict(Counter(_key(x.lift, 3) for x in closed)),
        }


def read(text: str) -> Readback:
    """The retractions of one sliced file's G-code text."""
    text = plain(text)
    out = Readback(scoped=";LAYER_CHANGE" in text)
    in_body = not out.scoped
    custom = False
    layer_change = False
    x = y = z = 0.0
    e_abs = 0.0
    relative_e = False
    f_modal: Optional[float] = None
    relative_xyz = False                       # G91: X, Y and Z words are offsets
    cur: Optional[Retraction] = None           # the open retraction of the slicer's own moves
    in_custom_run = False                      # a custom G-code retraction already counted, not yet primed

    def close(r: Retraction, zv: float) -> None:
        r.lift = max(0.0, r.max_z - zv)

    for n, raw in enumerate(text.split("\n"), 1):
        line = raw.strip()
        if not line:
            continue
        if line[0] == ";":
            if line.startswith(";LAYER_CHANGE"):
                in_body, custom, layer_change = True, False, True
            elif line.startswith(";TYPE:"):
                custom = line[6:].strip() == "Custom"
            continue
        code = line.split(";", 1)[0].strip()
        if not code:
            continue
        head = code.split(None, 1)[0].upper()
        counted = in_body and not custom
        if head == "M82":
            relative_e = False
        elif head == "M83":
            relative_e = True
        elif head == "G90":
            relative_xyz = False
        elif head == "G91":
            relative_xyz = True
        elif head == "M203":
            m = re.search(r"E\s*(-?\d*\.?\d+)", code[4:].upper())
            if m:
                out.m203.append((n, code, float(m.group(1))))
        elif re.fullmatch(r"T\d+", head):
            if counted and head != "T0" and head not in out.tools:     # a tool line in custom G-code is not the slicer's
                out.tools.append(head)
        elif head == "G92":
            words = dict((k, float(v)) for k, v in _WORD.findall(code[3:]))
            if "E" in words:
                e_abs = words["E"]
        elif head == "G10" and not any(w in code.upper()[3:] for w in "LP"):   # G10 L/P sets offsets, not a retraction
            if not counted:
                out.custom += 1
                continue
            out.firmware.append(Retraction(n, z, layer_change, firmware=True, max_z=z))
        elif head == "G11":
            if counted and out.firmware and out.firmware[-1].lift is None:
                close(out.firmware[-1], z)
        elif head in ("G0", "G1", "G2", "G3"):
            words = dict((k, float(v)) for k, v in _WORD.findall(code[len(head):]))
            if "F" in words:
                f_modal = words["F"]
            if relative_xyz:
                nx, ny, nz = x + words.get("X", 0.0), y + words.get("Y", 0.0), z + words.get("Z", 0.0)
                if counted:                    # a relative move in custom G-code does not touch the slicer's lifts
                    out.relative_moves.append(n)
            else:
                nx, ny, nz = words.get("X", x), words.get("Y", y), words.get("Z", z)
            moved = (nx, ny) != (x, y) or (head in ("G2", "G3") and ("I" in words or "J" in words))
            de = 0.0
            if "E" in words:
                if relative_e:
                    de = words["E"]
                else:
                    de, e_abs = words["E"] - e_abs, words["E"]
            x, y, z = nx, ny, nz
            if out.firmware and out.firmware[-1].lift is None and counted:
                out.firmware[-1].max_z = max(out.firmware[-1].max_z, z)
            if not counted:
                if de < 0 and not in_custom_run:
                    out.custom += 1
                    in_custom_run = True
                elif de > 0:
                    in_custom_run = False
                continue
            if cur is not None:
                cur.max_z = max(cur.max_z, z)
            if de < 0:
                if cur is None:
                    cur = Retraction(n, z, layer_change, max_z=z)
                    out.retractions.append(cur)
                cur.length -= de
                if moved:
                    cur.wipe -= de
                else:
                    if cur.wipe <= 0.0:
                        cur.before_wipe -= de
                    else:
                        cur.after_wipe -= de
                    if cur.speed is None and f_modal is not None:
                        cur.speed = f_modal / 60.0
            elif de > 0:
                if cur is not None:
                    if not moved:
                        cur.deretract = de
                        cur.deretract_speed = f_modal / 60.0 if f_modal is not None else None
                    close(cur, z)
                    cur = None
                if moved:
                    layer_change = False
    return out


@dataclass
class RetractionCheck:
    findings: List[Finding] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)


def _first(value: Optional[str]) -> Optional[str]:
    """The first extruder's item of a configuration value (``0.7,0.7`` -> ``0.7``); None for nil or nothing."""
    if value is None:
        return None
    item = str(value).split(",")[0].strip().strip('"')
    return None if item in ("", "nil") else item


def _num(item: Optional[str]) -> Optional[float]:
    """A configuration item read as a finite number (``70%`` -> 70); None when it does not read as one."""
    try:
        v = float(str(item).strip().rstrip("%"))
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def _setting(config: Dict[str, str], key: str) -> Tuple[Optional[float], str, Optional[str]]:
    """The value a setting takes for the first extruder, a filament profile's ``filament_<key>`` winning when set;
    how to name it in a sentence; and, when it cannot be used, why: ``<key> is absent`` or ``<key> is unreadable:
    <value>`` (a value that is not a finite number, such as ``0.7mm`` or ``nan``)."""
    for name in ("filament_" + key, key):
        item = _first(config.get(name))
        if item is None:
            continue
        value = _num(item)
        if value is None:
            return None, "", f"{name} is unreadable: {item}"
        said = f"{name} = {item}"
        if name != key and _first(config.get(key)) is not None:
            said += f" (over {key} = {_first(config.get(key))})"
        return value, said, None
    return None, "", f"{key} is absent"


def _per_extruder(config: Dict[str, str], key: str) -> Optional[str]:
    """The written value when the setting that applies (``filament_<key>`` when set, else ``key``) holds more than
    one distinct value across extruders, compared as numbers (``0.7,1.2`` differs, ``0.7, 0.70`` does not); None
    when it holds one."""
    for name in ("filament_" + key, key):
        raw = config.get(name)
        if _first(raw) is None:
            continue
        items = [i.strip().strip('"') for i in str(raw).split(",")]
        values = {round(_num(i), 9) if _num(i) is not None else i for i in items if i not in ("", "nil")}
        return f"{name} = {str(raw).strip()}" if len(values) > 1 else None
    return None


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _compare(key: str, values: List[float], expected: float, said: str, tol: float, nd: int,
             describe: Callable[[str, int], str], noun: str, tol_said: str, extra: str = "") -> Finding:
    """One finding. The measured values are rounded to the precision the slicer writes them with (``nd``
    decimals); every one within ``tol`` of ``expected`` is ok, and the sentence prints what was measured beside the
    configured value. Otherwise a warning says how many are within ``tol_said`` and what the others measure."""
    measured = [round(v, nd) for v in values]
    near = [abs(m - expected) <= tol + 1e-9 for m in measured]
    counts = Counter(_key(m, nd) for m in measured)
    typical = counts.most_common(1)[0][0]
    if all(near):
        seen = " and ".join(describe(v, c) for v, c in counts.most_common())
        msg = f"{key}: {seen}, as {SOURCE} says ({said}).{extra}"
        return Finding(key, "ok", typical, _key(expected, nd), "", SOURCE, rule=RULE, layer=SOURCE, message=msg)
    n, agree = len(measured), sum(near)
    others = Counter(_key(m, nd) for m, ok in zip(measured, near) if not ok)
    msg = (f"{key}: {agree} of {_plural(n, noun)} {'is' if n == 1 else 'are'} within {tol_said} of {said} ({SOURCE}); "
           + (f"the other {n - agree}: " if agree else "")
           + " and ".join(describe(v, c) for v, c in others.most_common()) + f". {CAUSE}{extra}")
    return Finding(key, "warning", typical, _key(expected, nd), "", SOURCE, rule=RULE, layer=SOURCE, message=msg, fix=FIX)


def _warn(key: str, found: str, intended: str, msg: str, fix: str = FIX) -> Finding:
    return Finding(key, "warning", found, intended, "", SOURCE, rule=RULE, layer=SOURCE, message=msg, fix=fix)


def _summary(rb: Readback) -> str:
    """One line: what the moves did, without a verdict."""
    rec = rb.record()
    r = rb.retractions
    parts = [f"{_plural(len(r), 'retraction')} ({rec['at_layer_change']} at layer changes, {rec['primed']} primed again)"]

    def dist(counts: Dict[str, int], unit: str) -> str:
        items = sorted(counts.items(), key=lambda kv: -kv[1])
        if len(items) == 1:
            return f"{items[0][0]} {unit}"
        return "varies: " + ", ".join(f"{v} {unit} x{c}" for v, c in items)

    if r:
        parts.append("length " + dist(rec["lengths"], "mm"))
        if rec["speeds_mm_s"]:
            parts.append("retract " + dist(rec["speeds_mm_s"], "mm/s"))
        if rec["deretract_speeds_mm_s"]:
            parts.append("de-retract " + dist(rec["deretract_speeds_mm_s"], "mm/s"))
        if rec["restart_extras"] and set(rec["restart_extras"]) != {"0"}:
            parts.append("restart extra " + dist(rec["restart_extras"], "mm"))
        lifts = [x.lift for x in r if x.lift is not None and x.lift > TOL_LIFT]
        if lifts:
            lo, hi = min(lifts), max(lifts)
            parts.append(f"lift {_key(lo, 3)} mm" if abs(hi - lo) <= TOL_LIFT else f"lift {_key(lo, 3)} to {_key(hi, 3)} mm")
        if rec["wipes"]:
            parts.append(f"{rec['wipes']} wiping")
    if rb.firmware:
        parts.append(f"{_plural(len(rb.firmware), 'firmware retraction')} (G10)")
    if rb.custom:
        parts.append(f"{rb.custom} in custom G-code (start or end) not counted")
    return "retraction: read from the moves: " + "; ".join(parts)


def check(rb: Readback, config: Dict[str, str]) -> RetractionCheck:
    """Findings and notes of one file's retraction readback against its own configuration."""
    out = RetractionCheck()
    r = rb.retractions

    def note(text: str) -> None:
        if text not in out.notes:
            out.notes.append(text)

    if not r and not rb.firmware:
        length, said, _ = _setting(config, "retract_length")
        if length:
            note(f"retraction: not checked: the moves make no retraction while {said} (perhaps no travel was long "
                 "enough to retract; the file may also have been edited)")
        elif rb.custom:
            note(f"retraction: the moves make no retraction ({rb.custom} in custom G-code not counted)")
        return out
    note(_summary(rb))
    if not config:
        note("retraction: not checked: the file carries no slicer configuration to compare with")
        return out
    if not rb.scoped:
        note("retraction: not checked: the file has no ;LAYER_CHANGE comments, so the start and end "
             "G-code's own retractions cannot be told from the slicer's")
        return out
    if rb.tools:
        note(f"retraction: not checked: the file changes tool ({', '.join(rb.tools)}); retraction is set per "
             "extruder and the moves are not split by tool")
        return out

    def setting(key: str, say: bool = True) -> Tuple[Optional[float], str]:
        """The value compared, or None with a ``not checked`` note saying why: a value per extruder, an absent or an
        unreadable setting (``say=False`` keeps an absent one quiet, for settings old files do not carry)."""
        many = _per_extruder(config, key)
        if many:
            note(f"retraction: not checked: {many} holds a value per extruder, and the moves are not split by tool")
            return None, ""
        value, said, problem = _setting(config, key)
        if problem and (say or "unreadable" in problem):
            note(f"retraction: not checked: {problem}")
        return value, said

    fw, _ = setting("use_firmware_retraction", say=False)
    if rb.firmware or fw:
        note(f"retraction: not checked: firmware retraction ({_plural(len(rb.firmware), 'G10')} in the moves"
             + (", use_firmware_retraction = 1" if fw else "") + "): the length and speeds are the printer "
             "firmware's (M207/M208), not the file's")
    if not r:
        return out

    # length
    length, said = setting("retract_length")
    if length is not None and length <= TOL_LENGTH:
        lengths = Counter(_key(x.length, 4) for x in r)
        out.findings.append(_warn("retraction length", lengths.most_common(1)[0][0], _key(length, 4),
                                  f"retraction length: {_plural(len(r), 'retraction')} in the moves ("
                                  + ", ".join(f"{v} mm x{c}" for v, c in lengths.most_common())
                                  + f") where {SOURCE} says {said} (no retraction). {CAUSE}"))
    elif length is not None:
        out.findings.append(_compare("retraction length", [x.length for x in r], length, said, TOL_LENGTH, 4,
                                     lambda v, c: f"{_plural(c, 'retraction')} of {v} mm", "retraction", "0.0002 mm"))

    # speeds, against the extruder limit each move runs under: the file's own M203 E, from the line that sets it on.
    # PrusaSlicer writes M203 only with machine_limits_usage = emit_to_gcode (2.9.6 wrote none with time_estimate_only
    # or ignore); a line in any file binds the firmware all the same, so it is read whoever wrote it.
    per_min = str(config.get("gcode_flavor", "")).strip() == "reprapfirmware"     # RepRapFirmware's M203 is mm/min
    usage = str(config.get("machine_limits_usage", "")).strip()
    cfg_limit, cfg_limit_said, _ = _setting(config, "machine_max_feedrate_e")

    def m203_at(line: int):
        before = [m for m in rb.m203 if m[0] < line]
        return before[-1] if before else None

    def capped(speed: float, which: str, lines: List[int]) -> str:
        """The sentence saying the printer caps ``speed``, or ""; notes for the moves no M203 line governs."""
        over: Dict[Tuple, int] = {}
        bare = 0
        for line in lines:
            m = m203_at(line)
            if m is None:
                bare += 1
            elif m[2] <= 0:
                note(f"retraction: not checked: the extruder limit of the file's M203 line ({m[1]}, line {m[0]}): "
                     "E0 is not read as a limit here")
            elif speed > (m[2] / 60.0 if per_min else m[2]) + TOL_SPEED:
                over[m] = over.get(m, 0) + 1
        if bare and cfg_limit and speed > cfg_limit + TOL_SPEED:
            note(f"retraction: not checked: whether the printer caps {which}_speed at {_key(speed, 3)} mm/s for "
                 f"{_plural(bare, 'retraction')} with no M203 E limit in effect before them ({cfg_limit_said} in the "
                 "configuration; the firmware's own limit applies)")
        if not over:
            return ""
        parts = []
        for m in sorted(over):
            limit = _key(m[2] / 60.0 if per_min else m[2], 3)
            parts.append(f"the file's M203 line ({m[1]}, line {m[0]}) limits the extruder to {limit} mm/s for the "
                         f"{_plural(over[m], 'retraction')} it governs, which move at {limit} mm/s")
        text = f" The printer caps it: {'; '.join(parts)}; not {_key(speed, 3)}."
        if usage and usage != "emit_to_gcode":
            which_lines = "these lines" if len(over) > 1 else "this line"
            text += (f" With machine_limits_usage = {usage} PrusaSlicer writes no M203 line itself, so {which_lines} "
                     "likely came from custom G-code, an edit, or a slice with other settings; the firmware obeys "
                     "it all the same.")
        return text

    def judged(f: Finding, cap: str, which: str) -> Finding:
        if cap:
            f.message += cap
            if f.severity == "ok":
                f.severity, f.fix = "warning", (f"lower {which}_speed to the printer's limit, or raise the M203 E limit "
                                                "(machine_max_feedrate_e) if the extruder takes it.")
        return f

    speed, said = setting("retract_speed")
    stationary = [x for x in r if x.speed is not None]
    if speed is not None and not stationary:
        note("retraction: not checked: retract speed (every retraction is made while wiping, at the wipe's speed)")
    elif speed is not None:
        f = _compare("retract speed", [x.speed for x in stationary], speed, said, TOL_SPEED, 3,
                     lambda v, c: f"{_plural(c, 'retraction')} at {v} mm/s (F{_key(float(v) * 60, 1)})", "retraction",
                     "half a mm/min of F")
        out.findings.append(judged(f, capped(speed, "retract", [x.line for x in stationary]), "retract"))

    primed = [x for x in r if x.deretract is not None]
    unprimed = len(r) - len(primed)
    if unprimed:
        note(f"retraction: {_plural(unprimed, 'retraction')} never primed again in the slicer's moves "
             "(the last one before the end G-code, or one followed by extrusion that moves)")
    # de-retract speed: 0 means the retract speed (PrusaSlicer --help-fff: "If left to zero, the retraction speed is used.")
    if primed:
        dspeed, dsaid = setting("deretract_speed")
        timed = [x for x in primed if x.deretract_speed is not None]
        if dspeed is not None and dspeed <= TOL_SPEED and speed is not None:
            dspeed, dsaid = speed, f"{dsaid}, which means the retract speed, {said}"
        if timed and dspeed is not None and dspeed > TOL_SPEED:
            f = _compare("deretract speed", [x.deretract_speed for x in timed], dspeed, dsaid, TOL_SPEED, 3,
                         lambda v, c: f"{_plural(c, 'de-retraction')} at {v} mm/s (F{_key(float(v) * 60, 1)})",
                         "de-retraction", "half a mm/min of F")
            out.findings.append(judged(f, capped(dspeed, "deretract", [x.line for x in timed]), "deretract"))

        # restart extra: the prime pushes this much more (or less) than the retraction pulled
        extra, esaid = setting("retract_restart_extra")
        if extra is not None:
            def pushing(v: str, c: int) -> str:
                d = float(v)
                if abs(d) <= TOL_LENGTH:
                    return f"{_plural(c, 'de-retraction')} pushing back what was retracted"
                return (f"{_plural(c, 'de-retraction')} pushing {_key(abs(d), 4)} mm {'more' if d > 0 else 'less'} "
                        "than the retraction")
            out.findings.append(_compare("restart extra", [x.deretract - x.length for x in primed], extra, esaid,
                                         TOL_LENGTH, 4, pushing, "de-retraction", "0.0002 mm"))

    # lift
    closed = [x for x in r if x.lift is not None]
    lifted = [x.lift for x in closed if x.lift > TOL_LIFT]
    if closed and rb.relative_moves:
        note(f"retraction: not checked: lift (the slicer's moves run under G91, relative positioning, at "
             f"{_plural(len(rb.relative_moves), 'move')} from line {rb.relative_moves[0]}; a relative Z "
             "hop is not read as a lift here)")
    elif closed:
        ramping, _ = setting("travel_ramping_lift", say=False)
        if ramping:
            top, tsaid = setting("travel_max_lift")
            if top is not None and not lifted:
                note(f"retraction: no lift in the moves with travel_ramping_lift = 1 and {tsaid}")
            elif top is not None:
                lo, hi = min(lifted), max(lifted)
                span = f"{_plural(len(lifted), 'lift')} from {_key(lo, 3)} to {_key(hi, 3)} mm"
                flat = len(closed) - len(lifted)
                if flat:
                    span += (f" ({flat} other{'' if flat == 1 else 's'} end{'s' if flat == 1 else ''} at the Z "
                             f"{'it primes' if flat == 1 else 'they prime'} at)")
                if hi <= top + TOL_LIFT:
                    out.findings.append(Finding("retraction lift", "ok", _key(hi, 3), _key(top, 3), "", SOURCE, rule=RULE,
                                                layer=SOURCE, message=f"retraction lift: {span} over a ramping travel "
                                                f"(travel_ramping_lift = 1), none above {tsaid}, as {SOURCE} says."))
                else:
                    out.findings.append(_warn("retraction lift", _key(hi, 3), _key(top, 3),
                                              f"retraction lift: {span}, above {tsaid} for a ramping travel "
                                              f"(travel_ramping_lift = 1) ({SOURCE}). {CAUSE}"))
        else:
            lift, lsaid = setting("retract_lift")
            if lift is not None and lift <= TOL_LIFT:
                if lifted:
                    out.findings.append(_warn("retraction lift", _key(max(lifted), 3), "0",
                                              f"retraction lift: {_plural(len(lifted), 'retraction')} lift Z (up to "
                                              f"{_key(max(lifted), 3)} mm) where {SOURCE} says {lsaid} (no lift). {CAUSE}"))
            elif lift is not None and not lifted:
                out.findings.append(_warn("retraction lift", "0", _key(lift, 3),
                                          f"retraction lift: no retraction lifts Z; {SOURCE} says {lsaid}. {CAUSE} "
                                          "(retract_lift_above and retract_lift_below limit the lift to a Z range.)"))
            elif lift is not None:
                flat = len(closed) - len(lifted)
                extra_note = (f" {_plural(flat, 'retraction')} without a lift (no travel after it, or outside "
                              "retract_lift_above / retract_lift_below)." if flat else "")
                out.findings.append(_compare("retraction lift", lifted, lift, lsaid, TOL_LIFT, 3,
                                             lambda v, c: f"{_plural(c, 'lift')} of {v} mm", "lift", "0.001 mm",
                                             extra_note))

    # wipe
    wiping = [x for x in r if x.wipe > TOL_LENGTH]
    wipe, wsaid = setting("wipe", say=bool(wiping))
    if wipe:
        if not wiping:
            out.findings.append(_warn("wipe", "0", "1", f"wipe: no retraction moves while it retracts; {SOURCE} says "
                                      f"{wsaid}. {CAUSE}"))
        else:
            share, ssaid = setting("retract_before_wipe")
            if share is not None:
                dry = len(r) - len(wiping)
                along = sum(x.after_wipe <= TOL_LENGTH for x in wiping)
                still = "standing still after it (after ;WIPE_END, when the wipe path is shorter than the rest)"
                if along == len(wiping):
                    layouts = " It finishes along the wipe." if along == 1 else " All finish along the wipe."
                elif along == 0:
                    layouts = f" It finishes {still}." if len(wiping) == 1 else f" All finish {still}."
                else:
                    layouts = (f" Of the wiping retractions, {along} finish along the wipe and {len(wiping) - along} "
                               f"finish {still}.")
                f = _compare("wipe", [100.0 * x.before_wipe / x.length for x in wiping], share, ssaid, TOL_SHARE, 1,
                             lambda v, c: f"{_plural(c, 'wiping retraction')} with {v}% before the wipe",
                             "wiping retraction", "half a percent",
                             ((f" {dry} retraction{' does' if dry == 1 else 's do'} not wipe (no printed path behind "
                               "it to wipe along, as before the first extrusion of a layer).") if dry else "") + layouts)
                f.found, f.intended = f.found + "%", f.intended + "%"
                out.findings.append(f)
    elif wipe is not None and wiping:
        out.findings.append(_warn("wipe", "1", "0", f"wipe: {_plural(len(wiping), 'retraction')} move while they "
                                  f"retract (a wipe); {SOURCE} says {wsaid}. {CAUSE}"))
    return out


def run(file, config: Dict[str, str]) -> RetractionCheck:
    """The whole read for ``gcode check``. A 3MF project carries no G-code: a note says so."""
    from maceff_agentcad.gcode import bgcode, check as settings_check
    if settings_check.is_3mf(file):
        return RetractionCheck(notes=["retraction: not checked: a 3MF holds no moves"])
    return check(read(bgcode.gcode_text(file)), config)
