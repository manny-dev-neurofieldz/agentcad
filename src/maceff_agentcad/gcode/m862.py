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

#: A line may be indented, line-numbered (``N12``), lower case, and end in a checksum (``*57``).
_LINE = re.compile(r"^[ \t]*(?:N\d+[ \t]*)?M862\.(\d)(?!\d)([^;\n]*)", re.MULTILINE | re.IGNORECASE)
_CHECKSUM = re.compile(r"\*\d+\s*$")
_WORD = re.compile(r"([A-Za-z])[ \t]*(\"[^\"]*\"|[-+]?(?:\d+\.?\d*|\.\d+))")
_BARE_P = re.compile(r"\bP[ \t]*([^\s\"]+)", re.IGNORECASE)
#: Kinds the firmware has that this module reads but does not compare (2: a model code, 4: a firmware version).
_KNOWN_KINDS = {"1", "2", "3", "4", "5", "6"}


@dataclass
class M862:
    nozzle_mm: Optional[float] = None         # M862.1 P
    abrasive: Optional[bool] = None           # M862.1 A (None: the line has no A)
    high_flow: Optional[bool] = None          # M862.1 F
    model: Optional[str] = None               # M862.3 P
    gcode_level: Optional[str] = None         # M862.5 P
    features: List[str] = field(default_factory=list)   # M862.6 P, one per line
    lines: List[str] = field(default_factory=list)      # the lines as read
    unread: List[str] = field(default_factory=list)     # lines (or parts) that did not read, as sentences
    conflicts: List[str] = field(default_factory=list)  # M862.1 / M862.3 lines that disagree, as sentences

    @property
    def found(self) -> bool:
        return bool(self.lines)


def _flag(text: str) -> Optional[bool]:
    """A flag value: 0 or 1 (also ``0.0``); None when it is neither."""
    try:
        return {0.0: False, 1.0: True}.get(float(text.strip().strip('"')))
    except ValueError:
        return None


def parse(text: str) -> M862:
    """The M862 lines of G-code text. A line that does not read (a nozzle that is not a number, a word that is
    not a letter and a value, a known kind without its P) is put in ``unread`` as a sentence, and what did read
    on it still counts. Two lines of one kind that disagree are put in ``conflicts``; the last one wins."""
    out = M862()
    for m in _LINE.finditer(text):
        kind = m.group(1)
        rest = _CHECKSUM.sub("", m.group(2)).rstrip()
        shown = f"M862.{kind}{rest}"
        out.lines.append(shown)
        words = {}
        for k, v in _WORD.findall(rest):
            words.setdefault(k.upper(), v)
        if kind in ("3", "5", "6") and "P" not in words:        # an unquoted model or feature: P MK4
            bare = _BARE_P.search(rest)
            if bare:
                words["P"] = bare.group(1)
                rest_left = rest[:bare.start()] + rest[bare.end():]
            else:
                rest_left = rest
        else:
            rest_left = rest
        left = _WORD.sub("", rest_left).strip()
        if kind not in _KNOWN_KINDS:
            continue
        bad = []
        if left:
            bad.append(f"unread text {left!r}")
        p = words.get("P", "").strip('"')
        if kind == "1":
            try:
                nozzle = float(p)
                if out.nozzle_mm is not None and abs(out.nozzle_mm - nozzle) > 1e-6:
                    out.conflicts.append(f"two M862.1 lines disagree on the nozzle ({out.nozzle_mm:g} and {nozzle:g}); the last one is used")
                out.nozzle_mm = nozzle
            except ValueError:
                bad.append("no numeric nozzle P")
            for key, attr in (("A", "abrasive"), ("F", "high_flow")):
                if key in words:
                    val = _flag(words[key])
                    if val is None:
                        bad.append(f"{key} is not 0 or 1")
                    else:
                        if getattr(out, attr) is not None and getattr(out, attr) != val:
                            out.conflicts.append(f"two M862.1 lines disagree on {key} ; the last one is used")
                        setattr(out, attr, val)
        elif kind in ("3", "5", "6"):
            if not p:
                bad.append("no P value")
            elif kind == "3":
                if out.model is not None and out.model != p:
                    out.conflicts.append(f"two M862.3 lines disagree on the model ({out.model} and {p}); the last one is used")
                out.model = p
            elif kind == "5":
                out.gcode_level = p
            else:
                out.features.append(p)
        if bad:
            out.unread.append(f"{shown.strip()}: {'; '.join(bad)}")
    return out


def norm_model(text: str) -> str:
    """A model name as compared: upper case, no spaces or hyphens."""
    return re.sub(r"[\s\-_]+", "", text or "").upper()
