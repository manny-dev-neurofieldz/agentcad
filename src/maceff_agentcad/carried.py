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
from typing import Dict, Iterator, List, Optional, Tuple, Union

SUFFIX = "_modules"

#: How the only line of a stand-in ends: it includes a file that no folder has, which is an error in every render.
NOT_CARRIED = ": not carried"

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


def _scad_names(path: Path, content: bytes) -> List[str]:
    """The files that an included or used file names itself; a font (``use`` loads those too) names none."""
    if path.suffix.lower() in (".ttf", ".otf"):
        return []
    return [name for name in _SCAD_FILES.findall(content.decode("utf-8", errors="replace")) if name]


def _reads_the_same_here(path: Path, names: List[str]) -> bool:
    """Whether ``names`` are the same files beside ``path`` as beside what it links to, where OpenSCAD looks. The
    copy is no link: it reads what is beside it."""
    beside, target = os.path.dirname(path), os.path.dirname(os.path.realpath(path))
    here, there = ([os.path.realpath(p) if os.path.isfile(p) else None
                    for p in (os.path.normpath(os.path.join(folder, name)) for name in names)]
                   for folder in (beside, target))
    return here == there


def _carried_as(name: str, files: Dict[str, str]) -> Optional[str]:
    """The carried file that a program in the copy's folder gets for ``name``, else None. The usual disk of a Mac
    finds ``dims.scad`` for ``Dims.scad`` too, so the disk is asked: does it give the same entry for both?"""
    if name in files:
        return name
    if name.split("/")[0] == os.pardir:                       # out of the copy's folder
        return None
    for key, path in files.items():
        folder = path[:-len(key)]
        try:
            if os.path.samestat(os.lstat(path), os.lstat(os.path.join(folder, name))):
                return key
        except OSError:                                       # no such file there
            continue
    return None


def scad_files_of(code: str, source: Path) -> Tuple[Dict[str, bytes], Dict[str, str]]:
    """``modules_of`` for OpenSCAD: the files in the source's own folder, or below it, that ``code`` includes or
    uses, and the ones those name.

    A file is looked for where OpenSCAD looks: beside the file that names it, then with the copy, if the source is
    one. A name that is in neither place is a library's or is missing; a path that leaves the folder is not carried.

    A file whose own names would be other files in the copy is not carried either: a link to a file that is kept
    elsewhere, or a file in a folder below that names a library's file when the source has its own of that name (the
    copy's folder is on the library path). A stand-in takes its place, so that the copy fails: with nothing there,
    a library's file of that path would be read instead."""
    copies = folder_of(source)
    found: Dict[str, bytes] = {}
    files: Dict[str, str] = {}
    named: Dict[str, Tuple[Path, List[str]]] = {}
    other = set()
    # a linked source reads beside the link, a linked file beside its target
    waiting = [(Path(os.path.abspath(source)).parent, "", [name for name in _SCAD_FILES.findall(code) if name])]
    while waiting:
        base, folder, wanted = waiting.pop()
        for name in wanted:
            for root, key in ((base, os.path.normpath(os.path.join(folder, name))), (copies, os.path.normpath(name))):
                if os.path.isabs(name) or key.split(os.sep)[0] == os.pardir or not (root / key).is_file():
                    continue
                key = Path(key).as_posix()
                if key not in found:
                    content = (root / key).read_bytes()
                    names = _scad_names(root / key, content)
                    found[key], files[key], named[key] = content, str(root / key), (root, names)
                    if _reads_the_same_here(root / key, names):
                        waiting.append((root, os.path.dirname(key), names))
                    else:
                        other.add(key)
                break
    for key, (root, names) in named.items():
        for name in names:
            beside, alone = (Path(os.path.normpath(p)) for p in (os.path.join(os.path.dirname(key), name), name))
            reads = next((p for p in (root / beside, copies / alone) if p.is_file()), None)
            copy_reads = next((files[k] for k in (_carried_as(p.as_posix(), files) for p in (beside, alone)) if k), None)
            if copy_reads and (reads is None or not os.path.samefile(copy_reads, reads)):
                other.add(key)
    for key in other:
        found[key] = f"include <{key}{NOT_CARRIED}>\n".encode("utf-8")
        del files[key]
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
