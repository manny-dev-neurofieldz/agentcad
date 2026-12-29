"""The printer's own checks, read back: a sliced file's ``M862`` lines against the printer registry.

A Prusa printer reads ``M862.1`` (nozzle diameter, abrasive filament, high-flow nozzle) and ``M862.3`` (model)
before a print and warns on a mismatch, at the printer. ``check`` reads the same lines first and compares them
with the registry entry of the printer the file is meant for (``maceff_agentcad.printers``), and the abrasive
flag with the intent: its ``[print] abrasive``, else a guess from the material's name. A comparison the registry cannot answer (a field it leaves unknown) is not a
verdict: it is a note, ``not checked``.

Which printer: ``--printer`` when given, else the intent file's own ``[print] printer_profile`` (a label or a
name), else the printer whose model the file's ``M862.3`` / ``printer_model`` carries.
"""

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from maceff_agentcad import printers
from maceff_agentcad.findings import Finding
from maceff_agentcad.gcode.m862 import M862
from maceff_agentcad.textfile import read_toml

RULE = "printer_check"

#: Words that make a material abrasive when they stand as a word of its name. ``cf`` and ``gf`` (and ``cfk``,
#: ``gfrp`` ...) count joined to digits (``CF15``) and after a hyphen or underscore (``PETG-CF15``, ``PA11CF``);
#: ``glass`` counts only with a fibre word (``glass fibre``, ``glass-filled``), since "glass clear" is a colour;
#: ``polycarbonate`` is not a carbon fill because only whole words count.
FILL_WORDS = {"cf", "gf", "gcf", "cfk", "gfk", "cfrp", "gfrp", "carbon", "abrasive", "kevlar", "aramid", "glow", "mineral"}
#: Words that name a fill or a colour: a fill beside one of ``FILLED``, else nobody can tell from the name.
FILL_OR_COLOUR = {"steel", "bronze", "brass", "copper", "metal", "marble", "stone", "ceramic"}
FILLED = {"fill", "filled"}
GLASS_NEEDS = {"fiber", "fibre", "fibers", "fibres", "filled", "fill", "reinforced", "bead", "beads", "fibrous"}
NEGATORS = {"non", "not", "no", "without", "anti", "low"}


def abrasive_material(material: str) -> Optional[bool]:
    """Whether a material name says it is abrasive. The name is split into words and numbers (``PA6-GF30`` is
    ``pa``, ``6``, ``gf``, ``30``); a word of ``FILL_WORDS`` counts, ``glass`` with a fibre word counts, and a
    word after a negator (``non-abrasive``) or before ``free`` (``carbon-free``) does not. A word of
    ``FILL_OR_COLOUR`` counts beside ``fill`` or ``filled``; alone (``PLA Brass``) it makes the answer None, not
    known. Fills the rule does not know (wood, silk, other pigments) read as not abrasive."""
    unclear = False
    words = re.findall(r"[a-z]+|\d+", (material or "").lower())
    for i, w in enumerate(words):
        before = words[i - 1] if i else ""
        after = words[i + 1] if i + 1 < len(words) else ""
        if before in NEGATORS or after == "free":
            continue
        if w in FILL_WORDS or (w == "glass" and after in GLASS_NEEDS):
            return True
        if w in FILL_OR_COLOUR:
            if before in FILLED or after in FILLED:
                return True
            unclear = True
    return None if unclear else False


@dataclass
class PrinterCheck:
    findings: List[Finding] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)       # one line each: the printer chosen, what was not checked


def _flag(value: Optional[str]) -> Tuple[Optional[bool], str]:
    """A setting read as a flag, and a phrase naming the extruder when the value is a list (``0,1``: any 1 is
    true, and the phrase says ``extruder 2``). None for a missing or unreadable value."""
    if value is None:
        return None, ""
    items = [i.strip().strip('"') for i in re.split(r"[,;]", str(value)) if i.strip()]
    try:
        nums = [float(i) != 0 for i in items]
    except ValueError:
        return None, ""
    if not nums:
        return None, ""
    on = [n + 1 for n, v in enumerate(nums) if v]
    return bool(on), (f" (extruder {', '.join(str(n) for n in on)})" if on and len(nums) > 1 else "")


def choose(file_model: Optional[str], file_nozzle: Optional[float], name: Optional[str], profile: Optional[str],
           registry: Dict[str, printers.Printer]) -> Tuple[Optional[printers.Printer], str]:
    """The registry printer to compare against, and how it was chosen (a sentence fragment); None and the reason
    when nothing matches. ``name`` is ``--printer`` (KeyError when unknown), ``profile`` the intent's own
    ``[print] printer_profile``, ``file_model`` the file's model code."""
    unused = ""
    if name:
        if name not in registry:
            raise KeyError(f"no printer named {name!r}; known: {', '.join(sorted(registry))}")
        if profile:
            unused = f"; the intent's [print] printer_profile {profile!r} was not used"
        return registry[name], "named by --printer" + unused
    note = ""
    if profile:
        wanted = profile.strip().lower()
        for p in registry.values():
            if p.name.lower() == wanted or p.label.lower() == wanted:
                return p, f"the intent's [print] printer_profile {profile!r}"
        note = f"the intent's [print] printer_profile {profile!r} names no printer in the registry; "
    if file_model:
        hits = [p for p in registry.values() if p.matches_model(file_model)]
        if hits:
            exact = [p for p in hits if file_nozzle is not None and p.nozzle_mm == file_nozzle]
            picked = (exact or hits)[0]
            why = f"{note}the file's model {file_model}"
            if not exact and file_nozzle is not None and len(hits) > 1:
                why += f" (none of {', '.join(h.name for h in hits)} has the file's {file_nozzle:g} mm nozzle; the first is used)"
            others = [h.name for h in (exact or hits) if h is not picked]
            if others:
                why += f" (also matches {', '.join(others)}; name one with --printer)"
            return picked, why
        return None, f"{note}no registry printer has the file's model {file_model}"
    return None, f"{note}the file names no printer model"


def check(printer: Optional[printers.Printer], m: M862, config: Dict[str, str], material: Optional[str],
          why: str, material_source: str = "[print] material", abrasive: Any = None) -> PrinterCheck:
    """Findings and notes of one file against one printer. ``config`` is the file's embedded configuration
    (``filament_abrasive``, ``nozzle_high_flow``), ``material`` the intended material and ``abrasive`` whether
    the intent says that it is abrasive (None: not stated; anything but true and false costs that comparison only)."""
    out = PrinterCheck()
    out.notes.extend(f"printer checks: not read: {u}" for u in m.unread)
    out.notes.extend(f"printer checks: {c}" for c in m.conflicts)
    if printer is None:
        out.notes.append(f"printer checks: no printer to compare with ({why}); pass --printer NAME")
        return out
    out.notes.append(f"printer: {printer.name} ({printer.source}), {why}")
    if printer.process != "fdm":
        out.notes.append(f"printer checks: {printer.name} is a {printer.process} printer; the M862 lines are an FDM firmware's")
        return out
    if not m.found:
        out.notes.append("printer checks: the file carries no M862 lines (a slicer or start G-code that writes none)")
    reg = f"the printer registry ({printer.name}, {printer.source})"

    def add(key, severity, found, intended, message, fix="", source=None):
        out.findings.append(Finding(key, severity, found, intended, "", source or reg, rule=RULE, layer=source or reg,
                                    message=message, fix=fix))

    # nozzle diameter
    if m.nozzle_mm is not None:
        if printer.nozzle_mm is None:
            out.notes.append(f"printer checks: not checked: nozzle diameter ({printer.name} has no nozzle_mm in the registry)")
        elif abs(m.nozzle_mm - printer.nozzle_mm) > 1e-6:
            add("M862.1 nozzle", "error", f"{m.nozzle_mm:g}", f"{printer.nozzle_mm:g}",
                f"nozzle: the G-code's M862.1 line says {m.nozzle_mm:g} mm; as {reg} says, the nozzle is {printer.nozzle_mm:g} mm. "
                "The printer will refuse the file at start.",
                "slice with the printer profile of the installed nozzle, or correct nozzle_mm in the registry if the nozzle was changed.")
        else:
            add("M862.1 nozzle", "ok", f"{m.nozzle_mm:g}", f"{printer.nozzle_mm:g}",
                f"nozzle: the G-code's M862.1 line says {m.nozzle_mm:g} mm, as {reg} says.")
    # model
    if m.model is not None:
        if printer.model is None:
            out.notes.append(f"printer checks: not checked: model (M862.3 says {m.model}; {printer.name} has no model in the registry)")
        elif printer.matches_model(m.model):
            add("M862.3 model", "ok", m.model, printer.model,
                f"model: the G-code's M862.3 line says {m.model}, as {reg} says.")
        else:
            add("M862.3 model", "error", m.model, printer.model,
                f"model: the G-code's M862.3 line says {m.model}; as {reg} says, the printer is {printer.model}.",
                "slice with the printer profile of the machine the file will run on.")
    # high flow: the M862.1 F word, else the slicer's own nozzle_high_flow
    hf_said = "the G-code's M862.1 line says F{}"
    if m.high_flow is None:
        m.high_flow = _flag(config.get("nozzle_high_flow"))[0]
        hf_said = "the file's configuration says nozzle_high_flow = {}"
    if m.high_flow is not None:
        if printer.nozzle_high_flow is None:
            out.notes.append(f"printer checks: not checked: high-flow nozzle ({hf_said.format(int(m.high_flow))}; {printer.name} "
                             "has no nozzle_high_flow in the registry)")
        elif m.high_flow != printer.nozzle_high_flow:
            say = lambda b: "a high-flow nozzle" if b else "a standard nozzle"
            add("M862.1 high flow", "error", f"F{int(m.high_flow)}", f"F{int(printer.nozzle_high_flow)}",
                f"high flow: {hf_said.format(int(m.high_flow))} ({say(m.high_flow)}); as {reg} says, "
                f"the printer has {say(printer.nozzle_high_flow)}.",
                "slice with the printer profile whose nozzle type is installed.")
        else:
            add("M862.1 high flow", "ok", f"F{int(m.high_flow)}", f"F{int(printer.nozzle_high_flow)}",
                f"high flow: {hf_said.format(int(m.high_flow))}, as {reg} says.")
    # abrasive filament: the slicer's own key too
    slicer_abr, which = _flag(config.get("filament_abrasive"))
    file_abr = m.abrasive if m.abrasive is not None else slicer_abr
    said = (f"M862.1 A{int(m.abrasive)}" if m.abrasive is not None else f"the file's filament_abrasive{which}")
    if slicer_abr is not None and m.abrasive is not None:
        said += f" (filament_abrasive = {int(slicer_abr)} in its configuration{which})"
        if slicer_abr != m.abrasive:
            add("abrasive flags", "warning", f"A{int(m.abrasive)}", f"filament_abrasive = {int(slicer_abr)}",
                f"abrasive filament: the G-code's M862.1 line says A{int(m.abrasive)} but its configuration says filament_abrasive = "
                f"{config.get('filament_abrasive')}{which}; the slicer wrote both, so the file was edited or sliced from another profile.",
                "re-slice from the project.", source="the G-code's M862.1 line against its configuration")
    if file_abr:
        if printer.nozzle_hardened is None:
            out.notes.append(f"printer checks: not checked: hardened nozzle ({said} says the filament is abrasive; "
                             f"{printer.name} has no nozzle_hardened in the registry)")
        elif printer.nozzle_hardened is False:
            add("M862.1 abrasive", "error", "A1", "hardened nozzle",
                f"abrasive filament: {said} says the filament needs a hardened nozzle; as {reg} says, its nozzle is not hardened.",
                "fit a hardened nozzle and set nozzle_hardened = true in the registry, or slice with a non-abrasive filament.")
        else:
            add("M862.1 abrasive", "ok", "A1", "hardened nozzle",
                f"abrasive filament: {said} needs a hardened nozzle, as {reg} says it has.")
    # the reverse: the file's flag against the intent
    stated = abrasive is not None
    says = {True: "abrasive", False: "not abrasive"}
    if stated:
        meant, where = abrasive, "[print] abrasive"
        intent = f"{where} = {str(abrasive).lower()}"
    else:
        meant, where = abrasive_material(str(material or "")), material_source
        intent = f"{material_source} {material}"
    if stated and not isinstance(abrasive, bool):             # no guess from the name either: the intent meant to say it
        out.notes.append(f"printer checks: not checked: the file's abrasive flag against the intent ([print] abrasive must "
                         f"be true or false, not {abrasive!r})")
    elif not stated and material in (None, ""):
        if file_abr is not None:
            out.notes.append(f"printer checks: not checked: whether {said} fits the filament (the intent states neither "
                             "[print] abrasive nor [print] material)")
    elif file_abr is None:
        out.notes.append(f"printer checks: not checked: whether the filament is abrasive as {intent} says "
                         "(the file has neither an M862.1 A word nor filament_abrasive)")
    elif meant is None:
        out.notes.append(f"printer checks: not checked: whether {said} fits the filament ({intent} may name a colour or a "
                         "fill; state [print] abrasive = true or false)")
    else:
        source = f"{where} against the G-code's M862.1 line"
        if meant == file_abr:
            add("abrasive vs material", "ok", f"A{int(file_abr)}", says[meant],
                f"abrasive filament: {said} agrees with {intent}.", source=source)
        else:
            why_so = (intent if stated else f"{material_source} says {material}, which is {says[meant]} as far as its name "
                      "tells ([print] abrasive = true or false would state it)")
            add("abrasive vs material", "warning", f"A{int(file_abr)}", says[meant],
                f"abrasive filament: {said} marks the filament {says[file_abr]}; {why_so}. "
                + ("The printer will warn about the nozzle for a filament that does not need one."
                   if file_abr else "The printer will not warn about the nozzle for an abrasive filament."),
                "check the filament profile (its filament_abrasive setting) against the filament on the spool, then re-slice.",
                source=source)
    return out


def intent_facts(path) -> Tuple[Optional[str], Optional[str], Any, Any]:
    """What an intent file says about the printer and the filament, as the file states it: ``[print]
    printer_profile``, ``[print] material`` and ``[print] abrasive`` (None when absent), and a registry-ready config
    object carrying the file's ``[printers.<name>]`` tables (for ``printers.registry``). No file: nothing stated.
    ``abrasive`` is handed on as it stands; ``check`` says when it is neither true nor false."""
    from pathlib import Path
    from types import SimpleNamespace

    from maceff_agentcad.config import tomllib
    if path is None or tomllib is None:
        return None, None, None, None
    data = read_toml(path)
    pr = data.get("print") or {}
    tables = {k: dict(v) for k, v in (data.get("printers") or {}).items() if isinstance(v, dict)}
    cfg = SimpleNamespace(printer_tables=tables, project_dir=str(Path(path).parent), source_file=Path(path)) if tables else None
    profile, material = pr.get("printer_profile"), pr.get("material")
    return (str(profile) if profile else None), (str(material) if material else None), pr.get("abrasive"), cfg


def run(file, config: Dict[str, str], intent_path, printer_name: Optional[str]) -> PrinterCheck:
    """The whole read for ``gcode check``: the file's M862 lines, the printer chosen, the comparison. A 3MF
    project carries no G-code and has nothing to read; KeyError when ``printer_name`` is unknown."""
    from maceff_agentcad.gcode import bgcode, check as settings_check, m862
    if settings_check.is_3mf(file):
        return PrinterCheck()
    m = m862.parse(bgcode.gcode_text(file))
    profile, material, abrasive, cfg = intent_facts(intent_path)
    try:
        reg = printers.registry(cfg)
    except ValueError as e:                                   # a printers file that does not parse: name it
        where = printers.user_config_dir() / "printers.toml"
        return PrinterCheck(notes=[f"printer checks: not checked: the printers file {where} could not be read ({e})"])
    model = m.model or config.get("printer_model")
    chosen, why = choose(model, m.nozzle_mm, printer_name, profile, reg)
    return check(chosen, m, config, material, why, abrasive=abrasive)
