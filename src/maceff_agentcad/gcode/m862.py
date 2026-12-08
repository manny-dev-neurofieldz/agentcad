"""The printer's own checks as a sliced file writes them: the ``M862`` lines near its start.

PrusaSlicer writes four of them (Prusa firmware reads them and warns before a print starts)::

    M862.1 P0.4 A1 F0 ; nozzle check          P nozzle diameter, A abrasive filament (needs a hardened
                                              nozzle), F high-flow nozzle; older files lack A and F
    M862.3 P "MK4" ; printer model check      P the printer model
    M862.5 P2 ; g-code level check            P the G-code level
    M862.6 P"Input shaper" ; FW feature check P a firmware feature the file needs (one line per feature)

A binary file's decoder may drop the space after the letter and a MeatPack decoder may keep a space inside a
model name, so a model is compared without spaces and case.
"""

import re
from dataclasses import dataclass, field
from typing import List, Optional

_LINE = re.compile(r"^M862\.(\d)(?!\d)([^;\n]*)", re.MULTILINE)
_WORD = re.compile(r"([A-Z])\s*(\"[^\"]*\"|[^\s\"]+)")


@dataclass
class M862:
    nozzle_mm: Optional[float] = None         # M862.1 P
    abrasive: Optional[bool] = None           # M862.1 A (None: the line has no A)
    high_flow: Optional[bool] = None          # M862.1 F
    model: Optional[str] = None               # M862.3 P
    gcode_level: Optional[str] = None         # M862.5 P
    features: List[str] = field(default_factory=list)   # M862.6 P, one per line
    lines: List[str] = field(default_factory=list)      # the lines as read

    @property
    def found(self) -> bool:
        return bool(self.lines)


def _flag(text: str) -> bool:
    return text.strip().strip('"') not in ("0", "")


def parse(text: str) -> M862:
    """The M862 lines of G-code text. A line that does not read (a nozzle that is not a number) is kept in
    ``lines`` and sets nothing."""
    out = M862()
    for m in _LINE.finditer(text):
        kind, rest = m.group(1), m.group(2)
        out.lines.append(f"M862.{kind}{rest}".rstrip())
        words = {k: v for k, v in _WORD.findall(rest)}
        p = words.get("P", "").strip('"')
        if kind == "1":
            try:
                out.nozzle_mm = float(p)
            except ValueError:
                pass
            if "A" in words:
                out.abrasive = _flag(words["A"])
            if "F" in words:
                out.high_flow = _flag(words["F"])
        elif kind == "3" and p:
            out.model = p
        elif kind == "5" and p:
            out.gcode_level = p
        elif kind == "6" and p:
            out.features.append(p)
    return out


def norm_model(text: str) -> str:
    """A model name as compared: upper case, no spaces or hyphens."""
    return re.sub(r"[\s\-_]+", "", text or "").upper()
