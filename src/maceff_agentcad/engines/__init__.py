"""CAD engine registry.

Engines register under a short lower-case name (the value of
``[project] engine`` in ``maceff-agentcad.toml`` and of the CLI's ``-e`` flag).
Import failures keep an engine out of the registry; a registered engine
whose backend is missing still constructs, and reports ``available() ==
False`` so callers can say why rather than crash.
"""

import ast
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Type

from maceff_agentcad.engine import CADEngine

_REGISTRY: Dict[str, Type[CADEngine]] = {}
_log = logging.getLogger(__name__)


def register_engine(name: str, engine_cls: Type[CADEngine]) -> None:
    """Register a CAD engine class by name."""
    _REGISTRY[name] = engine_cls


def get_engine(name: str, settings: Optional[Mapping[str, Any]] = None, **overrides) -> CADEngine:
    """Instantiate a registered engine with its settings table and overrides."""
    if name not in _REGISTRY:
        raise ValueError(
            f"Unknown engine '{name}'. "
            f"Available: {list(_REGISTRY.keys())}"
        )
    return _REGISTRY[name](settings, **overrides)


def list_engines() -> List[str]:
    """Registered engine names."""
    return list(_REGISTRY.keys())


def engine_extensions() -> Dict[str, str]:
    """Registered engine name -> source file extension (with dot)."""
    return {name: cls.FILE_EXTENSION for name, cls in _REGISTRY.items()}


def _modules_at(folder: Path, parts: Sequence[str]) -> List[Path]:
    """The files a dotted name runs of the modules a program keeps in ``folder``: a package's own before its module's."""
    places = [folder.joinpath(*parts[:k]) for k in range(1, len(parts) + 1)]
    return [file for here in places for file in (here / "__init__.py", here.with_name(here.name + ".py")) if file.is_file()]


def imported_packages(source) -> Set[str]:
    """The first names of the packages a program imports, itself or through modules of its own beside or below it, read
    without running anything. A module found only through PYTHONPATH is not followed."""
    program = Path(source).resolve()
    found: Set[str] = set()
    seen, left = set(), [program]
    while left:
        file = left.pop()
        if file in seen:
            continue
        seen.add(file)
        try:
            text = file.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):                  # the engine reports the syntax; its imports still say which one
            found |= set(re.findall(r"^\s*(?:from|import)\s+(\w+)", text, re.MULTILINE))
            continue
        asked = []                                         # (the folder a name is looked for in, the name, is it relative)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                asked += [(program.parent, a.name, False) for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                up = file.parents[min(node.level, len(file.parents)) - 1] if node.level else program.parent
                asked += [(up, ".".join(n for n in (node.module, a.name) if n), bool(node.level)) for a in node.names]
        for folder, name, relative in asked:
            parts = name.split(".")
            if not relative and parts[0] in _REGISTRY:     # the package itself, also where its checkout lies beside
                found.add(parts[0])
                continue
            modules = _modules_at(folder, parts)
            left += modules
            if not modules and not relative:
                found.add(parts[0])
    return found


def engines_of(source) -> List[str]:
    """The engines a source can be for: those that read its kind of file, and of several (two engines run Python) the
    ones whose package it imports. All of them when it imports none that can be seen."""
    source = Path(source)
    names = [name for name, ext in engine_extensions().items() if ext == source.suffix.lower()]
    if len(names) < 2:
        return names
    roots = imported_packages(source)
    return [name for name in names if name in roots] or names


def all_export_formats() -> List[str]:
    """Union of export formats across registered engines, sorted."""
    formats = set()
    for cls in _REGISTRY.values():
        formats.update(cls.EXPORT_FORMATS)
    return sorted(formats)


# Auto-register engines that are importable
try:
    from maceff_agentcad.engines.openscad import OpenSCADEngine
    register_engine("openscad", OpenSCADEngine)
except ImportError as e:
    _log.debug("OpenSCAD engine not available: %s", e)

try:
    from maceff_agentcad.engines.voxelcad import VoxelCADEngine
    register_engine("voxelcad", VoxelCADEngine)
except ImportError as e:
    _log.debug("VoxelCAD engine not available: %s", e)

try:
    from maceff_agentcad.engines.build123d import Build123dEngine
    register_engine("build123d", Build123dEngine)
except ImportError as e:
    _log.debug("build123d engine not available: %s", e)
