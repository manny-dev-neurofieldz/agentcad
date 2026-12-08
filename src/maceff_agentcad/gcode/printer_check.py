"""The printer's own checks, read back: a sliced file's ``M862`` lines against the printer registry.

A Prusa printer reads ``M862.1`` (nozzle diameter, abrasive filament, high-flow nozzle) and ``M862.3`` (model)
before a print and warns on a mismatch, at the printer. ``check`` reads the same lines first and compares them
with the registry entry of the printer the file is meant for (``maceff_agentcad.printers``), and the abrasive
flag with the intended material. A comparison the registry cannot answer (a field it leaves unknown) is not a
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

RULE = "printer_check"

#: Words in a material that make it abrasive (carbon, glass and mineral fills, glow-in-the-dark pigment).
ABRASIVE_TOKENS = {"cf", "gf", "gcf", "cfk", "gfk", "cfrp", "gfrp"}
ABRASIVE_PARTS = ("carbon", "glass", "abrasive", "glow", "kevlar", "mineral")


def abrasive_material(material: str) -> bool:
    """Whether a material name says it is abrasive: ``ASA-CF`` or ``PETG carbon fibre`` yes, ``ASA`` or ``TPU`` no."""
    low = (material or "").lower()
    return bool(set(re.split(r"[^a-z0-9]+", low)) & ABRASIVE_TOKENS) or any(w in low for w in ABRASIVE_PARTS)


@dataclass
class PrinterCheck:
    findings: List[Finding] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)       # one line each: the printer chosen, what was not checked


def _flag(value: Optional[str]) -> Optional[bool]:
    if value is None:
        return None
    return str(value).strip().strip('"') not in ("0", "", "false", "False")


def choose(file_model: Optional[str], file_nozzle: Optional[float], name: Optional[str], profile: Optional[str],
           registry: Dict[str, printers.Printer]) -> Tuple[Optional[printers.Printer], str]:
    """The registry printer to compare against, and how it was chosen (a sentence fragment); None and the reason
    when nothing matches. ``name`` is ``--printer`` (KeyError when unknown), ``profile`` the intent's own
    ``[print] printer_profile``, ``file_model`` the file's model code."""
    if name:
        if name not in registry:
            raise KeyError(f"no printer named {name!r}; known: {', '.join(sorted(registry))}")
        return registry[name], "named by --printer"
    if profile:
        wanted = profile.strip().lower()
        for p in registry.values():
            if p.name.lower() == wanted or p.label.lower() == wanted:
                return p, f"the intent's [print] printer_profile {profile!r}"
        return None, f"the intent's [print] printer_profile {profile!r} names no printer in the registry"
    if file_model:
        hits = [p for p in registry.values() if p.matches_model(file_model)]
        if hits:
            exact = [p for p in hits if file_nozzle is not None and p.nozzle_mm == file_nozzle]
            return (exact or hits)[0], f"the file's model {file_model}"
        return None, f"no registry printer has the file's model {file_model}"
    return None, "the file names no printer model"


def check(printer: Optional[printers.Printer], m: M862, config: Dict[str, str], material: Optional[str],
          why: str, material_source: str = "[print] material") -> PrinterCheck:
    """Findings and notes of one file against one printer. ``config`` is the file's embedded configuration
    (``filament_abrasive``, ``nozzle_high_flow``), ``material`` the intended material (None: not stated)."""
    out = PrinterCheck()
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
        if printer.matches_model(m.model):
            add("M862.3 model", "ok", m.model, printer.model or printer.name,
                f"model: the G-code's M862.3 line says {m.model}, as {reg} says.")
        else:
            add("M862.3 model", "error", m.model, printer.model or printer.name,
                f"model: the G-code's M862.3 line says {m.model}; as {reg} says, the printer is {printer.model or printer.name}.",
                "slice with the printer profile of the machine the file will run on.")
    # high flow
    if m.high_flow is not None:
        if printer.nozzle_high_flow is None:
            out.notes.append(f"printer checks: not checked: high-flow nozzle (M862.1 F{int(m.high_flow)}; {printer.name} "
                             "has no nozzle_high_flow in the registry)")
        elif m.high_flow != printer.nozzle_high_flow:
            say = lambda b: "a high-flow nozzle" if b else "a standard nozzle"
            add("M862.1 high flow", "error", f"F{int(m.high_flow)}", f"F{int(printer.nozzle_high_flow)}",
                f"high flow: the G-code's M862.1 line says F{int(m.high_flow)} ({say(m.high_flow)}); as {reg} says, "
                f"the printer has {say(printer.nozzle_high_flow)}.",
                "slice with the printer profile whose nozzle type is installed.")
        else:
            add("M862.1 high flow", "ok", f"F{int(m.high_flow)}", f"F{int(printer.nozzle_high_flow)}",
                f"high flow: the G-code's M862.1 line says F{int(m.high_flow)}, as {reg} says.")
    # abrasive filament: the slicer's own key too
    slicer_abr = _flag(config.get("filament_abrasive"))
    file_abr = m.abrasive if m.abrasive is not None else slicer_abr
    said = (f"M862.1 A{int(m.abrasive)}" if m.abrasive is not None else "the file's filament_abrasive")
    if slicer_abr is not None and m.abrasive is not None:
        said += f" (filament_abrasive = {int(slicer_abr)} in its configuration)"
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
    # the reverse: the file's flag against the intended material
    if file_abr is not None:
        ms = "abrasive" if abrasive_material(str(material or "")) else "not abrasive"
        if material in (None, ""):
            out.notes.append(f"printer checks: not checked: whether {said} fits the filament (the intent states no [print] material)")
        elif abrasive_material(str(material)) != file_abr:
            fs = "abrasive" if file_abr else "not abrasive"
            add("abrasive vs material", "warning", f"A{int(file_abr)}", ms,
                f"abrasive filament: {said} marks the filament {fs}; {material_source} says {material}, which is {ms}. "
                + ("The printer will warn about the nozzle for a filament that does not need one."
                   if file_abr else "The printer will not warn about the nozzle for an abrasive filament."),
                "check the filament profile (its filament_abrasive setting) against the filament on the spool, then re-slice.",
                source=f"{material_source} against the G-code's M862.1 line")
        else:
            add("abrasive vs material", "ok", f"A{int(file_abr)}", ms,
                f"abrasive filament: {said} agrees with {material_source} {material}.",
                source=f"{material_source} against the G-code's M862.1 line")
    return out


def intent_facts(path) -> Tuple[Optional[str], Optional[str], Any]:
    """What an intent file says about the printer and the filament, as the file states it: ``[print]
    printer_profile`` and ``[print] material`` (None when absent), and a registry-ready config object carrying the
    file's ``[printers.<name>]`` tables (for ``printers.registry``). No file: nothing stated."""
    from pathlib import Path
    from types import SimpleNamespace

    from maceff_agentcad.config import tomllib
    if path is None or tomllib is None:
        return None, None, None
    with open(path, "rb") as f:
        data = tomllib.load(f)
    pr = data.get("print") or {}
    tables = {k: dict(v) for k, v in (data.get("printers") or {}).items() if isinstance(v, dict)}
    cfg = SimpleNamespace(printer_tables=tables, project_dir=str(Path(path).parent)) if tables else None
    profile, material = pr.get("printer_profile"), pr.get("material")
    return (str(profile) if profile else None), (str(material) if material else None), cfg


def run(file, config: Dict[str, str], intent_path, printer_name: Optional[str]) -> PrinterCheck:
    """The whole read for ``gcode check``: the file's M862 lines, the printer chosen, the comparison. A 3MF
    project carries no G-code and has nothing to read; KeyError when ``printer_name`` is unknown."""
    from maceff_agentcad.gcode import bgcode, check as settings_check, m862
    if settings_check.is_3mf(file):
        return PrinterCheck()
    m = m862.parse(bgcode.gcode_text(file))
    profile, material, cfg = intent_facts(intent_path)
    reg = printers.registry(cfg)
    model = m.model or config.get("printer_model")
    chosen, why = choose(model, m.nozzle_mm, printer_name, profile, reg)
    return check(chosen, m, config, material, why)
