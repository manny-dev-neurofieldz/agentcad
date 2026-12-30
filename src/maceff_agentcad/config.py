"""maceff-agentcad configuration system.

Project-centric config: each project folder contains maceff-agentcad.toml.
Discovery: maceff-agentcad finds projects by locating maceff-agentcad.toml in folder structure.
Layered: package defaults -> project maceff-agentcad.toml -> env vars -> CLI flags.
"""

import sys
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Tuple, Any, Dict, List, Optional

from maceff_agentcad import projectvalues
from maceff_agentcad.camera import MULTI_VIEW_DEFAULT
from maceff_agentcad.textfile import FileError, read_toml

try:
    import tomllib
except ImportError:
    try:
        import tomli as tomllib
    except ImportError:
        tomllib = None

MACEFF_AGENTCAD_VERSION = "0.2.0"
CONFIG_FILENAME = "maceff-agentcad.toml"
#: The project file's name before the rename. It is not read; finding one where a project was looked
#: for prints one hint per file on stderr, so a renamed tool does not lose a project in silence.
OLD_CONFIG_FILENAME = "agentcad.toml"
_HINTED: set = set()


def _hint_old_file(path: Path) -> None:
    if path in _HINTED:
        return
    _HINTED.add(path)
    print(f"maceff_agentcad: {path} is not read: projects are now {CONFIG_FILENAME}; rename the file "
          f"(and its [agentcad] table to [maceff-agentcad])", file=sys.stderr)
_DEFAULT_DROPBOX = "/shared_workspace/Dropbox_NEUro_DataScienceTeam_MannyMacEff"



def split_slice(table: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Dict[str, Any]]]:
    """A ``[slice]`` table split into its own settings (the default target's native table) and the
    tables under it that are a target's own, ``[slice.<target>]``: a table whose keys are not a
    setting's (``value``, ``min``, ``max``, ``why``) is a target's."""
    settings: Dict[str, Any] = {}
    per_target: Dict[str, Dict[str, Any]] = {}
    for key, value in dict(table or {}).items():
        if isinstance(value, dict) and value and not set(value) <= {"value", "min", "max", "why"}:
            per_target[key] = dict(value)
        else:
            settings[key] = value
    return settings, per_target

@dataclass
class OpenSCADConfig:
    """OpenSCAD engine defaults."""
    fa: float = 1.0
    fs: float = 0.5
    backend: str = "Manifold"
    colorscheme: str = "Cornfield"
    library_path: str = "/opt/openscad-libraries"


@dataclass
class PrintConfig:
    """Suggested print settings."""
    material: str = "PLA"
    layer_height: float = 0.2
    infill_percent: int = 20
    supports: bool = False
    printer_profile: str = "Original Prusa MK4"
    filament_profile: str = ""
    print_orientation: str = ""
    notes: str = ""


@dataclass
class OutputConfig:
    """Output directory and rendering defaults."""
    base_dir: str = _DEFAULT_DROPBOX
    sub_dir: str = "mechanical_designs"
    image_size: int = 1024
    default_views: List[str] = field(default_factory=lambda: list(MULTI_VIEW_DEFAULT))
    #: Meshes of one variant are embedded in the page up to this many MB;
    #: beyond it they are linked beside the page (or a decimated preview is
    #: embedded when a decimator is available), so the page always loads.
    viewer_embed_mb: float = 8.0

    @property
    def designs_dir(self) -> Path:
        return Path(self.base_dir) / self.sub_dir


@dataclass
class ProjectConfig:
    """Full project configuration loaded from maceff-agentcad.toml."""
    # Metadata
    version: str = MACEFF_AGENTCAD_VERSION
    name: str = ""
    engine: str = "openscad"
    description: str = ""
    #: Globs (relative to the project folder) of part subprojects, each a
    #: folder with its own maceff-agentcad.toml: ``parts = ["parts/*"]``. A parent
    #: that declares parts can iterate and finalize them all in one call.
    parts: List[str] = field(default_factory=list)
    #: How many of this part an assembly uses (``[project] quantity``).
    quantity: int = 1
    #: Name of the enclosing project when this config was found through a
    #: parent's ``parts`` globs (set by discovery, never by the file).
    parent_name: Optional[str] = field(default=None, repr=False)

    # Sub-configs
    output: OutputConfig = field(default_factory=OutputConfig)
    print: PrintConfig = field(default_factory=PrintConfig)
    #: Raw ``[engine.<name>]`` tables, keyed by engine name. Kept as plain
    #: dicts so any registered engine can read its own keys; the engine
    #: decides which keys it knows and reports the rest.
    engine_configs: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    #: The ``[slice]`` table: intended slicer settings by the slicer's own key names, each a value or a table
    #: with ``value`` or ``min``/``max`` and ``why``; ``maceff_agentcad gcode check`` compares a sliced file with it.
    slice_intent: Dict[str, Any] = field(default_factory=dict)
    #: The ``[print]`` table as written: the neutral print intent (material, layer height, walls,
    #: infill, supports, orientation, printer, target), carried verbatim into the print manifest.
    print_intent: Dict[str, Any] = field(default_factory=dict)
    #: ``[slice.<target>]`` tables: native settings for one output target, over the mapped intent.
    slice_targets: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    #: The ``[qc]`` table (gate, printer, limits, severity, pose), or None when the project declares
    #: none: QC runs at finalize only for a project that asks for it.
    qc: Optional[Dict[str, Any]] = None
    #: ``[printers.<name>]`` tables: printers this project adds to the registry, or replaces by name.
    printer_tables: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    # Source path (where maceff-agentcad.toml was loaded from)
    _project_dir: Optional[Path] = field(default=None, repr=False)
    #: The file itself: a project's, or a print job's ``job.toml``, which holds the same tables.
    source_file: Optional[Path] = field(default=None, repr=False)

    @property
    def project_dir(self) -> Optional[Path]:
        return self._project_dir

    def engine_settings(self, name: str) -> Dict[str, Any]:
        """Settings table for engine ``name`` (a copy; empty when absent)."""
        return dict(self.engine_configs.get(name, {}))

    def part_projects(self, leave_out_unreadable: bool = False) -> List[Tuple[Path, "ProjectConfig"]]:
        """The part subprojects this project declares, sorted by path.

        Each entry is the part folder and its loaded config with
        ``parent_name`` set. A project with no ``parts`` yields nothing. A part
        whose file can't be read is an error, or left out with a warning.
        """
        found: List[Tuple[Path, "ProjectConfig"]] = []
        if not self.parts or self._project_dir is None:
            return found
        for pattern in self.parts:
            for folder in sorted(Path(self._project_dir).glob(pattern)):
                if not folder.is_dir() or folder.resolve() == Path(self._project_dir).resolve():
                    continue
                cfg = _find_or_warn(folder) if leave_out_unreadable else find_project(folder)
                if cfg is not None:
                    cfg.parent_name = self.name or Path(self._project_dir).name
                    found.append((folder, cfg))
        return found

    def assembly(self) -> Optional["ProjectConfig"]:
        """The project this one is a part of: the nearest folder above whose ``parts`` name this folder, or None.
        One whose file can't be read is passed over with a warning. A record (a job.toml) is no part of anything,
        wherever its folder lies."""
        if self._project_dir is None or (self.source_file and Path(self.source_file).name != CONFIG_FILENAME):
            return None
        here = Path(self._project_dir).resolve()
        for folder in here.parents:
            if not (folder / CONFIG_FILENAME).exists():
                continue
            cfg = _find_or_warn(folder)
            if cfg is not None and any(p.resolve() == here for pattern in cfg.parts for p in folder.glob(pattern)):
                return cfg
        return None

    def get_openscad_config(self) -> OpenSCADConfig:
        """OpenSCAD settings as the legacy dataclass (known keys only)."""
        cfg = OpenSCADConfig()
        table = self.engine_settings("openscad")
        for f in fields(OpenSCADConfig):
            if f.name in table:
                setattr(cfg, f.name, table[f.name])
        return cfg

    @classmethod
    def discover(cls, start_path: Optional[Path] = None) -> Optional["ProjectConfig"]:
        """Walk up from start_path looking for maceff-agentcad.toml."""
        path = Path(start_path or Path.cwd()).absolute()       # a relative path has no parents above the working folder
        old = None
        for parent in [path] + list(path.parents):
            config_file = parent / CONFIG_FILENAME
            if config_file.exists():
                return cls.load(config_file)
            if old is None and (parent / OLD_CONFIG_FILENAME).exists():
                old = parent / OLD_CONFIG_FILENAME
        if old is not None:
            _hint_old_file(old)
        return None

    @classmethod
    def load(cls, path: Optional[Path] = None, name_slips: bool = True) -> "ProjectConfig":
        """Load config from maceff-agentcad.toml, falling back to defaults. ``name_slips``: warn of misspelt keys."""
        config = cls()

        if path is None:
            path = Path.cwd() / CONFIG_FILENAME

        path = Path(path)
        if not path.exists():
            return config

        config._project_dir, config.source_file = path.parent, path

        if tomllib is None:
            return config

        data = read_toml(path)

        if name_slips:
            say_near_keys(path, data)
        projectvalues.check(path, data)

        # maceff-agentcad section (version)
        if "agentcad" in data and "maceff-agentcad" not in data:
            print(f"maceff_agentcad warning: the [agentcad] table in {path} is ignored; it is now [maceff-agentcad]",
                  file=sys.stderr)
        ac = data.get("maceff-agentcad", {})
        if "version" in ac:
            config.version = ac["version"]

        # Project section
        proj = data.get("project", {})
        for k in ("name", "engine", "description"):
            if k in proj:
                setattr(config, k, proj[k])
        if "parts" in proj:
            parts = proj["parts"]
            config.parts = [parts] if isinstance(parts, str) else list(parts)
        if "quantity" in proj:
            config.quantity = int(proj["quantity"])

        # Output section
        out = data.get("output", {})
        for k in ("base_dir", "sub_dir", "image_size", "viewer_embed_mb"):
            if k in out:
                setattr(config.output, k, out[k])
        config.output.image_size = int(config.output.image_size)
        # A relative base_dir is relative to the config file, not to the
        # process's working directory, so a project that keeps its output
        # beside itself (base_dir = "..", sub_dir = ".") works from anywhere.
        if "base_dir" in out and not Path(out["base_dir"]).is_absolute():
            config.output.base_dir = (path.parent / out["base_dir"]).resolve()
        if "default_views" in out:
            views = out["default_views"]
            config.output.default_views = [views] if isinstance(views, str) else list(views)

        # Print section
        pr = data.get("print", {})
        for k in ("material", "layer_height", "infill_percent", "supports",
                   "printer_profile", "filament_profile", "print_orientation", "notes"):
            if k in pr:
                setattr(config.print, k, pr[k])

        # Print intent: the [print] table, verbatim (its typed keys also fill config.print above)
        config.print_intent = dict(pr)

        # Slice intent: the [slice] table's settings (the default target's native table); a table under
        # it whose keys are not a setting's (value, min, max, why) is a target's own: [slice.<target>]
        config.slice_intent, config.slice_targets = split_slice(data.get("slice", {}))

        # QC: the [qc] table when declared, and any [printers.<name>] tables
        if isinstance(data.get("qc"), dict):
            config.qc = dict(data["qc"])
        config.printer_tables = {k: dict(v) for k, v in (data.get("printers") or {}).items() if isinstance(v, dict)}

        # Engine configs: every [engine.<name>] table, verbatim
        engines = data.get("engine", {})
        for engine_name, table in engines.items():
            if isinstance(table, dict):
                config.engine_configs[engine_name] = dict(table)
            else:
                print(
                    f"maceff_agentcad warning: [engine.{engine_name}] in {path} is not a table (ignored)",
                    file=sys.stderr,
                )

        return config

    def show(self) -> str:
        """Display resolved config as readable text."""
        lines = [f"maceff-agentcad Config (v{self.version})"]
        if self._project_dir:
            lines.append(f"  Project dir: {self._project_dir}")
        lines.append(f"  Name: {self.name or '(unnamed)'}")
        lines.append(f"  Engine: {self.engine}")
        lines.append(f"  Description: {self.description or '(none)'}")
        lines.append(f"  Output dir: {self.output.designs_dir}")
        lines.append(f"  Image size: {self.output.image_size}")
        lines.append(f"  Views: {self.output.default_views}")
        lines.append(f"  Material: {self.print.material}")
        lines.append(f"  Layer height: {self.print.layer_height}mm")
        lines.append(f"  Infill: {self.print.infill_percent}%")
        lines.append(f"  Printer: {self.print.printer_profile}")
        for engine_name, table in sorted(self.engine_configs.items()):
            settings = " ".join(f"{k}={v}" for k, v in table.items())
            unread = "" if engine_name == self.engine else f"  (only for a source of that engine: this project's is {self.engine})"
            lines.append(f"  [engine.{engine_name}] {settings}{unread}")
        return "\n".join(lines)


def _toml_text(text: str) -> str:
    """A text as a TOML file spells it: the quotes, backslashes and line breaks in it written out."""
    named = {'"': '\\"', "\\": "\\\\", "\n": "\\n", "\t": "\\t", "\r": "\\r"}
    return '"' + "".join(named.get(c) or (f"\\u{ord(c):04X}" if ord(c) < 32 or ord(c) == 127 else c) for c in text) + '"'


def generate_config_template(name: str = "", description: str = "",
                              engine: str = "openscad") -> str:
    """Generate a well-commented maceff-agentcad.toml template."""
    return f'''# maceff-agentcad Project Configuration
# This file identifies a folder as an maceff-agentcad project.
# maceff-agentcad discovers projects by finding this file.

[maceff-agentcad]
version = "{MACEFF_AGENTCAD_VERSION}"          # config format version (for compat)

[project]
name = {_toml_text(name)}
engine = "{engine}"                     # "openscad", "voxelcad" or "build123d"
description = {_toml_text(description)}

# Per-engine settings live in [engine.<name>] tables. Only the table for the
# project's engine is used; unknown keys are reported, not silently ignored.

[engine.openscad]
fa = 1.0                               # fragment angle (smooth curves)
fs = 0.5                               # fragment size (mm)
# backend = "Manifold"                 # "Manifold" (fast) or "CGAL" (legacy)
# colorscheme = "Cornfield"            # render color scheme

# [engine.voxelcad]
# voxel_size = 0.2                     # mm per voxel
# color = "steelblue"                  # render colour
# background = "white"

# [engine.build123d]
# tolerance = 0.01                     # tessellation tolerance (mm)
# timeout = 120                        # seconds per render
# shading = "smooth"                   # "flat" shows the tessellation on curved faces

[output]
base_dir = ".."                         # relative to this file: with sub_dir ".", sessions,
sub_dir = "."                           # renders and exports stay in this folder wherever it is
image_size = 1024                       # render resolution
default_views = ["iso", "front", "top", "right", "back"]

[print]
material = "PLA"                        # filament type
layer_height = 0.2                      # mm
infill_percent = 20                     # %
supports = false
printer_profile = "Original Prusa MK4"
# filament_profile = "PolyLite PLA Pro"
# print_orientation = "flat on bed"
# notes = ""
'''


def find_project(project_path: Path, name_slips: bool = True) -> Optional[ProjectConfig]:
    """Load project config from a project directory. ``name_slips``: False in a look through many projects, whose
    misspelt keys are not what the command is about."""
    config_file = Path(project_path) / CONFIG_FILENAME
    if config_file.exists():
        return ProjectConfig.load(config_file, name_slips)
    if (Path(project_path) / OLD_CONFIG_FILENAME).exists():
        _hint_old_file(Path(project_path) / OLD_CONFIG_FILENAME)
    return None


#: The environment variable that names the folder project names are looked up in.
DESIGNS_ENV = "MACEFF_AGENTCAD_DESIGNS_DIR"
#: The user config file whose ``designs_dir`` key does the same, below the environment variable.
USER_CONFIG_FILE = "config.toml"


_SAID: set = set()                # (file, line) pairs said by this process: a command loads a project more than once


def say_near_keys(path: Path, data: Dict[str, Any]) -> None:
    """Warn of each key of a file just read that nobody reads and that resembles one somebody does, once."""
    from maceff_agentcad.nearkeys import near

    for line in near(data):
        say_once(path, line)


def say_once(path: Path, line: str) -> None:
    """One warning about a file, once in a process: a command reads the same file more than once."""
    if (str(path), line) not in _SAID:
        _SAID.add((str(path), line))
        print(f"Warning: {line if line.startswith(str(path)) else f'{path}: {line}'}", file=sys.stderr)


def default_designs_dir() -> Path:
    """The folder a project NAME is looked up in, and the one ``maceff_agentcad projects`` and the gallery scan:
    ``$MACEFF_AGENTCAD_DESIGNS_DIR``, else ``designs_dir`` in ``config.toml`` in the user config folder, else the
    package default. A project's own ``[output]`` cannot say this, since the lookup runs before any
    project is read."""
    import os

    env = os.environ.get(DESIGNS_ENV)
    if env:
        return Path(env).expanduser()
    from maceff_agentcad.printers import user_config_dir

    user_file = user_config_dir() / USER_CONFIG_FILE
    if user_file.exists() and tomllib is not None:
        try:
            data = read_toml(user_file)
        except (OSError, FileError) as e:
            say_once(user_file, f"{e if isinstance(e, FileError) else e.strerror}; using the package's designs folder")
            data = {}
        value = data.get("designs_dir")
        for key in data:
            if key != "designs_dir":             # the file is maceff-agentcad's own: nothing else in it is meant for others
                say_once(user_file, f"{key} is not read; the file holds designs_dir, outside any table")
        if value and not isinstance(value, str):
            say_once(user_file, f"designs_dir is {value!r}, not a folder in quotes; using the package's designs folder")
        elif value:
            return Path(value).expanduser()
    return OutputConfig().designs_dir


def require_folder(designs_dir: Path) -> None:
    """A FileError when the designs folder is set to a file; it need not be there yet."""
    if designs_dir.exists() and not designs_dir.is_dir():
        raise FileError(f"the designs folder is set to {designs_dir}, which is a file ({DESIGNS_ENV}, or designs_dir in the user "
                        f"{USER_CONFIG_FILE}, sets it)")


def _find_or_warn(folder: Path) -> Optional[ProjectConfig]:
    """The project in ``folder``; None, with a warning, when its file can't be read."""
    try:
        return find_project(folder, name_slips=False)
    except (FileError, OSError) as e:                         # not a project file, or one that may not be read
        print(f"Warning: {e}; left out", file=sys.stderr)
        return None


def list_projects(designs_dir: Optional[Path] = None) -> List[ProjectConfig]:
    """Find all maceff-agentcad projects under the designs directory. One whose file can't be read is left out,
    with a warning."""
    if designs_dir is None:
        designs_dir = default_designs_dir()
    designs_dir = Path(designs_dir)
    projects = []
    require_folder(designs_dir)
    if designs_dir.exists():
        for d in sorted(designs_dir.iterdir()):
            if d.is_dir():
                cfg = _find_or_warn(d)
                if cfg:
                    projects.append(cfg)
                    # declared part subprojects follow their parent
                    projects.extend(part for _, part in cfg.part_projects(leave_out_unreadable=True))
    return projects
