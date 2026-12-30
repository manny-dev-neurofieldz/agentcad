"""A PrusaSlicer base configuration built from named presets, and the audit of one.

A base configuration (``prusaslicer_config``) is the complete flat configuration a project starts from. Taken
from a donor file with a profile laid over it, it can keep keys the named presets never set: a filament key
from another material, an abrasive flag, a fan layer. This module derives the base the other way, from the
presets themselves, and says where each key came from:

1. the slicer's own default configuration (``slicer_defaults``: a one-layer slice of a cube with no preset, whose
   G-code footer carries every setting);
2. the printer preset, then the print preset, then the filament preset, each resolved through its ``inherits``
   chain in the vendor bundle (``Bundle.resolve``), each laying only the keys of its own section type.

``audit`` compares a file with the same derivation and lists each key whose value differs: a leak.

The vendor bundle is the ``.ini`` the slicer ships (``resources/profiles/<Vendor>.ini``): sections
``[printer:NAME]``, ``[print:NAME]``, ``[filament:NAME]`` and ``[printer_model:ID]``; a section pulls in others
with ``inherits = A; B`` (later parents override earlier ones, the section's own keys override all); a name in
``*...*`` is an abstract template. Whether three presets belong together is ``prusaslicer_conditions``.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from maceff_agentcad.targets import TargetError
from maceff_agentcad.targets import prusaslicer_config as pconfig
from maceff_agentcad.targets.slicer_run import ONE_THREAD, run_slicer

PRESET_TYPES = ("printer", "print", "filament")
PROFILES_ENV = "MACEFF_AGENTCAD_PRUSASLICER_PROFILES"
DEFAULT_VENDOR = "PrusaResearch"
SCHEMA = "maceff_agentcad.base_config/1"

#: Keys a section carries that are not settings of the configuration (links between presets, a condition that
#: only the GUI evaluates): never copied into a base, never audited.
STRUCTURAL_KEYS = frozenset({"inherits", "alias", "renamed_from", "compatible_printers",
                             "compatible_printers_condition", "compatible_prints", "compatible_prints_condition"})

#: Keys the slicer writes to name the presets a configuration was made from: set by the build, not audited.
#: Keys the slicer works out itself from the presets (the list of printers a filament fits): not copied from a
#: preset, not audited.
DERIVED_KEYS = frozenset({"compatible_printers_condition_cummulative", "compatible_prints_condition_cummulative"})

ID_KEYS = {"printer": "printer_settings_id", "print": "print_settings_id", "filament": "filament_settings_id"}

SECTION = re.compile(r"\[([a-z_]+):(.*)\]\s*$")


def _clean_name(name: str) -> str:
    name = name.strip()
    return name[1:-1] if len(name) >= 2 and name[0] == name[-1] == '"' else name


@dataclass
class Bundle:
    """A vendor bundle: its sections by (type, name), each an ordered key to value dict, and its vendor header."""
    path: Path
    sections: Dict[Tuple[str, str], Dict[str, str]] = field(default_factory=dict)
    vendor: Dict[str, str] = field(default_factory=dict)

    @classmethod
    def load(cls, path) -> "Bundle":
        path = Path(path)
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            raise TargetError(f"cannot read the vendor bundle {path}: {e.strerror or e}") from None
        bundle = cls(path)
        current: Optional[Dict[str, str]] = None
        for raw in text.lstrip("\ufeff").splitlines():
            line = raw.strip()
            if not line or line[0] in "#;":
                continue
            if line.startswith("["):
                m = SECTION.match(line)
                if m:
                    current = bundle.sections.setdefault((m.group(1), m.group(2).strip()), {})
                elif line == "[vendor]":
                    current = bundle.vendor
                else:
                    current = None
                continue
            key, sep, value = line.partition("=")
            if current is not None and sep:
                current[key.strip()] = value.strip()
        if not any(t in PRESET_TYPES for t, _ in bundle.sections):
            raise TargetError(f"{path.name} has no [printer:...], [print:...] or [filament:...] sections: it is "
                              f"not a PrusaSlicer vendor bundle")
        return bundle

    @property
    def version(self) -> str:
        """The bundle's version line: ``config_version`` of its ``[vendor]`` section ("" when it has none)."""
        return self.vendor.get("config_version", "")

    def names(self, kind: str, abstract: bool = False) -> List[str]:
        return [n for t, n in self.sections if t == kind and (abstract or not n.startswith("*"))]

    def resolve(self, kind: str, name: str) -> Tuple[Dict[str, str], Dict[str, str], List[str]]:
        """The settings of preset ``name`` after its ``inherits`` chain: (values, ancestor, chain). ``ancestor``
        names, for each key, the section that supplied it; ``chain`` lists the sections consulted, parents first
        and the preset last. TargetError for an unknown preset or parent, or a loop."""
        if (kind, name) not in self.sections:
            near = [n for n in self.names(kind) if name.lower() in n.lower()][:5]
            hint = f"; presets with that text: {', '.join(near)}" if near else ""
            raise TargetError(f"{self.path.name} has no {kind} preset {name!r}{hint}")
        values: Dict[str, str] = {}
        ancestor: Dict[str, str] = {}
        chain: List[str] = []
        self._lay(kind, name, values, ancestor, chain, ())
        return values, ancestor, chain

    def _lay(self, kind, name, values, ancestor, chain, stack):
        if name in stack:
            raise TargetError(f"{kind} preset {name!r} inherits itself through {' -> '.join(stack + (name,))}")
        section = self.sections.get((kind, name))
        if section is None:
            raise TargetError(f"{kind} preset {stack[-1]!r} inherits {name!r}, which {self.path.name} does not "
                              f"define")
        for parent in (_clean_name(p) for p in section.get("inherits", "").split(";")):
            if parent:
                self._lay(kind, parent, values, ancestor, chain, stack + (name,))
        for key, value in section.items():
            if key not in STRUCTURAL_KEYS:
                values[key] = value
                ancestor[key] = name
        chain.append(name)

    def link(self, kind: str, name: str, key: str, _below: Tuple[str, ...] = ()) -> Optional[str]:
        """What a preset says of the presets it belongs with (one of STRUCTURAL_KEYS), through its ``inherits``
        chain as ``resolve`` reads it; None when nothing in the chain says it."""
        section = self.sections.get((kind, name), {})
        if key in section:
            return section[key]
        for parent in reversed([_clean_name(p) for p in section.get("inherits", "").split(";")]):
            said = self.link(kind, parent, key, _below + (name,)) if parent and parent not in _below else None
            if said is not None:
                return said
        return None

    def owned_keys(self, kind: str) -> frozenset:
        """Every setting any section of ``kind`` in the bundle carries: the keys a preset of that kind owns."""
        out = set()
        for (t, _), section in self.sections.items():
            if t == kind:
                out.update(k for k in section if k not in STRUCTURAL_KEYS)
        return frozenset(out)


# --- finding the bundle and the slicer's defaults ------------------------------------------------------------

def find_bundle(given: Optional[str], vendor: str = DEFAULT_VENDOR) -> Path:
    """The vendor bundle file: ``given`` (a file, or a folder holding ``<vendor>.ini``), else the folder in
    ``MACEFF_AGENTCAD_PRUSASLICER_PROFILES``, else ``resources/profiles`` or ``share/PrusaSlicer/profiles`` beside the
    slicer program. TargetError names where it looked."""
    from maceff_agentcad.targets.prusaslicer import slicer_program

    looked: List[str] = []
    bases: List[Path] = []
    if given:
        bases.append(Path(given))
    elif os.environ.get(PROFILES_ENV):
        bases.append(Path(os.environ[PROFILES_ENV]))
    else:
        program = slicer_program()
        if program:
            real = Path(os.path.realpath(program)).parent
            for rel in ("../resources/profiles", "resources/profiles", "../share/PrusaSlicer/profiles",
                        "../share/prusa-slicer/profiles"):
                bases.append(real / rel)
    for base in bases:
        candidate = base if base.is_file() else base / f"{vendor}.ini"
        looked.append(str(candidate))
        if candidate.is_file():
            return candidate
    raise TargetError("no vendor bundle found" + (f" (looked at {', '.join(looked)})" if looked else
                      " (no PrusaSlicer program to look beside)") +
                      f": pass --bundle PATH (the {vendor}.ini the slicer ships) or set {PROFILES_ENV}")


def slicer_version(program: str) -> str:
    """The version PrusaSlicer reports (``2.9.6``); "" when it cannot be read."""
    try:
        out = subprocess.run([program, "--help"], capture_output=True, encoding="utf-8", errors="replace",
                             timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    m = re.search(r"PrusaSlicer-([0-9][0-9A-Za-z.+_-]*)", out)
    return m.group(1) if m else ""


def cube_stl(size: float = 10.0) -> str:
    """The ASCII STL of a cube ``size`` mm on a side: the smallest model the slicer will slice."""
    c = size
    tris = [((0, 0, 0), (0, c, 0), (c, 0, 0)), ((c, 0, 0), (0, c, 0), (c, c, 0)),
            ((0, 0, c), (c, 0, c), (0, c, c)), ((c, 0, c), (c, c, c), (0, c, c)),
            ((0, 0, 0), (c, 0, 0), (c, 0, c)), ((0, 0, 0), (c, 0, c), (0, 0, c)),
            ((0, c, 0), (0, c, c), (c, c, c)), ((0, c, 0), (c, c, c), (c, c, 0)),
            ((0, 0, 0), (0, 0, c), (0, c, c)), ((0, 0, 0), (0, c, c), (0, c, 0)),
            ((c, 0, 0), (c, c, 0), (c, c, c)), ((c, 0, 0), (c, c, c), (c, 0, c))]
    body = "".join("facet normal 0 0 0\nouter loop\n" + "".join(f"vertex {v[0]:g} {v[1]:g} {v[2]:g}\n" for v in t)
                   + "endloop\nendfacet\n" for t in tris)
    return f"solid c\n{body}endsolid c\n"


def _datadir(root: Path, installed: Optional[str] = None, filaments: Tuple[str, ...] = (),
             bundle: Optional[Path] = None) -> Path:
    """A fresh PrusaSlicer data folder under ``root``, with the vendor bundle installed when ``bundle`` is given."""
    data = root / "data"
    for sub in ("print", "filament", "printer", "vendor"):
        (data / sub).mkdir(parents=True, exist_ok=True)
    text = "[presets]\n"
    if filaments:
        text += "\n[filaments]\n" + "".join(f"{name} = 1\n" for name in filaments)
    (data / "PrusaSlicer.ini").write_text(text, encoding="utf-8")
    if bundle is not None:
        shutil.copyfile(bundle, data / "vendor" / bundle.name)
    return data


def _slice_cube(program: str, data: Path, extra: List[str], tmp: Path) -> Dict[str, str]:
    stl, gcode = tmp / "cube.stl", tmp / "cube.gcode"
    stl.write_text(cube_stl(), encoding="ascii")
    try:
        # a cube is sliced in no time by one thread, and one cannot get in another's way
        run = run_slicer(program, [*ONE_THREAD, "--datadir", str(data), *extra, "--export-gcode", "--no-binary-gcode",
                                   "-o", str(gcode), str(stl)], 300)
    except (OSError, subprocess.SubprocessError) as e:
        raise TargetError(f"could not run {program}: {e}") from None
    if not gcode.is_file():
        said = " ".join((run.stdout + run.stderr).split())[-300:]
        raise TargetError(f"{program} wrote no G-code (exit {run.returncode}): {said}")
    return pconfig.load(gcode)


def slicer_defaults(program: str) -> Dict[str, str]:
    """The slicer's full default configuration. PrusaSlicer slices a cube with one empty preset of each kind in a
    fresh data folder, and the settings its G-code carries are every setting there is, each at its default
    (``--save`` writes a shorter list, and a slice with no preset a shorter one still: the per-preset keys, such
    as ``filament_retract_length``, are missing from both). TargetError when it cannot."""
    with tempfile.TemporaryDirectory(prefix="agentcad-defaults-") as tmp:
        root = Path(tmp)
        data = _datadir(root)
        (data / "print" / "Z.ini").write_text("layer_height = 0.2\n", encoding="ascii")
        (data / "filament" / "Z.ini").write_text("temperature = 200\n", encoding="ascii")
        (data / "printer" / "Z.ini").write_text("printer_technology = FFF\n", encoding="ascii")
        config = _slice_cube(program, data, ["--printer-profile", "Z", "--print-profile", "Z", "--material-profile", "Z"],
                             root)
    return config


def slicer_resolve(program: str, bundle_path: Path, names: Dict[str, str]) -> Dict[str, str]:
    """The configuration PrusaSlicer itself makes from three named system presets: the vendor bundle is installed
    in a fresh data folder and the slicer is asked for the presets by name. TargetError when it refuses a name
    (it says why: an incompatible preset, for one)."""
    with tempfile.TemporaryDirectory(prefix="agentcad-resolve-") as tmp:
        root = Path(tmp)
        data = _datadir(root, filaments=(names["filament"],), bundle=bundle_path)
        return _slice_cube(program, data, ["--printer-profile", names["printer"], "--print-profile", names["print"],
                                           "--material-profile", names["filament"]], root)


# --- build and audit ------------------------------------------------------------------------------------------

_NUMBER = re.compile(r"-?(\d+\.?\d*|\.\d+)(e[+-]?\d+)?%?", re.I)


def _setting_help(program: str) -> Dict[str, str]:
    """The slicer's own help on each setting (``--help-fff``), on one line; {} when it does not answer."""
    try:
        text = subprocess.run([program, "--help-fff"], capture_output=True, encoding="utf-8", errors="replace",
                              timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    out: Dict[str, str] = {}
    current = None
    for line in text.splitlines():
        m = re.match(r" --([a-z0-9-]+)", line)
        if m:
            current = m.group(1).replace("-", "_")
        elif line[:1].strip():                          # a heading between two groups
            current = None
        if current:
            out[current] = " ".join([*out.get(current, "").split(), *line.split()])
    return out


def percent_keys(program: str) -> frozenset:
    """The settings that are percentages and nothing else, from the slicer's own option help (``--help-fff`` marks
    them ``(%, default: ...)``; a setting that takes mm or a percentage says ``mm or %``)."""
    return frozenset(key for key, said in _setting_help(program).items() if "(%, default" in said)


#: Settings whose list in the help is a suggestion: any other text is kept.
_OPEN_CHOICES = frozenset({"filament_type"})


def setting_choices(program: str) -> Dict[str, List[str]]:
    """The settings that take one of a fixed list of words, each with its list, from the slicer's own option help
    (``--help-fff`` ends them ``(random, nearest, aligned, rear; default: aligned)``)."""
    found = {key: re.search(r"\(([^()]*); default: [^()]*\)$", said) for key, said in _setting_help(program).items()}
    return {key: [c.strip() for c in m.group(1).split(",")] for key, m in found.items()
            if m and key not in _OPEN_CHOICES}


def shipped_setting_choices() -> dict:
    """``setting_choices`` captured from a PrusaSlicer and shipped with the package
    (``data/prusaslicer_choices.json``: ``version`` of that slicer and the ``choices``)."""
    from importlib import resources
    return json.loads(resources.files("maceff_agentcad.targets").joinpath("data", "prusaslicer_choices.json")
                      .read_text(encoding="utf-8"))


def shipped_percent_keys() -> dict:
    """The percentage-only settings captured from a PrusaSlicer's ``--help-fff`` and shipped with the package
    (``data/prusaslicer_percent_keys.json``: ``version`` of that slicer and the ``keys``)."""
    from importlib import resources
    return json.loads(resources.files("maceff_agentcad.targets").joinpath("data", "prusaslicer_percent_keys.json")
                      .read_text(encoding="utf-8"))


def version_number(version: str) -> str:
    """A slicer version without its build: everything from the first ``+`` is dropped (``2.9.6`` of
    ``2.9.6+UNKNOWN``), so any prerelease text before it stays (``2.9.6-alpha1``, ``2.9.6rc1``), as its defaults
    may differ from the release's."""
    return version.strip().split("+", 1)[0]


def cached_slicer_defaults(program: str, version: str) -> Dict[str, str]:
    """``slicer_defaults`` for one slicer version (its build ignored), sliced once and kept under the user's cache
    folder (``$XDG_CACHE_HOME`` or ``~/.cache``, ``maceff_agentcad/``); a cache that cannot be read, is not a
    non-empty map of text to text, or cannot be written is skipped, and a bad one is replaced."""
    root = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "maceff_agentcad"
    path = root / f"prusaslicer_defaults_{re.sub(r'[^0-9A-Za-z._+-]', '_', version_number(version))}.json"
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
        if (isinstance(cached, dict) and cached
                and all(isinstance(k, str) and isinstance(v, str) for k, v in cached.items())):
            return cached
    except (OSError, ValueError, RecursionError):
        pass
    defaults = slicer_defaults(program)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:10]}.tmp")
    try:
        root.mkdir(parents=True, exist_ok=True)
        with open(tmp, "x", encoding="utf-8") as f:     # the mode the user's umask gives, as a plain write would
            f.write(json.dumps(defaults, indent=1, sort_keys=True) + "\n")
        os.replace(tmp, path)                           # a reader sees the whole old file or the whole new one
    except OSError:
        tmp.unlink(missing_ok=True)
    return defaults


def shipped_filament_defaults() -> dict:
    """The slicer defaults of the keys a filament preset can own, captured from a PrusaSlicer and shipped with the
    package (``data/prusaslicer_filament_defaults.json``: ``version`` of that slicer, the ``bundle`` and the
    ``defaults``), so the comparison of a base with its filament preset does not need a slicer."""
    from importlib import resources
    return json.loads(resources.files("maceff_agentcad.targets").joinpath("data", "prusaslicer_filament_defaults.json")
                      .read_text(encoding="utf-8"))


def percent_keys_for(program: Optional[str]) -> Tuple[frozenset, dict]:
    """The percentage-only settings and a record of where the list came from: the installed slicer's own help when
    there is one that answers, else the list shipped with the package, so the result does not depend on the slicer
    being installed."""
    live = percent_keys(program) if program else frozenset()
    if live:
        return live, {"source": "slicer", "slicer_version": slicer_version(program), "count": len(live)}
    shipped = shipped_percent_keys()
    return frozenset(shipped["keys"]), {"source": "shipped", "slicer_version": shipped["version"],
                                        "count": len(shipped["keys"])}


def canonical(value: str, percent: bool = False) -> str:
    """A value as the slicer writes it back: ``0.30`` is ``0.3``, ``2.0`` is ``2``, and a bare number in a setting
    that is a percentage (``percent``) is that percentage (a bundle may write ``80`` for ``80%``). A list of numbers
    is canonical one by one; any other text is kept (trimmed)."""
    value = value.strip()
    tokens = value.split(",") if "," in value else [value]
    wants_percent = percent
    out = []
    for token in tokens:
        token = token.strip()
        if not _NUMBER.fullmatch(token):
            return value
        percent = token.endswith("%") or (wants_percent and len(tokens) == 1)
        number = float(token.rstrip("%"))
        text = f"{number:.10g}"
        out.append(text + "%" if percent else text)
    return ",".join(out)


@dataclass
class Base:
    settings: Dict[str, str]
    source: Dict[str, dict]                 # key -> {"from": "default"} or {"type", "preset", "ancestor"}
    presets: Dict[str, dict]                # type -> {"name", "chain"}
    dropped: List[str]                      # preset keys the default configuration does not know


def build(bundle: Bundle, defaults: Dict[str, str], names: Dict[str, str], percent: frozenset = frozenset()) -> Base:
    """Defaults, then printer, print and filament laid in that order, each only with its own section type's keys.
    ``names`` maps each type in PRESET_TYPES to a preset name. A key a preset sets that the defaults do not
    list is not a setting of this slicer and is reported in ``dropped``."""
    settings = dict(defaults)
    source: Dict[str, dict] = {k: {"from": "default"} for k in defaults}
    presets: Dict[str, dict] = {}
    dropped: List[str] = []
    for kind in PRESET_TYPES:
        values, ancestor, chain = bundle.resolve(kind, names[kind])
        presets[kind] = {"name": names[kind], "chain": chain}
        for key, value in values.items():
            if key not in defaults:
                dropped.append(f"{kind}:{key}")
                continue
            settings[key] = canonical(value)               # as the slicer writes it: a percent sign is the bundle's, never added
            source[key] = {"type": kind, "preset": names[kind], "ancestor": ancestor[key]}
    for kind, key in ID_KEYS.items():
        if key in settings:
            plain = re.fullmatch(r"[A-Za-z0-9_.-]*", names[kind])      # a filament name is a list: quoted when it needs it
            settings[key] = f'"{names[kind]}"' if kind == "filament" and not plain else names[kind]
            source[key] = {"type": kind, "preset": names[kind], "ancestor": names[kind], "note": "names the preset"}
    return Base(settings, source, presets, sorted(set(dropped)))


def provenance(base: Base, bundle: Bundle, slicer: str, percent: Optional[dict] = None) -> dict:
    """The sidecar of a built base: the slicer and bundle it came from, the presets and their chains, and per
    key where its value came from."""
    digest = hashlib.sha256(bundle.path.read_bytes()).hexdigest()
    return {"schema": SCHEMA, "slicer": slicer,
            "bundle": {"file": bundle.path.name, "config_version": bundle.version, "sha256": digest},
            "percent_keys": percent or {}, "presets": base.presets, "keys": base.source, "not_settings": base.dropped}


def format_ini(base: Base, header: str) -> str:
    lines = [f"# {header}"] + [f"{k} = {base.settings[k]}" for k in sorted(base.settings)]
    return "\n".join(lines) + "\n"


@dataclass
class Leak:
    key: str
    kind: str                               # the section type that owns the key
    found: str
    expected: str
    expected_from: str                      # "preset X (from ancestor Y)" or "default"

    def to_dict(self) -> dict:
        return {"key": self.key, "owner": self.kind, "found": self.found, "expected": self.expected,
                "expected_from": self.expected_from}


@dataclass
class Absent:
    """A key a preset owns that the file does not carry: the slicer would fill it with its own default."""
    key: str
    kind: str
    expected: str
    expected_from: str

    def to_dict(self) -> dict:
        return {"key": self.key, "owner": self.kind, "expected": self.expected, "expected_from": self.expected_from}


def _origin(entry: dict) -> str:
    if entry.get("from") == "default":
        return "the slicer default"
    said = f"{entry['type']} preset {entry['preset']!r}"
    return said if entry["ancestor"] == entry["preset"] else f"{said} (from {entry['ancestor']!r})"


def audit(file_settings: Dict[str, str], bundle: Bundle, defaults: Dict[str, str], names: Dict[str, str],
          percent: frozenset = frozenset()) -> Tuple[List[Leak], dict]:
    """Every key a preset type owns whose value in ``file_settings`` differs from the derivation of the named
    presets, as leaks; and counts: ``checked``, ``absent`` (a list of the owned keys the file lacks) and ``unowned`` (keys in
    the file no preset type owns, never judged). Private keys and the ``*_settings_id`` names are not judged."""
    from maceff_agentcad.gcode.compare import is_private

    base = build(bundle, defaults, names, percent)
    owner: Dict[str, str] = {}
    for kind in PRESET_TYPES:
        for key in bundle.owned_keys(kind):
            owner.setdefault(key, kind)
    skip = set(ID_KEYS.values()) | DERIVED_KEYS
    leaks: List[Leak] = []
    checked = 0
    absent: List[Absent] = []
    for key in sorted(owner):
        if key in skip or is_private(key) or key not in base.settings:
            continue
        if key not in file_settings:
            absent.append(Absent(key, owner[key], base.settings[key], _origin(base.source[key])))
            continue
        checked += 1
        if canonical(file_settings[key], key in percent) != canonical(base.settings[key], key in percent):
            leaks.append(Leak(key, owner[key], file_settings[key], base.settings[key], _origin(base.source[key])))
    unowned = sum(1 for k in file_settings if k not in owner and k not in skip and not is_private(k))
    return leaks, {"checked": checked, "absent": absent, "unowned": unowned}
