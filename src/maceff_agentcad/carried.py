"""The files a program takes from its own folder, carried with every copy of the program.

A session renders its own copy of a source, so that an iteration stays what it was. A module kept
beside the source belongs to the program as much as its text does, so it is copied too, into a folder
named after the copy (``part_v1.py`` has ``part_v1_modules/``). The worker looks there before the
program's own folder, and whoever runs the copy later (an export, QC, a fit) gets the same modules.

For OpenSCAD the files are those that ``include <...>`` and ``use <...>`` name, and the folder is the first
on its library path.
"""

import ast
import importlib.util
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Dict, Iterator, List, Tuple, Union

SUFFIX = "_modules"

#: What OpenSCAD's own reader sees: a comment or a string, or else a file named by include or use.
_SCAD_FILES = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\b(?:include|use)\s*<([^\t\r\n>]+)>', re.S)


def folder_of(source: Union[str, Path]) -> Path:
    """Where the modules carried with ``source`` are, whether or not it has any."""
    source = Path(os.path.realpath(source))
    return source.with_name(source.stem + SUFFIX)


def _imported(code: Union[str, bytes]) -> Iterator[str]:
    """First names of what ``code`` imports, anywhere in it; none when it does not parse (running it says why)."""
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError):
        return
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            yield node.module.split(".")[0]


def _installed(name: str) -> bool:
    """Whether ``name`` is an importable module with a file: it comes before a folder that has no ``__init__.py``."""
    try:
        spec = importlib.util.find_spec(name)
    except (ImportError, ValueError):
        return False
    return spec is not None and spec.origin is not None


def _files(name: str, folder: Path) -> List[Path]:
    """The files of module ``name`` in ``folder``, in the order Python looks: a package, a module, a plain folder."""
    package, module = folder / name, folder / f"{name}.py"
    if not (package / "__init__.py").is_file():
        if module.is_file():
            return [module]
        if not package.is_dir() or _installed(name):
            return []
    return sorted(p for p in package.rglob("*.py")
                  if p.is_file() and not any(part.startswith(".") for part in p.relative_to(folder).parts))


def modules_of(code: str, source: Path) -> Tuple[Dict[str, bytes], Dict[str, str]]:
    """The modules that ``code``, read from ``source``, imports from its own folder, and the ones those import:
    their contents, and the files they were read from, each by its path in the folder.

    A source that is itself a copy (an earlier iteration's, a tag's) has its modules with it, and those come
    first, as they do when it runs."""
    folders = [folder_of(source), Path(source).resolve().parent]
    found: Dict[str, bytes] = {}
    files: Dict[str, str] = {}
    seen, waiting = set(), list(_imported(code))
    while waiting:
        name = waiting.pop()
        if name in seen or name in sys.builtin_module_names:
            continue
        seen.add(name)
        for folder in folders:
            paths = _files(name, folder)
            for path in paths:
                key, content = path.relative_to(folder).as_posix(), path.read_bytes()
                found[key], files[key] = content, str(path)
                waiting.extend(_imported(content))
            if paths:
                break
    return dict(sorted(found.items())), dict(sorted(files.items()))


def scad_files_of(code: str, source: Path) -> Tuple[Dict[str, bytes], Dict[str, str]]:
    """``modules_of`` for OpenSCAD: the files in the source's own folder, or below it, that ``code`` includes or
    uses, and the ones those name.

    A file is looked for where OpenSCAD looks: beside the file that names it, then with the copy, if the source is
    one. A name that is in neither place is a library's or is missing; a path that leaves the folder is not carried."""
    copies = folder_of(source)
    found: Dict[str, bytes] = {}
    files: Dict[str, str] = {}
    waiting = [(Path(os.path.abspath(source)).parent, "", code)]       # a linked source reads beside the link
    while waiting:
        base, folder, text = waiting.pop()
        for name in filter(None, _SCAD_FILES.findall(text)):
            for root, key in ((base, os.path.normpath(os.path.join(folder, name))), (copies, os.path.normpath(name))):
                if os.path.isabs(name) or key.split(os.sep)[0] == os.pardir or not (root / key).is_file():
                    continue
                key = Path(key).as_posix()
                if key not in found:
                    found[key], files[key] = (root / key).read_bytes(), str(root / key)
                    if not key.lower().endswith((".ttf", ".otf")):       # use <...> also loads a font
                        waiting.append((root, os.path.dirname(key), found[key].decode("utf-8", errors="replace")))
                break
    return dict(sorted(found.items())), dict(sorted(files.items()))


def write(modules: Dict[str, bytes], source: Path) -> None:
    """Put ``modules`` with ``source``, in place of any an earlier file of that name had."""
    folder = folder_of(source)
    if folder.is_dir():
        shutil.rmtree(folder)
    for name, content in modules.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


def read(source: Path) -> Dict[str, bytes]:
    """The modules carried with ``source``."""
    folder = folder_of(source)
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*"))
            if p.is_file() and "__pycache__" not in p.parts}
